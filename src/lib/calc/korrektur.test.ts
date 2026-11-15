import { describe, it, expect } from 'vitest';
import { calculate, clampKorrektur, formatECValue } from './nutrients';
import { calmagEC } from './calmag';

const BASE = {
	feedline_id: 'athena-pro', phase: 'Bloom', woche: 4, tag: 4, strain: '', reservoir_L: 10,
	wasserprofil: 'Mainz Petersaue', ec_einheit: 'mS/cm' as const, calmag_typ: 'A' as const,
	faktor_modus: 'Auto' as const, faktor_manuell: 100, hat_ro: false,
};

describe('Dünge-Korrektur', () => {
	it('Bereich −50…+25 in 5er-Schritten, ungültig → 0', () => {
		expect(clampKorrektur(undefined)).toBe(0);
		expect(clampKorrektur(NaN)).toBe(0);
		expect(clampKorrektur(-12)).toBe(-10);
		expect(clampKorrektur(-80)).toBe(-50);
		expect(clampKorrektur(40)).toBe(25);
	});

	it('−10 % senkt Basis-Dünger und Nährstoff-EC um 10 %, CalMag bleibt', () => {
		const a = calculate(BASE);
		const b = calculate({ ...BASE, korrektur_pct: -10 });
		expect(b.korrektur_pct).toBe(-10);
		expect(b.faktor_aktiv).toBeCloseTo(a.faktor_aktiv * 0.9, 0);
		for (const d of b.dosierungen) {
			const ref = a.dosierungen.find((x) => x.product.key === d.product.key)!;
			if (d.product.skaliert_mit_faktor === false) expect(d.menge_tank).toBeCloseTo(ref.menge_tank, 3);
			else expect(d.menge_tank).toBeCloseTo(ref.menge_tank * 0.9, 1);
		}
		expect(b.calmag.calmag_mLpL).toBe(a.calmag.calmag_mLpL);
		const naehrA = a.ec_soll - a.profil.ec - calmagEC(a.calmag);
		const naehrB = b.ec_soll - b.profil.ec - calmagEC(b.calmag);
		expect(naehrB).toBeCloseTo(naehrA * 0.9, 1);
	});

	it('+ darf über 100 % Schema gehen (Unterversorgung), aber höchstens +25 %', () => {
		const r = calculate({ ...BASE, faktor_modus: 'Manuell', faktor_manuell: 100, korrektur_pct: 50 });
		expect(r.korrektur_pct).toBe(25);
		expect(r.faktor_aktiv).toBeCloseTo(125, 0);
	});

	it('EC-Text je Einheit', () => {
		expect(formatECValue(1610.48, 'ppm500')).toBe('1610');
		expect(formatECValue(2.345, 'mS/cm')).toBe('2.35');
		const r = calculate({ ...BASE, ec_einheit: 'ppm500' });
		const step = r.mix_steps.find((s) => s.label === 'EC kontrollieren');
		if (step) expect(step.menge).toMatch(/^\d+ ppm500$/);
	});
});
