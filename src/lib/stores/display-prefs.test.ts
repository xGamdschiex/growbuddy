import { describe, it, expect, beforeEach } from 'vitest';
import { get } from 'svelte/store';
import { displayPrefs, effectiveSystemFaktor, SYSTEM_FAKTOR_DEFAULTS } from './display-prefs';

beforeEach(() => {
	displayPrefs.reset();
});

describe('displayPrefs — EC-Einheit', () => {
	it('Default = mS/cm', () => {
		expect(get(displayPrefs).ec_einheit).toBe('mS/cm');
	});

	it('setEcEinheit speichert µS/cm', () => {
		displayPrefs.setEcEinheit('µS/cm');
		expect(get(displayPrefs).ec_einheit).toBe('µS/cm');
	});

	it('alle 4 Einheiten erlaubt', () => {
		for (const u of ['mS/cm', 'µS/cm', 'ppm500', 'ppm700'] as const) {
			displayPrefs.setEcEinheit(u);
			expect(get(displayPrefs).ec_einheit).toBe(u);
		}
	});
});

describe('displayPrefs — System-Faktor', () => {
	it('ohne Override → Default-Wert', () => {
		const prefs = { ec_einheit: 'mS/cm' as const, system_faktor: {} };
		expect(effectiveSystemFaktor('dwc', prefs)).toBe(SYSTEM_FAKTOR_DEFAULTS.dwc);
		expect(effectiveSystemFaktor('topf', prefs)).toBe(1.0);
	});

	it('mit Override → Override-Wert', () => {
		const prefs = { ec_einheit: 'mS/cm' as const, system_faktor: { dwc: 0.7 } };
		expect(effectiveSystemFaktor('dwc', prefs)).toBe(0.7);
	});

	it('setSystemFaktor speichert + clamped auf [0.3, 1.2]', () => {
		displayPrefs.setSystemFaktor('dwc', 0.7);
		expect(get(displayPrefs).system_faktor.dwc).toBe(0.7);
		displayPrefs.setSystemFaktor('dwc', 99);
		expect(get(displayPrefs).system_faktor.dwc).toBe(1.2);
		displayPrefs.setSystemFaktor('dwc', 0.01);
		expect(get(displayPrefs).system_faktor.dwc).toBe(0.3);
	});

	it('resetSystemFaktor entfernt Override', () => {
		displayPrefs.setSystemFaktor('dwc', 0.7);
		displayPrefs.resetSystemFaktor('dwc');
		expect(get(displayPrefs).system_faktor.dwc).toBeUndefined();
	});

	it('Defaults: topf=1.0, autopot=0.85, dwc=0.65, rdwc=0.68', () => {
		expect(SYSTEM_FAKTOR_DEFAULTS.topf).toBe(1.0);
		expect(SYSTEM_FAKTOR_DEFAULTS.autopot).toBe(0.85);
		expect(SYSTEM_FAKTOR_DEFAULTS.dwc).toBe(0.65);
		expect(SYSTEM_FAKTOR_DEFAULTS.rdwc).toBe(0.68);
	});
});

describe('displayPrefs — System-Faktor wirkt auf Calc-Engine', () => {
	it('DWC Override 0.5 reduziert EC-Soll gegenüber Default 0.65', async () => {
		const { calculate } = await import('$lib/calc/nutrients');
		const baseInput = {
			feedline_id: 'athena-pro',
			wasserprofil: 'RO / Destilliert',
			phase: 'Veg' as const,
			woche: 2,
			tag: 4,
			strain: 'Test',
			reservoir_L: 10,
			faktor_modus: 'Manuell' as const,
			faktor_manuell: 100,
			calmag_typ: 'A' as const,
			ec_einheit: 'mS/cm' as const,
			hat_ro: true,
			medium: 'coco' as const,
			system: 'dwc' as const,
		};
		displayPrefs.resetSystemFaktor('dwc');
		const ecDefault = calculate(baseInput).ec_soll;
		displayPrefs.setSystemFaktor('dwc', 0.5);
		const ecOverride = calculate(baseInput).ec_soll;
		displayPrefs.resetSystemFaktor('dwc');
		expect(ecOverride).toBeLessThan(ecDefault);
	});
});
