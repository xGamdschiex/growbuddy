/**
 * Display Preferences Store (v1.4.23+)
 *
 * Zentrale Single-Source-of-Truth für Anzeige-Einstellungen, die quer durch die App
 * konsistent sein müssen:
 *  - EC-Anzeige-Einheit (mS/cm / µS/cm / ppm500 / ppm700)
 *  - System-Faktor-Overrides (Topf/AutoPot/DWC/RDWC)
 *
 * Migration: Liest beim ersten Laden den alten `growbuddy_ec_unit`-Key sowie
 * `growbuddy_calc.ec_einheit` (falls vorhanden) und übernimmt den Wert.
 */

import { writable } from 'svelte/store';
import { safeSetItem } from '$lib/utils/storage-safe';
import type { ECEinheit } from '$lib/calc/units';
import { STORAGE_KEYS } from '$lib/constants';

export type SystemTyp = 'topf' | 'autopot' | 'dwc' | 'rdwc';

export interface DisplayPrefs {
	ec_einheit: ECEinheit;
	/** Optionale User-Overrides für Hydrofaktor pro System-Typ. */
	system_faktor: Partial<Record<SystemTyp, number>>;
}

/** Wissenschaftlich begründete Defaults — User kann pro System überschreiben. */
export const SYSTEM_FAKTOR_DEFAULTS: Record<SystemTyp, number> = {
	topf: 1.0,
	autopot: 0.85,
	dwc: 0.65,
	rdwc: 0.68,
};

const DEFAULT: DisplayPrefs = {
	ec_einheit: 'mS/cm',
	system_faktor: {},
};

const VALID_UNITS: ECEinheit[] = ['mS/cm', 'µS/cm', 'ppm500', 'ppm700'];

function loadState(): DisplayPrefs {
	if (typeof window === 'undefined') return DEFAULT;
	try {
		const raw = localStorage.getItem(STORAGE_KEYS.displayPrefs);
		if (raw) {
			const parsed = JSON.parse(raw);
			return {
				...DEFAULT,
				...parsed,
				ec_einheit: VALID_UNITS.includes(parsed.ec_einheit) ? parsed.ec_einheit : DEFAULT.ec_einheit,
				system_faktor: parsed.system_faktor ?? {},
			};
		}

		// Migration: alter ec_unit-Key
		const legacyUnit = localStorage.getItem(STORAGE_KEYS.ecUnit);
		if (legacyUnit && VALID_UNITS.includes(legacyUnit as ECEinheit)) {
			return { ...DEFAULT, ec_einheit: legacyUnit as ECEinheit };
		}

		// Migration: aus calc-Store
		const calcRaw = localStorage.getItem(STORAGE_KEYS.calc);
		if (calcRaw) {
			const calc = JSON.parse(calcRaw);
			if (calc.ec_einheit && VALID_UNITS.includes(calc.ec_einheit)) {
				return { ...DEFAULT, ec_einheit: calc.ec_einheit };
			}
		}
	} catch {
		/* fallthrough */
	}
	return DEFAULT;
}

function createDisplayPrefsStore() {
	const { subscribe, set, update } = writable<DisplayPrefs>(loadState());

	subscribe((state) => {
		safeSetItem(STORAGE_KEYS.displayPrefs, JSON.stringify(state));
	});

	return {
		subscribe,
		set,
		update,
		setEcEinheit(unit: ECEinheit) {
			update((s) => ({ ...s, ec_einheit: unit }));
		},
		setSystemFaktor(system: SystemTyp, value: number | null) {
			update((s) => {
				const next = { ...s.system_faktor };
				if (value === null || value === undefined || isNaN(value)) {
					delete next[system];
				} else {
					next[system] = clamp(value, 0.3, 1.2);
				}
				return { ...s, system_faktor: next };
			});
		},
		resetSystemFaktor(system: SystemTyp) {
			update((s) => {
				const next = { ...s.system_faktor };
				delete next[system];
				return { ...s, system_faktor: next };
			});
		},
		reset() {
			set({ ...DEFAULT });
		},
	};
}

export const displayPrefs = createDisplayPrefsStore();

/** Liefert den effektiven System-Faktor (User-Override oder Default). */
export function effectiveSystemFaktor(system: SystemTyp, prefs: DisplayPrefs): number {
	const override = prefs.system_faktor[system];
	if (override !== undefined && !isNaN(override)) {
		return override;
	}
	return SYSTEM_FAKTOR_DEFAULTS[system];
}

function clamp(n: number, min: number, max: number): number {
	return Math.max(min, Math.min(max, n));
}
