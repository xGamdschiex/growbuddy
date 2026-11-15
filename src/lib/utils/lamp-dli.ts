/**
 * DLI-Schätzung aus der Lampe (v1.6.6): Helligkeit × Lichtleistung (PPF) ÷ Zeltfläche × Lichtdauer.
 *
 * Bewusst als SCHÄTZUNG: Für die Mars-Hydro FC-E-4000 gibt es keine verlässliche PPF-Angabe – Standardwert
 * 1100 µmol/s (Klasse ~400 W bei ~2,7 µmol/J, vgl. FC-E4800: 480 W / 1331 µmol/s), vom Nutzer änderbar.
 * Dimmen wird als linear angenommen; ~15 % des Lichts gehen an Wänden/Rand verloren (Faktor 0,85).
 * Gemessene PPFD-Werte (Messgerät/App) sind immer genauer.
 */

export const PPF_KEY = 'growbuddy_lamp_ppf';
export const AREA_KEY = 'growbuddy_tent_area_cm';
export const DEFAULT_PPF = 1100;
const USABLE = 0.85;
const MIN_LEVEL = 10;

export function readNumber(key: string, fallback: number): number {
	try {
		const v = Number(localStorage.getItem(key));
		return Number.isFinite(v) && v > 0 ? v : fallback;
	} catch {
		return fallback;
	}
}

export function writeNumber(key: string, v: number): void {
	try {
		localStorage.setItem(key, String(v));
	} catch {
		/* nur diese Sitzung */
	}
}

/** Zeltfläche in m² aus dem Grow-Feld `space` ("80x80", "130x80"); null bei outdoor/unbekannt. */
export function areaFromSpace(space: string | undefined | null): number | null {
	const m = /^(\d{2,3})\s*x\s*(\d{2,3})$/i.exec((space ?? '').trim());
	return m ? (Number(m[1]) * Number(m[2])) / 10_000 : null;
}

/** Mittlere PPFD (µmol/m²/s) bei gegebener Helligkeit. */
export function estimatePPFD(ppf100: number, levelPct: number, areaM2: number): number {
	if (areaM2 <= 0) return 0;
	return (ppf100 * (Math.max(0, Math.min(100, levelPct)) / 100) * USABLE) / areaM2;
}

/**
 * DLI (mol/m²/Tag) für einen Tag: Lichtdauer bei Ziel-Helligkeit, Sonnenauf-/-untergang als lineare Rampe
 * von 10 % auf das Ziel (zählt im Mittel mit (10+Ziel)/2).
 */
export function estimateDLI(ppf100: number, areaM2: number, lightMin: number, levelPct: number, riseMin = 0, setMin = 0): number {
	const full = estimatePPFD(ppf100, levelPct, areaM2);
	const rampAvg = estimatePPFD(ppf100, (Math.max(MIN_LEVEL, Math.min(levelPct, 100)) + MIN_LEVEL) / 2, areaM2);
	const rampMin = Math.min(lightMin, riseMin + setMin);
	const plateauMin = Math.max(0, lightMin - rampMin);
	return (full * plateauMin * 60 + rampAvg * rampMin * 60) / 1_000_000;
}
