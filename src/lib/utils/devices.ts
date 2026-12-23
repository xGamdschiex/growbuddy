/**
 * Geräte (Lampe/Abluft über die Pi-Bridge) — reine Hilfsfunktionen, ohne Supabase.
 * Zeiten sind Sekunden seit Epoch nach DB-Uhr, nicht nach Handy-Uhr.
 */

export type HistoryRange = '6h' | '12h' | '24h' | '7d' | '30d';

export interface HistoryPoint {
	t: number;
	temp_c: number | null;
	rh: number | null;
	fan_pct: number | null;
	fan_rpm: number | null;
	lamp_pct: number | null;
	lamp_on: boolean | null;
	/** Gültiges VPD-Ziel in diesem Zeitraum (ab SQL v1.7.8; fehlt bei älteren Daten) */
	vpd_target?: number | null;
	/** Außensensor (ab SQL v1.7.11; null/fehlt = kein Außensensor) */
	out_temp_c?: number | null;
	out_rh?: number | null;
}

/** Die Bridge meldet sich spätestens alle 10 s; nach 90 s Funkstille gilt sie als offline. */
export const BRIDGE_ONLINE_S = 90;

export function bridgeOnline(lastSeenS: number | null | undefined, nowS: number, maxAgeS = BRIDGE_ONLINE_S): boolean {
	return typeof lastSeenS === 'number' && nowS - lastSeenS <= maxAgeS;
}

/** Kopplungscode-Eingabe: nur Buchstaben/Ziffern, groß, höchstens 8 Zeichen. */
export function normalizePairCode(input: string): string {
	return input.toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 8);
}

export function formatPairCode(input: string): string {
	const c = normalizePairCode(input);
	return c.length > 4 ? `${c.slice(0, 4)}-${c.slice(4)}` : c;
}

export function clampLevel(value: number, min: number, max: number): number {
	return Math.max(min, Math.min(max, Math.round(value)));
}

/** Zeitraum → Spanne + Raster: höchstens 360 Punkte, nie feiner als die 5-Minuten-Zeilen der Bridge. */
export function pickBucket(range: HistoryRange): { spanS: number; bucketS: number } {
	if (range === '6h') return { spanS: 6 * 3600, bucketS: 300 };
	if (range === '12h') return { spanS: 12 * 3600, bucketS: 300 };
	if (range === '24h') return { spanS: 86400, bucketS: 300 };
	if (range === '7d') return { spanS: 7 * 86400, bucketS: 1800 };
	return { spanS: 30 * 86400, bucketS: 7200 };
}

/** Fenster [from, to) am Raster ausgerichtet; `to` ist das Ende des gerade laufenden Rasters. */
export function historyWindow(nowS: number, range: HistoryRange): { fromS: number; toS: number; bucketS: number } {
	const { spanS, bucketS } = pickBucket(range);
	const toS = (Math.floor(nowS / bucketS) + 1) * bucketS;
	return { fromS: toS - spanS, toS, bucketS };
}

/** Legt Messpunkte ins feste Zeitraster. Fehlende Slots bleiben null → Lücke statt durchgezogener Linie. */
export function fillGaps<T extends { t: number }>(points: T[], fromS: number, toS: number, bucketS: number): (T | null)[] {
	const n = Math.max(0, Math.round((toS - fromS) / bucketS));
	const slots: (T | null)[] = new Array(n).fill(null);
	for (const p of points) {
		const i = Math.floor((p.t - fromS) / bucketS);
		if (i >= 0 && i < n) slots[i] = p;
	}
	return slots;
}

export interface ChartBox {
	width: number;
	height: number;
	padX: number;
	padTop: number;
	padBottom: number;
}

/** Wertebereich mit etwas Luft; null, wenn es keinen einzigen Wert gibt. */
export function yDomain(values: (number | null)[]): { min: number; max: number } | null {
	let min = Infinity;
	let max = -Infinity;
	for (const v of values) {
		if (v === null || !Number.isFinite(v)) continue;
		if (v < min) min = v;
		if (v > max) max = v;
	}
	if (min === Infinity) return null;
	const pad = (max - min || Math.abs(max) || 1) * 0.08;
	return { min: min - pad, max: max + pad };
}

export function xAt(i: number, n: number, box: ChartBox): number {
	return box.padX + (n <= 1 ? 0.5 : i / (n - 1)) * (box.width - 2 * box.padX);
}

export function yAt(v: number, domain: { min: number; max: number }, box: ChartBox): number {
	const h = box.height - box.padTop - box.padBottom;
	return box.padTop + (1 - (v - domain.min) / (domain.max - domain.min || 1)) * h;
}

/** SVG-Pfad der Reihe. Bei null wird abgesetzt; ein einzelner Punkt zwischen Lücken bleibt als Tupfer sichtbar. */
export function linePath(values: (number | null)[], domain: { min: number; max: number }, box: ChartBox): string {
	const n = values.length;
	let d = '';
	let run = 0;
	for (let i = 0; i < n; i++) {
		const v = values[i];
		if (v === null || !Number.isFinite(v)) {
			if (run === 1) d += ' l0.01 0';
			run = 0;
			continue;
		}
		d += `${d ? ' ' : ''}${run === 0 ? 'M' : 'L'}${xAt(i, n, box).toFixed(1)} ${yAt(v, domain, box).toFixed(1)}`;
		run++;
	}
	if (run === 1) d += ' l0.01 0';
	return d;
}

/**
 * Dunkelphasen (Lampe aus) als x-Bereiche fürs Diagramm. Slots ohne Messwert beenden einen Bereich
 * (unbekannt ≠ dunkel). Jeder Slot belegt eine Rasterbreite um seinen Punkt, begrenzt auf die Zeichenfläche.
 */
export function darkBands(lampOn: (boolean | null | undefined)[], box: ChartBox): { x: number; w: number }[] {
	const n = lampOn.length;
	if (n === 0) return [];
	const left = box.padX;
	const right = box.width - box.padX;
	const half = n <= 1 ? (right - left) / 2 : (right - left) / (n - 1) / 2;
	const out: { x: number; w: number }[] = [];
	let start = -1;
	for (let i = 0; i <= n; i++) {
		const dark = i < n && lampOn[i] === false;
		if (dark && start < 0) start = i;
		if (!dark && start >= 0) {
			const x0 = Math.max(left, xAt(start, n, box) - half);
			const x1 = Math.min(right, xAt(i - 1, n, box) + half);
			out.push({ x: x0, w: x1 - x0 });
			start = -1;
		}
	}
	return out;
}

/** Mittelwerte Temperatur / rF / VPD über die vorhandenen Messpunkte (VPD je Punkt, dann gemittelt). */
/** Absolute Feuchte in g/m³ (Magnus) */
export function absHumidity(tempC: number, rh: number): number {
	return (6.112 * Math.exp((17.67 * tempC) / (tempC + 243.5)) * rh * 2.1674) / (273.15 + tempC);
}

/** Klima bei anderer Lüfterstufe (wie Bridge climate_at_level): Abstand innen–außen ∝ 1/Luftmenge, Luftmenge ∝ Stufe. */
export function climateAtLevel(
	tempIn: number, rhIn: number, outTemp: number, outRh: number, level: number, targetLevel: number,
	vpdOf: (t: number, rh: number) => number,
): { temp: number; vpd: number } | null {
	if (!(level > 0) || !(targetLevel > 0)) return null;
	const f = level / targetLevel;
	const t = outTemp + (tempIn - outTemp) * f;
	const ahOut = absHumidity(outTemp, outRh);
	const ah = ahOut + (absHumidity(tempIn, rhIn) - ahOut) * f;
	return { temp: t, vpd: vpdOf(t, Math.min(100, (ah / absHumidity(t, 100)) * 100)) };
}

/** Gemessen erreichbarer VPD, wenn er unter dem Ziel liegt (Lüfterregelung an) – sonst null. */
export function vpdCeiling(fanReg: { on: boolean; best: { level: number; src: string; reach: number | null } | null } | null,
	target: number | null): { reach: number; level: number } | null {
	const b = fanReg?.on ? fanReg.best : null;
	if (!b || b.src !== 'measured' || b.reach === null || target === null || b.reach >= target - 0.05) return null;
	return { reach: b.reach, level: b.level };
}

/** Bewertung wie Bridge fanreg_cost (0 = ideal): Abstand zum VPD-Band + Kälte. Wärme zählt bewusst nicht (Luftfeuchte vor Temperatur). */
export function fanregCost(vpd: number, temp: number, target: number | null): number {
	let c = 0;
	if (target !== null) c += Math.max(0, target - 0.05 - vpd) + Math.max(0, vpd - target - 0.15);
	c += 0.1 * Math.max(0, 18 - temp);
	return c;
}

/** Voraussichtlich beste Lüfterstufe zwischen lo und hi (wie Bridge best_level). Grobe Schätzung. */
export function bestLevel(
	tempIn: number, rhIn: number, outTemp: number, outRh: number, level: number, lo: number, hi: number, target: number | null,
	vpdOf: (t: number, rh: number) => number,
): { level: number; vpd: number; temp: number } | null {
	let best: { cost: number; level: number; vpd: number; temp: number } | null = null;
	for (let lv = lo; lv <= hi; lv++) {
		const c = climateAtLevel(tempIn, rhIn, outTemp, outRh, level, lv, vpdOf);
		if (!c) return null;
		const cost = fanregCost(c.vpd, c.temp, target);
		if (!best || cost < best.cost - 1e-9) best = { cost, level: lv, vpd: c.vpd, temp: c.temp };
	}
	return best && { level: best.level, vpd: best.vpd, temp: best.temp };
}

export function climateAverages(points: HistoryPoint[], vpdOf: (t: number, rh: number, lampOn: boolean | null) => number): { temp: number | null; rh: number | null; vpd: number | null } {
	const mean = (xs: number[]) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null);
	const temps = points.map((p) => p.temp_c).filter((v): v is number => v !== null && Number.isFinite(v));
	const rhs = points.map((p) => p.rh).filter((v): v is number => v !== null && Number.isFinite(v));
	const vpds = points.filter((p) => p.temp_c !== null && p.rh !== null).map((p) => vpdOf(p.temp_c as number, p.rh as number, p.lamp_on));
	return { temp: mean(temps), rh: mean(rhs), vpd: mean(vpds) };
}

/** Fläche eines Bands [min, max] je Slot: je zusammenhängender Strecke oben hin, unten zurück. */
export function bandArea(bands: ([number, number] | null)[], domain: { min: number; max: number }, box: ChartBox): string {
	const n = bands.length;
	const half = n > 1 ? (box.width - 2 * box.padX) / (n - 1) / 2 : 0;
	const x = (i: number, side: number) => Math.min(box.width - box.padX, Math.max(box.padX, xAt(i, n, box) + side * half)).toFixed(1);
	let d = '';
	for (let i = 0; i < n; ) {
		if (!bands[i]) {
			i++;
			continue;
		}
		let j = i;
		while (j + 1 < n && bands[j + 1]) j++;
		const top: string[] = [];
		const bottom: string[] = [];
		for (let k = i; k <= j; k++) {
			const [lo, hi] = bands[k]!;
			const yHi = yAt(hi, domain, box).toFixed(1);
			const yLo = yAt(lo, domain, box).toFixed(1);
			top.push(`${x(k, -1)} ${yHi}`, `${x(k, 1)} ${yHi}`);
			bottom.unshift(`${x(k, 1)} ${yLo}`, `${x(k, -1)} ${yLo}`);
		}
		d += `M${top.join(' L')} L${bottom.join(' L')} Z `;
		i = j + 1;
	}
	return d.trim();
}

/**
 * Ziellinie als Treppenpfad aus dem Verlauf (welches Ziel wann galt). Lücken = keine Linie.
 * Der letzte Slot darf das aktuelle Ziel bekommen (live), damit die Linie bis „jetzt“ reicht.
 */
export function stepPath(values: (number | null)[], domain: { min: number; max: number }, box: ChartBox): string {
	const n = values.length;
	if (n === 0) return '';
	const half = n > 1 ? (box.width - 2 * box.padX) / (n - 1) / 2 : 0;
	const clampX = (x: number) => Math.min(box.width - box.padX, Math.max(box.padX, x));
	let d = '';
	let prev: number | null = null;
	for (let i = 0; i < n; i++) {
		const v = values[i];
		if (v === null || !Number.isFinite(v)) {
			prev = null;
			continue;
		}
		const y = yAt(v, domain, box).toFixed(1);
		const x0 = clampX(xAt(i, n, box) - half).toFixed(1);
		const x1 = clampX(xAt(i, n, box) + half).toFixed(1);
		d += prev === null ? `${d ? ' ' : ''}M${x0} ${y} L${x1} ${y}` : ` L${x0} ${y} L${x1} ${y}`;
		prev = v;
	}
	return d;
}

/** Nächster vorhandener Wert zu einer Position 0..1 auf der x-Achse (für den Tipp-Tooltip). */
export function nearestIndex(values: (number | null)[], ratio: number): number | null {
	const n = values.length;
	if (n === 0) return null;
	const at = Math.max(0, Math.min(n - 1, Math.round(ratio * (n - 1))));
	for (let off = 0; off < n; off++) {
		if (at - off >= 0 && values[at - off] !== null) return at - off;
		if (at + off < n && values[at + off] !== null) return at + off;
	}
	return null;
}
