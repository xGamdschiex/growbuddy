import { describe, it, expect } from 'vitest';
import { growClimateStats, phaseAt } from './grow-climate';
import type { HistoryPoint } from './devices';

const DAY = 86_400_000;
const T0 = Date.UTC(2026, 9, 1);
const bounds = [
	{ phase: 'Veg', start_ms: T0 },
	{ phase: 'Bloom', start_ms: T0 + 28 * DAY },
];
const pt = (dayOffset: number, temp: number, rh: number, lamp: boolean | null = true): HistoryPoint => ({
	t: (T0 + dayOffset * DAY) / 1000,
	temp_c: temp,
	rh,
	fan_pct: 40,
	fan_rpm: 1900,
	lamp_pct: 36,
	lamp_on: lamp,
});

describe('grow-climate', () => {
	it('Phase und Woche zu einem Zeitpunkt', () => {
		expect(phaseAt(T0 - 1, bounds)).toBeNull();
		expect(phaseAt(T0 + 2 * DAY, bounds)).toEqual({ phase: 'Veg', week: 1 });
		expect(phaseAt(T0 + 35 * DAY, bounds)).toEqual({ phase: 'Bloom', week: 2 });
	});

	it('Auswertung je Phase: Mittel, VPD im Wochenband (nur Licht an), Lichtstunden', () => {
		// Veg W4: Optimalband 1,0–1,2 kPa. 25 °C/55 % → ~1,17 kPa (im Band), 22 °C/75 % → ~0,57 (darunter)
		const s = growClimateStats([pt(21, 25, 55), pt(22, 22, 75), pt(23, 22, 75, false)], bounds);
		expect(s).toHaveLength(1);
		expect(s[0].phase).toBe('Veg');
		expect(s[0].points).toBe(3);
		expect(s[0].temp).toBeCloseTo(23, 5);
		expect(s[0].vpdInRange).toBeCloseTo(0.5, 5); // Nacht-Punkt zählt nicht
		expect(s[0].lightHours).toBeCloseTo(16, 5);
	});

	it('Phasen in Reihenfolge der Grenzen', () => {
		const s = growClimateStats([pt(30, 24, 50), pt(1, 24, 65)], bounds);
		expect(s.map((x) => x.phase)).toEqual(['Veg', 'Bloom']);
	});
});
