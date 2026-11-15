/**
 * Phase-Logik — zentrale Helper für Phase-Tage-Berechnung.
 *
 * Kern-Idee (Lauri-Logik 2026-05-06):
 * - User-Check-in Wxx Tyy ist Source-of-Truth für Phase-Position
 * - daysInPhase(W, T) = (W-1)*7 + T  → W1T4 = 4 Tage, W3T4 = 18 Tage
 * - phase_start = dayKey(checkin.created_at) - daysInPhase * 1d
 * - Erste Phase: Start aus erstem Check-in zurückgerechnet,
 *   Fallback grow.started_at wenn noch kein Check-in
 * - Folge-Phase: Start aus erstem Check-in dieser Phase zurückgerechnet
 *
 * Anwendung:
 * - grow/[id] Header + Subline: Σ phaseDays = Header-Zahl (garantiert konsistent)
 * - calc Auto-Fill: aktuelle Phase + heutiger W/T basierend auf Phase-Start
 */

import type { Grow, CheckIn } from '$lib/stores/grow';
import { getFeedLine } from '$lib/calc/feedlines/registry';

const DAY_MS = 86400000;

/** Gibt Mitternacht-Zeitstempel des Datums in lokaler Zeit zurück (für day-only-Granularität). */
export function dayKey(ms: number): number {
	const d = new Date(ms);
	return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
}

/**
 * Lokale Mitternacht `days` Kalendertage vor `ms` — DST-sicher.
 * Nutzt Kalender-Arithmetik (getDate()-days) statt fixer DAY_MS-Subtraktion, damit das
 * Ergebnis über Sommer-/Winterzeit-Grenzen eine echte lokale Mitternacht bleibt.
 * (Fixe ms-Subtraktion driftet über eine DST-Grenze um ±1h — s. phase-Audit B1.)
 */
export function dayKeyMinusDays(ms: number, days: number): number {
	const d = new Date(ms);
	return new Date(d.getFullYear(), d.getMonth(), d.getDate() - days).getTime();
}

/**
 * Ganze Kalendertage zwischen zwei Zeitstempeln (Tag-Granularität, DST-sicher).
 * `Math.round` statt `Math.floor`: eine DST-bedingte ±1h-Drift zwischen zwei lokalen
 * Mitternachten würde den Tagescount sonst um 1 verfälschen.
 */
export function daysBetween(startMs: number, endMs: number): number {
	return Math.round((dayKey(endMs) - dayKey(startMs)) / DAY_MS);
}

/** Tage in Phase basierend auf Check-in W/T (W1T4 = 4, W3T4 = 18). */
export function daysInPhase(week: number, day: number): number {
	return (week - 1) * 7 + day;
}

/** Rechnet aus Check-in (W/T + Datum) den Phase-Start zurück. */
export function phaseStartFromCheckin(c: CheckIn): number {
	const din = daysInPhase(c.week, c.day);
	return dayKeyMinusDays(new Date(c.created_at).getTime(), din);
}

export interface PhaseBoundary {
	phase: string;
	start_ms: number;
}

/**
 * Phase-Boundaries chronologisch sortiert.
 *
 * Wichtig: Phase-Start wird aus dem JÜNGSTEN Check-in dieser Phase zurückgerechnet
 * (nicht ältesten). So gewinnt User's letzte Eingabe — wenn er heute "Bloom W1T1"
 * loggt, weiß System: heute = Tag 1 in Bloom, egal was alte Check-ins sagten.
 *
 * - Erste Phase: Reihenfolge des ersten Auftretens, Start aus jüngstem Check-in
 * - Folge-Phasen: gleiche Logik
 */
/**
 * Geplante Phasen-Timeline OHNE Check-ins (v1.4.30).
 * Leitet aus Propagation + germination_days + veg_weeks eine Fallback-Timeline ab:
 *  - seedling: Keimung → Veg (Veg-Start = started_at + germination_days)
 *  - steckling: Clone (Länge = Line-Schema) → Veg
 *  - danach Bloom bei vegStart + veg_weeks*7 (wenn veg_weeks gesetzt → Auto-Phase rollt weiter)
 * Alt-Grows ohne diese Felder → wie bisher nur [Veg @ started_at] (backwards-compat).
 * Sobald Check-ins existieren, gewinnen diese (siehe phaseBoundaries).
 */
function planBoundaries(grow: Grow): PhaseBoundary[] {
	const startMs = dayKey(new Date(grow.started_at).getTime());
	const plusDays = (ms: number, d: number) => dayKeyMinusDays(ms, -d);
	const out: PhaseBoundary[] = [];
	let vegStartMs = startMs;

	if (grow.propagation === 'seedling' && (grow.germination_days ?? 0) > 0) {
		out.push({ phase: 'Keimung', start_ms: startMs });
		vegStartMs = plusDays(startMs, grow.germination_days!);
	} else if (grow.propagation === 'steckling') {
		// Bewurzelter Steckling direkt im Zieltopf: nur kurze Eingewöhnung über das Klon-Schema
		// (Default 4 Tage, max 4), danach Veg. Keine volle Klon-/Propagationsphase.
		const accDays = Math.max(0, Math.min(grow.acclimation_days ?? 4, 4));
		const clone = getFeedLine(grow.feedline_id)?.phasen.find((p) => p.name === 'Clone');
		if (clone && accDays > 0) {
			out.push({ phase: 'Clone', start_ms: startMs });
			vegStartMs = plusDays(startMs, accDays);
		}
	}

	out.push({ phase: 'Veg', start_ms: vegStartMs });

	if ((grow.veg_weeks ?? 0) > 0) {
		out.push({ phase: 'Bloom', start_ms: plusDays(vegStartMs, grow.veg_weeks! * 7) });
	}
	return out;
}

export function phaseBoundaries(grow: Grow, checkins: CheckIn[]): PhaseBoundary[] {
	const sorted = checkins
		.filter((c) => c.grow_id === grow.id)
		.sort(
			(a, b) =>
				new Date(a.created_at).getTime() - new Date(b.created_at).getTime()
		);

	if (sorted.length === 0) {
		return planBoundaries(grow);
	}

	// Phasen in Reihenfolge ihres ersten Auftretens, jüngsten Check-in pro Phase merken
	const phasesInOrder: string[] = [];
	const latestCheckinPerPhase = new Map<string, CheckIn>();
	for (const c of sorted) {
		if (!phasesInOrder.includes(c.phase)) phasesInOrder.push(c.phase);
		latestCheckinPerPhase.set(c.phase, c); // wird mit jüngstem überschrieben
	}

	return phasesInOrder.map((phase) => ({
		phase,
		start_ms: phaseStartFromCheckin(latestCheckinPerPhase.get(phase)!),
	}));
}

export interface PhaseSummary {
	phase: string;
	days: number;
}

/**
 * Tage pro Phase (Subline + Header-Σ).
 * Konvention (Lauri 2026-05-06):
 * - User loggt Bloom W2T1 → daysInPhase = 8 → Subline "Bloom 8"
 * - Bedeutet: end = today (NICHT today+1d), Span [start, today)
 * - Folge-Phase-Start ist gleichzeitig Vorgänger-Phase-Ende
 */
export function phaseDaysSummary(grow: Grow, checkins: CheckIn[]): PhaseSummary[] {
	const today = dayKey(Date.now());
	// Nur bereits begonnene Phasen zählen (verstrichene Tage). Geplante Zukunfts-Grenzen
	// aus planBoundaries (v1.4.30, z.B. Bloom liegt noch in der Zukunft) NICHT mitzählen —
	// sonst zeigt ein frischer Grow fälschlich die geplante Gesamtdauer statt 0 Tage.
	const bounds = phaseBoundaries(grow, checkins).filter((b) => b.start_ms <= today);
	if (bounds.length === 0) return [];

	const map = new Map<string, number>();

	for (let i = 0; i < bounds.length; i++) {
		const start = bounds[i].start_ms;
		const isCurrent = i === bounds.length - 1;
		// End: nächster Phase-Start, oder heute für letzte aktive Phase
		const end = isCurrent ? today : bounds[i + 1].start_ms;
		// Aktuelle Phase min. 1 Tag — konsistent mit currentPhasePosition.daysIn (≥1):
		// ein Grow/eine Phase, die heute startet, ist „Tag 1", nicht „0 Tage".
		const days = Math.max(isCurrent ? 1 : 0, daysBetween(start, end));
		map.set(bounds[i].phase, (map.get(bounds[i].phase) ?? 0) + days);
	}

	return Array.from(map.entries()).map(([phase, days]) => ({ phase, days }));
}

/** Σ aller Phase-Tage = Header-Zahl. Konsistent mit Subline. */
export function totalGrowDays(grow: Grow, checkins: CheckIn[]): number {
	const summary = phaseDaysSummary(grow, checkins);
	if (summary.length === 0) {
		return Math.max(0, daysBetween(new Date(grow.started_at).getTime(), Date.now()));
	}
	return summary.reduce((s, p) => s + p.days, 0);
}

export interface CurrentPosition {
	phase: string;
	week: number;
	day: number;
	daysIn: number;
}

/**
 * Heutige Position in der aktuellen Phase (für Calc Auto-Fill).
 * - Aktuelle Phase = letzte Phase deren start_ms <= today
 * - daysIn = (today - phase_start) / day  (Lauri-Logik, NICHT +1)
 * - W = ceil(daysIn/7), T = ((daysIn-1) % 7) + 1
 */
export function currentPhasePosition(grow: Grow, checkins: CheckIn[]): CurrentPosition {
	const bounds = phaseBoundaries(grow, checkins);
	const today = dayKey(Date.now());

	let current = bounds[0];
	for (const b of bounds) {
		if (b.start_ms <= today) current = b;
	}

	const daysIn = Math.max(1, daysBetween(current.start_ms, today));
	const week = Math.max(1, Math.ceil(daysIn / 7));
	const day = ((daysIn - 1) % 7) + 1;
	return { phase: current.phase, week, day, daysIn };
}

/**
 * Zeitfenster einer Hauptphase für Auswertungen (Klima-Graph):
 * - veg: Start der Veg-Phase bis zum Start der nächsten Phase (oder jetzt)
 * - bloom: Start der Blüte bis jetzt (Flush/Reife gehören zur Blüte)
 * null, wenn die Phase (noch) nicht erreicht ist.
 */
export function phaseWindow(bounds: PhaseBoundary[], kind: 'veg' | 'bloom', nowMs: number): { fromMs: number; toMs: number } | null {
	const sorted = [...bounds].sort((a, b) => a.start_ms - b.start_ms);
	const i = sorted.findIndex((b) => b.phase === (kind === 'veg' ? 'Veg' : 'Bloom'));
	if (i < 0 || sorted[i].start_ms >= nowMs) return null;
	const next = kind === 'veg' ? sorted.slice(i + 1).find((b) => b.start_ms > sorted[i].start_ms) : undefined;
	const toMs = Math.min(nowMs, next ? next.start_ms : nowMs);
	return toMs > sorted[i].start_ms ? { fromMs: sorted[i].start_ms, toMs } : null;
}
