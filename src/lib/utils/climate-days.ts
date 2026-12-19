/**
 * Klima je Tag (v1.7.9): eine Quelle für alle Klima-Statistiken eines Grows.
 *
 * - Tage mit Sensorverlauf (Pi-Bridge): Ø der Lichtphase (Temp/rF/VPD), dazu Ø Dunkelphase + Lichtstunden.
 *   VPD wird je Messpunkt gerechnet und dann gemittelt (nicht aus Ø Temp/Ø rF).
 * - Tage ohne Sensor: Mittel der Check-in-Werte dieses Tages (Handeingabe, wie bisher).
 * - Sollbereich je Tag aus climate-targets (identisch zu Pi-Display + VPD-Automatik).
 */
import { calcVPD } from '$lib/data/science';
import type { CheckIn } from '$lib/stores/grow';
import type { HistoryPoint } from '$lib/utils/devices';
import { dayKey, type PhaseBoundary } from '$lib/utils/phase';
import { bandAt, type BandMetric, type Ramp } from '$lib/utils/climate-targets';

export interface SensorDay {
	/** Lokale Mitternacht (ms) */
	day: number;
	temp: number | null;
	rh: number | null;
	vpd: number | null;
	tempNight: number | null;
	rhNight: number | null;
	/** Stunden mit Licht an (aus den Messpunkten hochgerechnet) */
	lightH: number | null;
	/** Messpunkte des Tages */
	n: number;
}

export interface ClimateDay {
	day: number;
	/** Phase an diesem Tag (aus den Phasengrenzen) */
	phase: string;
	/** Woche in der Phase (1-basiert) */
	week: number;
	temp: number | null;
	rh: number | null;
	vpd: number | null;
	tempNight: number | null;
	rhNight: number | null;
	lightH: number | null;
	source: 'sensor' | 'checkin';
}

const DAY_MS = 86_400_000;
/** Ein Sensortag zählt erst ab so vielen Messpunkten (bei Stundenraster: 6 h) – sonst Handwerte. */
const MIN_POINTS = 6;

function mean(sum: number, n: number): number | null {
	return n > 0 ? sum / n : null;
}

/** Messpunkte (beliebiges Raster ≤ 1 Tag) zu Tageswerten, Licht- und Dunkelphase getrennt. */
export function sensorDays(points: HistoryPoint[], bucketS: number): SensorDay[] {
	type Acc = { t: number; tn: number; rh: number; rhn: number; v: number; vn: number; tN: number; tNn: number; rhN: number; rhNn: number; on: number; lit: number; n: number };
	const acc = new Map<number, Acc>();
	for (const p of points) {
		if (p.temp_c === null && p.rh === null) continue;
		const d = dayKey(p.t * 1000);
		const a = acc.get(d) ?? { t: 0, tn: 0, rh: 0, rhn: 0, v: 0, vn: 0, tN: 0, tNn: 0, rhN: 0, rhNn: 0, on: 0, lit: 0, n: 0 };
		a.n++;
		// Ohne Lampen-Info (null) als Lichtphase werten – Zelte ohne gekoppelte Lampe
		const dark = p.lamp_on === false;
		if (p.lamp_on !== null) { a.lit++; if (p.lamp_on) a.on++; }
		if (dark) {
			if (p.temp_c !== null) { a.tN += p.temp_c; a.tNn++; }
			if (p.rh !== null) { a.rhN += p.rh; a.rhNn++; }
		} else {
			if (p.temp_c !== null) { a.t += p.temp_c; a.tn++; }
			if (p.rh !== null) { a.rh += p.rh; a.rhn++; }
			if (p.temp_c !== null && p.rh !== null) { a.v += calcVPD(p.temp_c, p.rh); a.vn++; }
		}
		acc.set(d, a);
	}
	const perDay = DAY_MS / 1000 / bucketS;
	return [...acc.entries()]
		.sort((x, y) => x[0] - y[0])
		.map(([day, a]) => ({
			day,
			temp: mean(a.t, a.tn),
			rh: mean(a.rh, a.rhn),
			vpd: mean(a.v, a.vn),
			tempNight: mean(a.tN, a.tNn),
			rhNight: mean(a.rhN, a.rhNn),
			// Lichtstunden nur bei (fast) vollständigem Tag – sonst verzerrt ein Teiltag die Zahl
			lightH: a.lit >= perDay * 0.8 ? (a.on / a.lit) * 24 : null,
			n: a.n,
		}));
}

function phaseOn(bounds: PhaseBoundary[], dayMs: number): { phase: string; week: number } | null {
	let cur: PhaseBoundary | null = null;
	for (const b of bounds) if (b.start_ms <= dayMs + DAY_MS / 2) cur = b;
	if (!cur) return null;
	const daysIn = Math.max(1, Math.round((dayMs - dayKey(cur.start_ms)) / DAY_MS) + 1);
	return { phase: cur.phase, week: Math.ceil(daysIn / 7) };
}

/**
 * Klima-Tage eines Grows: Sensortage (ab MIN_POINTS Messpunkten) haben Vorrang,
 * sonst Ø der Check-in-Werte des Tages. Nur Tage mit Phase (ab Grow-Start).
 */
export function climateDays(checkins: CheckIn[], bounds: PhaseBoundary[], sensor: SensorDay[] = []): ClimateDay[] {
	const out = new Map<number, ClimateDay>();
	for (const s of sensor) {
		if (s.n < MIN_POINTS) continue;
		const pos = phaseOn(bounds, s.day);
		if (!pos) continue;
		out.set(s.day, { day: s.day, ...pos, temp: s.temp, rh: s.rh, vpd: s.vpd, tempNight: s.tempNight, rhNight: s.rhNight, lightH: s.lightH, source: 'sensor' });
	}
	const manual = new Map<number, { t: number[]; rh: number[]; v: number[]; phase: string; week: number }>();
	for (const c of checkins) {
		const d = dayKey(new Date(c.created_at).getTime());
		if (out.has(d)) continue;
		if (c.temp === null && c.rh === null && c.vpd === null) continue;
		const m = manual.get(d) ?? { t: [], rh: [], v: [], phase: c.phase, week: c.week };
		if (typeof c.temp === 'number') m.t.push(c.temp);
		if (typeof c.rh === 'number') m.rh.push(c.rh);
		const v = typeof c.vpd === 'number' ? c.vpd : typeof c.temp === 'number' && typeof c.rh === 'number' ? calcVPD(c.temp, c.rh) : null;
		if (v !== null) m.v.push(v);
		manual.set(d, m);
	}
	const avg = (xs: number[]) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null);
	for (const [day, m] of manual) {
		out.set(day, { day, phase: m.phase, week: m.week, temp: avg(m.t), rh: avg(m.rh), vpd: avg(m.v), tempNight: null, rhNight: null, lightH: null, source: 'checkin' });
	}
	return [...out.values()].sort((a, b) => a.day - b.day);
}

/** Sollbereich eines Tages (Mittag), wie Pi/Graphen. */
export function dayBand(metric: BandMetric, bounds: PhaseBoundary[], dayMs: number, ramp: Partial<Ramp> | null = null): [number, number] | null {
	return bandAt(metric, bounds, dayMs + DAY_MS / 2, ramp);
}

export interface PhaseClimateRow {
	phase: string;
	days: number;
	sensorDays: number;
	temp: number | null;
	tempNight: number | null;
	rh: number | null;
	vpd: number | null;
	/** Anteil Tage mit Ø-VPD im Tages-Sollbereich (0–100) */
	vpdOk: number | null;
	lightH: number | null;
}

/** Klima-Tage je Phase zusammengefasst (Reihenfolge wie die Phasengrenzen). */
export function climatePerPhase(days: ClimateDay[], bounds: PhaseBoundary[], ramp: Partial<Ramp> | null = null): PhaseClimateRow[] {
	const groups = new Map<string, ClimateDay[]>();
	for (const d of days) groups.set(d.phase, [...(groups.get(d.phase) ?? []), d]);
	const avg = (xs: (number | null)[]) => {
		const v = xs.filter((x): x is number => x !== null);
		return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null;
	};
	const order = bounds.map((b) => b.phase);
	return [...groups.entries()]
		.sort((a, b) => order.indexOf(a[0]) - order.indexOf(b[0]))
		.map(([phase, ds]) => ({
			phase,
			days: ds.length,
			sensorDays: ds.filter((d) => d.source === 'sensor').length,
			temp: avg(ds.map((d) => d.temp)),
			tempNight: avg(ds.map((d) => d.tempNight)),
			rh: avg(ds.map((d) => d.rh)),
			vpd: avg(ds.map((d) => d.vpd)),
			vpdOk: bandStats(ds, 'vpd', bounds, ramp).okPercent,
			lightH: avg(ds.map((d) => d.lightH)),
		}));
}

export interface BandStats {
	total: number;
	ok: number;
	low: number;
	high: number;
	okPercent: number | null;
}

/** Wie viele Klima-Tage lagen im Sollbereich ihres Tages? */
export function bandStats(days: ClimateDay[], metric: BandMetric, bounds: PhaseBoundary[], ramp: Partial<Ramp> | null = null): BandStats {
	let total = 0, ok = 0, low = 0, high = 0;
	for (const d of days) {
		const v = d[metric];
		if (v === null) continue;
		const band = dayBand(metric, bounds, d.day, ramp);
		if (!band) continue;
		total++;
		if (v < band[0]) low++;
		else if (v > band[1]) high++;
		else ok++;
	}
	return { total, ok, low, high, okPercent: total ? Math.round((ok / total) * 100) : null };
}
