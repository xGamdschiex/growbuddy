/**
 * Phase-spezifische Soll-Bereiche für Klima- und Substrat-Metriken.
 *
 * Quelle: GrowDad/AthenaAg/HSE-Recommendations 2024. Bei Konflikten zwischen Quellen
 * wurde die konservative Variante gewählt (mehr Range für tolerantere Strains).
 *
 * Nutzung:
 *  - targetFor('vpd', 'Bloom') → { min, max }
 *  - phaseTargetSegments(...) → Segmente pro Phase für MiniChart phaseTargets-Prop
 */

export const PHASE_TARGETS = {
	// Clone + Seedling = junge Pflanzen → wie Veg bewertet (konsistent mit dem VPD-Meter im Check-in).
	vpd: { Seedling: { min: 0.8, max: 1.2 }, Clone: { min: 0.8, max: 1.2 }, Veg: { min: 0.8, max: 1.2 }, Bloom: { min: 1.2, max: 1.5 }, Flush: { min: 1.0, max: 1.4 } },
	temp: { Seedling: { min: 22, max: 28 }, Clone: { min: 22, max: 28 }, Veg: { min: 22, max: 28 }, Bloom: { min: 20, max: 26 }, Flush: { min: 18, max: 24 } },
	rh: { Seedling: { min: 55, max: 70 }, Clone: { min: 55, max: 70 }, Veg: { min: 55, max: 70 }, Bloom: { min: 40, max: 55 }, Flush: { min: 35, max: 50 } },
	ec: { Seedling: { min: 1.0, max: 1.6 }, Clone: { min: 1.0, max: 1.6 }, Veg: { min: 1.0, max: 1.6 }, Bloom: { min: 1.6, max: 2.2 }, Flush: { min: 0.0, max: 0.4 } },
	ph: { Seedling: { min: 5.8, max: 6.3 }, Clone: { min: 5.8, max: 6.3 }, Veg: { min: 5.8, max: 6.3 }, Bloom: { min: 5.8, max: 6.3 }, Flush: { min: 5.8, max: 6.3 } },
} as const;

export type MetricKey = keyof typeof PHASE_TARGETS;

/**
 * Wochen-/phasengenaues VPD-Optimalband für den Check-in-Moment.
 *
 * VPD steigt über den Grow kontinuierlich (Sämling feucht/niedrig → späte Blüte
 * trocken/hoch), Faustregel ~0,2 kPa/Woche. Werte = Vendor-/Grower-Konsens
 * (AROYA, Quest, Trimleaf, Toledo, Spider Farmer) — Startwerte zum Anpassen,
 * keine harte Peer-Review. `opt` = grüner Optimalbereich, `warn` = gelbe Toleranz
 * außen herum, darüber/darunter kritisch. `null` für Dry/Cure (Trocknung ist
 * RH-, nicht VPD-gesteuert) oder unbekannte Phase.
 */
export interface VpdBand {
	opt: [number, number];
	warn: [number, number];
	stage: string;
}
export function vpdBandForWeek(phase: string | null | undefined, week: number | null | undefined): VpdBand | null {
	const w = Math.max(1, Math.round(week ?? 1));
	switch (phase) {
		case 'Seedling':
		case 'Clone':
			return { opt: [0.4, 0.8], warn: [0.3, 1.0], stage: 'Sämling/Klon' };
		case 'Veg':
			return w <= 2
				? { opt: [0.8, 1.0], warn: [0.5, 1.3], stage: 'Früh-Veg' }
				: { opt: [1.0, 1.2], warn: [0.7, 1.4], stage: 'Spät-Veg' };
		case 'Bloom':
			if (w <= 2) return { opt: [1.0, 1.25], warn: [0.8, 1.5], stage: 'Blüte Stretch' };
			if (w <= 4) return { opt: [1.15, 1.4], warn: [0.9, 1.6], stage: 'Blüte früh' };
			if (w <= 6) return { opt: [1.25, 1.5], warn: [1.0, 1.7], stage: 'Blüte Peak' };
			return { opt: [1.3, 1.55], warn: [1.0, 1.75], stage: 'Blüte spät' };
		case 'Flush':
			return { opt: [1.3, 1.5], warn: [1.0, 1.7], stage: 'Flush' };
		default:
			return null; // Dry, Cure, Keimung, unbekannt → kein VPD-Ziel
	}
}

/** Liefert das Target-Band für eine Metric+Phase oder null. */
export function targetFor(metric: MetricKey, phase: string | null | undefined): { min: number; max: number } | null {
	if (!phase) return null;
	const m = PHASE_TARGETS[metric];
	return (m as Record<string, { min: number; max: number }>)[phase] ?? null;
}

/** Klassifiziert Wert als 'low' | 'in' | 'high' relativ zum Phase-Soll. null wenn kein Target. */
export function classifyValue(metric: MetricKey, phase: string | null | undefined, value: number): 'low' | 'in' | 'high' | null {
	const t = targetFor(metric, phase);
	if (!t) return null;
	if (value < t.min) return 'low';
	if (value > t.max) return 'high';
	return 'in';
}

/**
 * Berechnet segmentierte Phase-Targets für MiniChart.
 * Gibt Indizes in der serieDays-Reihenfolge zurück, an denen sich das Target ändert
 * (also Phasenübergänge — z.B. Veg→Bloom).
 *
 * Erwartet Check-ins mit einem `phase`-Feld und eine `dayOf`-Funktion die die Day-Position
 * eines Check-ins berechnet (typisch: dayOf(c) = Tage seit grow.started_at).
 */
export function phaseTargetSegments<T extends { phase?: string | null }>(
	metric: MetricKey,
	checkins: T[],
	serieDays: number[],
	dayOf: (c: T) => number,
): Array<{ atIndex: number; min: number; max: number }> {
	if (!serieDays.length) return [];
	const segs: Array<{ atIndex: number; min: number; max: number }> = [];
	let lastPhase: string | null = null;
	serieDays.forEach((d, i) => {
		const ci = checkins.find((c) => dayOf(c) === d);
		const ph = (ci?.phase as string) || 'Veg';
		if (ph !== lastPhase) {
			const t = targetFor(metric, ph);
			if (t) segs.push({ atIndex: i, min: t.min, max: t.max });
			lastPhase = ph;
		}
	});
	return segs;
}

/**
 * Berechnet "In-Range-Rate" für eine Metric über alle Check-ins.
 * Nutzt jeweils das Target der Phase, in der der Check-in war.
 * Returns: { total, inRange, low, high, rate (0..1) }
 */
export function inRangeStats<T extends { phase?: string | null }>(
	metric: MetricKey,
	values: Array<{ ci: T; value: number }>,
): { total: number; inRange: number; low: number; high: number; rate: number } {
	let inRange = 0, low = 0, high = 0, total = 0;
	for (const { ci, value } of values) {
		const cls = classifyValue(metric, ci.phase, value);
		if (cls === null) continue;
		total++;
		if (cls === 'in') inRange++;
		else if (cls === 'low') low++;
		else high++;
	}
	return { total, inRange, low, high, rate: total ? inRange / total : 0 };
}
