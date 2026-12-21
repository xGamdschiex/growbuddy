import { describe, it, expect } from 'vitest';
import { buildGrowCard, EC_POINTS } from './grow-card';
import type { CheckIn, Grow } from '$lib/stores/grow';

const grow = { id: 'g1', status: 'active', started_at: '2026-10-01T10:00:00Z', feedline_id: 'athena_pro' } as unknown as Grow;

function ci(day: number, extra: Partial<CheckIn>): CheckIn {
	return {
		id: `c${day}`, grow_id: 'g1', phase: 'Veg', week: 1, day, photo_data: null, photos_data: [], temp: null, rh: null, vpd: null,
		ec_measured: null, ph_measured: null, watered: false, nutrients_given: false, water_ml: null, nutrient_ml: null,
		training: null, notes: 'privat', created_at: `2026-10-${String(day).padStart(2, '0')}T12:00:00Z`, ...extra,
	} as CheckIn;
}

describe('buildGrowCard', () => {
	it('nimmt das letzte Gießen und EC nur vom Gießen (gemessen, sonst Soll), in der gewählten Einheit', () => {
		const card = buildGrowCard(grow, [
			ci(2, { watered: true, water_ml: 1500, nutrients_given: true, ec_measured: 1.6, ph_measured: 5.9 }),
			ci(3, { watered: true, nutrients_given: true, ec_target: 1.8 }),
			ci(4, { ec_measured: 1.82 }),
			ci(5, { watered: true, water_ml: 1000 }),
			ci(6, {}),
			{ ...ci(7, { watered: true, ec_measured: 9 }), grow_id: 'anderer' },
		], 'ppm500');
		expect(card.water).toEqual({ t: Date.parse('2026-10-05T12:00:00Z') / 1000, ml: 1000, mode: 'hand', nutrients: false, ec: null, ph: null });
		expect(card.ec).toEqual([[Date.parse('2026-10-02T12:00:00Z') / 1000, 800, 0], [Date.parse('2026-10-03T12:00:00Z') / 1000, 900, 1]]);
		expect(card.unit).toBe('ppm500');
		expect(JSON.stringify(card)).not.toContain('privat'); // keine Notizen
	});
	it('ohne Gießen → water null, kein EC', () => {
		const card = buildGrowCard(grow, [ci(3, { ec_measured: 1.5 })], 'mS/cm');
		expect(card.water).toBeNull();
		expect(card.ec).toEqual([]);
	});
	it('EC auf die letzten Punkte begrenzt', () => {
		const many = Array.from({ length: 60 }, (_, i) => ci(1, { id: `x${i}`, watered: true, ec_measured: 1 + i / 100, created_at: new Date(Date.UTC(2026, 9, 1, 0, i)).toISOString() }));
		const card = buildGrowCard(grow, many, 'mS/cm');
		expect(card.ec.length).toBe(EC_POINTS);
		expect(card.ec[card.ec.length - 1][1]).toBe(1.59);
	});
});
