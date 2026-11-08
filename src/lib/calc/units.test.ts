import { describe, it, expect } from 'vitest';
import { fromMsPerCm, toMsPerCm, convertEC, unitFactor, formatEC, ecStep, ecPlaceholder, EC_EINHEITEN } from './units';

describe('EC unit conversion', () => {
	it('mS/cm → ppm500', () => {
		expect(fromMsPerCm(1.5, 'ppm500')).toBe(750);
	});
	it('mS/cm → ppm700', () => {
		expect(fromMsPerCm(1.5, 'ppm700')).toBe(1050);
	});
	it('ppm500 → mS/cm', () => {
		expect(toMsPerCm(750, 'ppm500')).toBeCloseTo(1.5, 5);
	});
	it('ppm700 → ppm500 round-trip', () => {
		const v = convertEC(1400, 'ppm700', 'ppm500');
		expect(v).toBeCloseTo(1000, 5);
	});
	it('mS/cm identity', () => {
		expect(convertEC(2.0, 'mS/cm', 'mS/cm')).toBe(2.0);
	});
	it('unitFactor returns multiplier', () => {
		expect(unitFactor('mS/cm')).toBe(1);
		expect(unitFactor('ppm500')).toBe(500);
		expect(unitFactor('ppm700')).toBe(700);
	});
	it('formatEC rounds mS/cm to 2 decimals', () => {
		expect(formatEC(1.234, 'mS/cm')).toBe('1.23 mS/cm');
	});
	it('formatEC rounds ppm to integer', () => {
		expect(formatEC(749.6, 'ppm500')).toBe('750 ppm500');
	});
	it('edge-case: 0 value', () => {
		expect(fromMsPerCm(0, 'ppm500')).toBe(0);
		expect(toMsPerCm(0, 'ppm700')).toBe(0);
	});
});

describe('EC units — µS/cm support (v1.4.23)', () => {
	it('mS/cm → µS/cm: 1.5 → 1500', () => {
		expect(fromMsPerCm(1.5, 'µS/cm')).toBe(1500);
	});
	it('µS/cm → mS/cm: 1500 → 1.5', () => {
		expect(toMsPerCm(1500, 'µS/cm')).toBeCloseTo(1.5, 4);
	});
	it('µS/cm → ppm500 via mS/cm', () => {
		expect(convertEC(1500, 'µS/cm', 'ppm500')).toBeCloseTo(750, 1);
	});
	it('formatEC: µS/cm Integer', () => {
		expect(formatEC(1500, 'µS/cm')).toBe('1500 µS/cm');
	});
	it('ecStep liefert sinnvolle Steps', () => {
		expect(ecStep('mS/cm')).toBe(0.1);
		expect(ecStep('µS/cm')).toBe(50);
	});
	it('ecPlaceholder liefert sinnvolle Defaults', () => {
		expect(ecPlaceholder('mS/cm')).toBe('1.5');
		expect(ecPlaceholder('µS/cm')).toBe('1500');
	});
	it('EC_EINHEITEN listet alle 4 in fester Reihenfolge', () => {
		expect(EC_EINHEITEN).toEqual(['mS/cm', 'µS/cm', 'ppm500', 'ppm700']);
	});
});
