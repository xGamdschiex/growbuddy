/**
 * Grow-Fortschritt + Phasen-Farbe — geteilt zwischen Dashboard & Grow-Liste.
 *
 * `growProgressPct` ist eine grobe Schätzung (Lead-Phase + Veg + Ø Blütezeit),
 * nur für den visuellen Fortschrittsbalken gedacht — keine exakte Prognose.
 */
import type { Grow } from '$lib/stores/grow';
import { getActiveStrainEntries } from '$lib/utils/grow-strains';

/** Hex-Farbe für eine Phase (für Inline-SVG/Style; spiegelt die Chart-/Phasen-Farben). */
export function phaseHex(phase: string): string {
	const p = phase.toLowerCase();
	if (p.includes('bloom') || p.includes('blüte')) return '#a855f7'; // gb-accent
	if (p.includes('flush')) return '#f59e0b'; // gb-warning
	if (p.includes('klon') || p.includes('clone') || p.includes('keim') || p.includes('seed')) return '#84cc16'; // gb-nutrient
	return '#22c55e'; // gb-green (Veg/Default)
}

/** Grober Fortschritt (0–100 %) durch den Gesamt-Zyklus: Lead + Veg + Ø Blütezeit. */
export function growProgressPct(grow: Grow, days: number): number {
	const defVeg = grow.strain_type === 'auto' ? 4 : 5;
	const defFlo = grow.strain_type === 'auto' ? 5 : 9;
	const veg = grow.veg_weeks && grow.veg_weeks > 0 ? grow.veg_weeks : defVeg;
	const entries = getActiveStrainEntries(grow);
	const tp = entries.reduce((s, e) => s + (e.plant_count || 0), 0) || 1;
	const flo = entries.length
		? entries.reduce((s, e) => s + (e.flowering_weeks ?? defFlo) * (e.plant_count || 0), 0) / tp
		: defFlo;
	const lead = grow.propagation === 'seedling' ? (grow.germination_days ?? 5) / 7
		: grow.propagation === 'steckling' ? 2 : 0;
	const totalDays = Math.max(1, (lead + veg + flo) * 7);
	return Math.max(0, Math.min(100, Math.round((days / totalDays) * 100)));
}
