/**
 * Optimalbänder für die Klima-Graphen – identisch zu bridge/targets.py (Pi-Display + VPD-Automatik).
 *
 * - Temperatur/Luftfeuchte je Phase (gelten für die Lichtphase): Sämling/Veg 22–28 °C / 55–70 % ·
 *   Blüte 20–26 / 40–55 · Flush 18–24 / 35–50
 * - VPD: Sollwert-Kurve ± 0,15 kPa. Die Kurve läuft linear vom Anfangs- zum Endwert der Phase, danach halten:
 *   Sämling/Klon 0,5 → 0,8 (14 T) · Veg 0,8 → 1,2 (28 T) · Blüte 1,2 → 1,5 (42 T) · Flush 1,4.
 *   Die Rampenlängen kommen vom Pi (dort einstellbar), sonst diese Standardwerte.
 * - Ohne bekannte Phase kein Band (lieber nichts als etwas Falsches).
 */
import type { PhaseBoundary } from '$lib/utils/phase';

export type PhaseKind = 'seedling' | 'veg' | 'bloom' | 'flush';
export type BandMetric = 'temp' | 'rh' | 'vpd';
export type Ramp = Record<'seedling' | 'veg' | 'bloom', number>;

const DAY_MS = 86_400_000;
export const VPD_BAND = 0.15;
export const RAMP_DEFAULT: Ramp = { seedling: 14, veg: 28, bloom: 42 };
const VPD_CURVES: Record<'seedling' | 'veg' | 'bloom', [number, number]> = { seedling: [0.5, 0.8], veg: [0.8, 1.2], bloom: [1.2, 1.5] };
const FLUSH_VPD = 1.4;
const CLIMATE: Record<PhaseKind, { temp: [number, number]; rh: [number, number] }> = {
	seedling: { temp: [22, 28], rh: [55, 70] },
	veg: { temp: [22, 28], rh: [55, 70] },
	bloom: { temp: [20, 26], rh: [40, 55] },
	flush: { temp: [18, 24], rh: [35, 50] },
};
const PHASE_KIND: Record<string, PhaseKind> = { Keimung: 'seedling', Seedling: 'seedling', Clone: 'seedling', Veg: 'veg', Bloom: 'bloom', Flush: 'flush' };

export function phaseKind(phase: string | null | undefined): PhaseKind | null {
	return phase ? (PHASE_KIND[phase] ?? null) : null;
}

/** Sollwert der VPD-Kurve (wie targets.vpd_curve, ohne Ratenbegrenzung), auf 0,4–1,6 geklemmt. */
export function vpdCurve(kind: PhaseKind | null, days: number, ramp: Partial<Ramp> | null = null): number | null {
	if (kind === 'flush') return FLUSH_VPD;
	if (!kind) return null;
	const [a, b] = VPD_CURVES[kind];
	const r = ramp?.[kind] ?? RAMP_DEFAULT[kind];
	const f = Math.min(1, Math.max(0, days / r));
	return Math.min(1.6, Math.max(0.4, a + (b - a) * f));
}

/** Phase + Tage in der Phase zu einem Zeitpunkt (aus den Phasengrenzen des Grows). */
export function phaseAt(bounds: PhaseBoundary[], tMs: number): { kind: PhaseKind | null; days: number } | null {
	let cur: PhaseBoundary | null = null;
	for (const b of bounds) if (b.start_ms <= tMs && (!cur || b.start_ms >= cur.start_ms)) cur = b;
	return cur ? { kind: phaseKind(cur.phase), days: (tMs - cur.start_ms) / DAY_MS } : null;
}

/** Optimalband [min, max] einer Messgröße zu einem Zeitpunkt, oder null. */
export function bandAt(
	metric: BandMetric,
	bounds: PhaseBoundary[],
	tMs: number,
	ramp: Partial<Ramp> | null = null,
	vpdFloor: number | null = null,
): [number, number] | null {
	const p = phaseAt(bounds, tMs);
	if (!p?.kind) return null;
	if (metric === 'vpd') {
		const c = vpdCurve(p.kind, p.days, ramp);
		if (c === null) return null;
		const v = vpdFloor !== null ? Math.max(c, vpdFloor) : c; // Hand-Wert am Pi = Untergrenze der Automatik
		return [v - VPD_BAND, v + VPD_BAND];
	}
	return CLIMATE[p.kind][metric];
}
