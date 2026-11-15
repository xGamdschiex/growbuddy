import { describe, it, expect } from 'vitest';
import { areaFromSpace, estimateDLI, estimatePPFD } from './lamp-dli';

describe('lamp-dli', () => {
	it('Fläche aus Zeltgröße', () => {
		expect(areaFromSpace('120x120')).toBeCloseTo(1.44, 5);
		expect(areaFromSpace('130x80')).toBeCloseTo(1.04, 5);
		expect(areaFromSpace('outdoor')).toBeNull();
		expect(areaFromSpace(undefined)).toBeNull();
	});

	it('PPFD linear mit der Helligkeit', () => {
		expect(estimatePPFD(1000, 100, 1)).toBeCloseTo(850, 5);
		expect(estimatePPFD(1000, 50, 1)).toBeCloseTo(425, 5);
		expect(estimatePPFD(1000, 50, 0)).toBe(0);
	});

	it('DLI aus Lichtdauer, Rampen zählen mit halber Helligkeit', () => {
		// 850 µmol/m²/s × 12 h = 36,72 mol
		expect(estimateDLI(1000, 1, 720, 100)).toBeCloseTo(36.72, 2);
		// 60 min Rampe bei Ø 55 % statt 100 %
		const withRamp = estimateDLI(1000, 1, 720, 100, 30, 30);
		expect(withRamp).toBeLessThan(36.72);
		expect(withRamp).toBeCloseTo((850 * 660 * 60 + 467.5 * 60 * 60) / 1e6, 2);
	});
});
