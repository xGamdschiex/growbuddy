/**
 * Wasser-Verlauf (v1.7.9): jede Gabe/Tankfüllung mit Menge und Verbrauch pro Tag.
 *
 * Verbrauch: Die Menge einer Gabe (bzw. Nachfüllung) ist das, was seit der vorigen Gabe verbraucht wurde
 * → L/Tag = Menge / Tage seit voriger Gabe. Die erste Gabe hat keinen Vorgänger → kein Tageswert.
 */
import type { CheckIn } from '$lib/stores/grow';

export interface WaterEntry {
	t: number;
	liters: number;
	mode: 'hand' | 'reservoir';
	nutrients: boolean;
	phase: string;
	/** Tage seit der vorigen Gabe (null bei der ersten) */
	gapDays: number | null;
	/** Verbrauch L/Tag seit der vorigen Gabe */
	perDay: number | null;
}

const DAY_MS = 86_400_000;

export function waterEntries(checkins: CheckIn[]): WaterEntry[] {
	const list = checkins
		.filter((c) => (c.water_ml ?? 0) > 0)
		.map((c) => ({ c, t: new Date(c.created_at).getTime() }))
		.sort((a, b) => a.t - b.t);
	const out: WaterEntry[] = [];
	let prev: number | null = null;
	let tankSeen = false;
	for (const { c, t } of list) {
		const liters = (c.water_ml as number) / 1000;
		const mode = c.water_mode ?? 'hand';
		// Gaben am selben Tag (< 12 h) zusammen gegossen → keine eigene Rate.
		// Erste Tankfüllung nach Handgießen ist kein Verbrauch, sondern der Start des Tankbetriebs.
		const gap = prev === null ? null : (t - prev) / DAY_MS;
		const firstTank = mode === 'reservoir' && !tankSeen; // nur die allererste Tankfüllung
		const perDay = gap !== null && gap >= 0.5 && !firstTank ? liters / gap : null;
		out.push({
			t,
			liters,
			mode,
			nutrients: c.nutrients_given,
			phase: c.phase,
			gapDays: gap,
			perDay,
		});
		prev = t;
		if (mode === 'reservoir') tankSeen = true;
	}
	return out;
}

/** Ø Verbrauch L/Tag je Phase (gewichtet: Summe Liter / Summe Tage). */
export function perDayByPhase(entries: WaterEntry[]): { phase: string; perDay: number; liters: number; n: number }[] {
	const acc = new Map<string, { l: number; d: number; total: number; n: number }>();
	for (const e of entries) {
		const a = acc.get(e.phase) ?? { l: 0, d: 0, total: 0, n: 0 };
		a.total += e.liters;
		a.n++;
		if (e.perDay !== null && e.gapDays !== null) { a.l += e.liters; a.d += e.gapDays; }
		acc.set(e.phase, a);
	}
	return [...acc.entries()]
		.filter(([, a]) => a.d > 0)
		.map(([phase, a]) => ({ phase, perDay: a.l / a.d, liters: a.total, n: a.n }));
}
