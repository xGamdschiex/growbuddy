import { describe, it, expect } from 'vitest';
import { bandAt, phaseAt, vpdCurve } from './climate-targets';

const DAY = 86_400_000;
const bounds = [
	{ phase: 'Veg', start_ms: 0 },
	{ phase: 'Bloom', start_ms: 30 * DAY },
];

describe('climate-targets (gleich wie bridge/targets.py)', () => {
	it('VPD-Kurve wie am Pi', () => {
		expect(vpdCurve('veg', 7)).toBeCloseTo(0.9);
		expect(vpdCurve('veg', 14)).toBeCloseTo(1.0);
		expect(vpdCurve('veg', 60)).toBeCloseTo(1.2);
		expect(vpdCurve('veg', 7, { veg: 21 })).toBeCloseTo(0.9333, 3);
		expect(vpdCurve('bloom', 21)).toBeCloseTo(1.35);
		expect(vpdCurve('flush', 3)).toBeCloseTo(1.4);
		expect(vpdCurve(null, 3)).toBeNull();
	});
	it('Phase und Band zu einem Zeitpunkt', () => {
		expect(phaseAt(bounds, 35 * DAY)).toEqual({ kind: 'bloom', days: 5 });
		expect(phaseAt(bounds, -1)).toBeNull();
		expect(bandAt('rh', bounds, 10 * DAY)).toEqual([55, 70]);
		expect(bandAt('temp', bounds, 31 * DAY)).toEqual([20, 26]);
		const v = bandAt('vpd', bounds, 14 * DAY)!;
		expect(v[0]).toBeCloseTo(0.85);
		expect(v[1]).toBeCloseTo(1.15);
		expect(bandAt('vpd', [{ phase: 'Dry', start_ms: 0 }], DAY)).toBeNull();
		const f = bandAt('vpd', bounds, 7 * DAY, null, 1.0)!; // Kurve 0,9 < Untergrenze 1,0
		expect(f[0]).toBeCloseTo(0.85);
		expect(f[1]).toBeCloseTo(1.15);
	});
});
