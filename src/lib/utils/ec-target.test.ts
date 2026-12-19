import { describe, it, expect } from 'vitest';
import { ecTargetFromNotes, migrateCalcEc } from './ec-target';

const note = (v: string, u: string) => `🧪 Greenhouse Veg W3T2 · EC-Soll: ${v} ${u}, pH: 5.8`;

describe('ec-target', () => {
	it('liest den Rechner-Sollwert aus der Notiz (mS/cm)', () => {
		expect(ecTargetFromNotes(note('1.40', 'mS/cm'))).toBeCloseTo(1.4, 3);
		expect(ecTargetFromNotes(note('700', 'ppm500'))).toBeCloseTo(1.4, 3);
		expect(ecTargetFromNotes('nur Notiz')).toBeNull();
	});

	it('verschiebt ec_measured nach ec_target, wenn es der Sollwert ist', () => {
		const c = migrateCalcEc({ notes: note('700', 'ppm500'), ec_measured: 1.4, ec_target: null });
		expect(c.ec_measured).toBeNull();
		expect(c.ec_target).toBeCloseTo(1.4, 3);
	});

	it('lässt echte Messungen in Rechner-Check-ins stehen', () => {
		const c = { notes: note('700', 'ppm500'), ec_measured: 1.62, ec_target: null };
		expect(migrateCalcEc(c)).toBe(c);
	});

	it('lässt normale Check-ins in Ruhe', () => {
		const c = { notes: 'gegossen', ec_measured: 1.4 };
		expect(migrateCalcEc(c)).toBe(c);
	});
});
