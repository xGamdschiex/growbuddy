/**
 * Klima-Auswertung eines Grows aus dem Sensorverlauf der Pi-Bridge (v1.6.5):
 * je Phase Ø Temperatur/Luftfeuchte/VPD, Anteil „VPD im Optimalband“ (wochengenau, nur bei Licht an)
 * und Lichtstunden pro Tag.
 */
import { roomVPD } from '$lib/data/science';
import { vpdBandForWeek } from '$lib/utils/phase-targets';
import type { PhaseBoundary } from '$lib/utils/phase';
import type { HistoryPoint } from '$lib/utils/devices';

export interface PhaseClimate {
	phase: string;
	points: number;
	temp: number | null;
	rh: number | null;
	vpd: number | null;
	/** Anteil der Messpunkte (Licht an) mit VPD im Optimalband der jeweiligen Woche, 0..1 */
	vpdInRange: number | null;
	/** Ø Stunden Licht pro Tag */
	lightHours: number | null;
}

const DAY_MS = 86_400_000;

export function phaseAt(tMs: number, bounds: PhaseBoundary[]): { phase: string; week: number } | null {
	let cur: PhaseBoundary | null = null;
	for (const b of bounds) if (b.start_ms <= tMs) cur = b;
	if (!cur) return null;
	const daysIn = Math.max(1, Math.floor((tMs - cur.start_ms) / DAY_MS) + 1);
	return { phase: cur.phase, week: Math.ceil(daysIn / 7) };
}

export function growClimateStats(points: HistoryPoint[], bounds: PhaseBoundary[]): PhaseClimate[] {
	const acc = new Map<string, { n: number; t: number; tn: number; rh: number; rhn: number; v: number; vn: number; inR: number; rated: number; lightOn: number; lightN: number }>();
	for (const p of points) {
		const pos = phaseAt(p.t * 1000, bounds);
		if (!pos) continue;
		const a = acc.get(pos.phase) ?? { n: 0, t: 0, tn: 0, rh: 0, rhn: 0, v: 0, vn: 0, inR: 0, rated: 0, lightOn: 0, lightN: 0 };
		a.n++;
		if (p.temp_c !== null) { a.t += p.temp_c; a.tn++; }
		if (p.rh !== null) { a.rh += p.rh; a.rhn++; }
		if (p.temp_c !== null && p.rh !== null) {
			const v = roomVPD(p.temp_c, p.rh, p.lamp_on);
			a.v += v;
			a.vn++;
			const band = vpdBandForWeek(pos.phase, pos.week);
			if (band && p.lamp_on !== false) {
				a.rated++;
				if (v >= band.opt[0] && v <= band.opt[1]) a.inR++;
			}
		}
		if (p.lamp_on !== null) { a.lightN++; if (p.lamp_on) a.lightOn++; }
		acc.set(pos.phase, a);
	}
	const order = bounds.map((b) => b.phase);
	return [...acc.entries()]
		.sort((x, y) => order.indexOf(x[0]) - order.indexOf(y[0]))
		.map(([phase, a]) => ({
			phase,
			points: a.n,
			temp: a.tn ? a.t / a.tn : null,
			rh: a.rhn ? a.rh / a.rhn : null,
			vpd: a.vn ? a.v / a.vn : null,
			vpdInRange: a.rated ? a.inR / a.rated : null,
			lightHours: a.lightN ? (a.lightOn / a.lightN) * 24 : null,
		}));
}
