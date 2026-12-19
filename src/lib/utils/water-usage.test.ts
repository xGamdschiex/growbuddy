import { describe, it, expect } from 'vitest';
import { waterEntries, perDayByPhase } from './water-usage';

const ci = (iso: string, ml: number, mode: 'hand' | 'reservoir' = 'hand') =>
	({ created_at: iso, water_ml: ml, water_mode: mode, nutrients_given: true, phase: 'Veg' }) as any;

describe('water-usage', () => {
	it('Verbrauch = Menge / Tage seit voriger Gabe, erste Gabe ohne Rate', () => {
		const e = waterEntries([ci('2026-12-01T12:00:00Z', 10000), ci('2026-12-05T12:00:00Z', 20000)]);
		expect(e[0].perDay).toBeNull();
		expect(e[1].perDay).toBeCloseTo(5, 5);
	});
	it('erste Tankfüllung nach Handgießen zählt nicht als Verbrauch', () => {
		const e = waterEntries([ci('2026-12-01T12:00:00Z', 2000), ci('2026-12-02T12:00:00Z', 25000, 'reservoir'), ci('2026-12-07T12:00:00Z', 20000, 'reservoir')]);
		expect(e[1].perDay).toBeNull();
		expect(e[2].perDay).toBeCloseTo(4, 5);
	});
	it('Ø je Phase gewichtet über die Tage', () => {
		const e = waterEntries([ci('2026-12-01T12:00:00Z', 10000), ci('2026-12-03T12:00:00Z', 10000), ci('2026-12-08T12:00:00Z', 10000)]);
		expect(perDayByPhase(e)[0].perDay).toBeCloseTo(20 / 7, 5);
	});
});
