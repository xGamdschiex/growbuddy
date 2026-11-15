import { describe, it, expect } from 'vitest';
import { lightPlanHint } from './light-plan';

describe('lightPlanHint', () => {
	it('Photo in der Blüte braucht 12/12', () => {
		expect(lightPlanHint('photo', 'Bloom', 1200)).toMatchObject({ level: 'warn', minutes: 720 });
		expect(lightPlanHint('photo', 'Bloom', 720)).toBeNull();
		expect(lightPlanHint('photo', 'Flush', 840)).toMatchObject({ minutes: 720 });
	});

	it('Photo im Wachstum mit zu wenig Licht → 18/6 vorschlagen', () => {
		expect(lightPlanHint('photo', 'Veg', 720)).toMatchObject({ level: 'warn', minutes: 1080 });
		expect(lightPlanHint('photo', 'Veg', 1080)).toBeNull();
	});

	it('Autos: kein 12/12, nur Hinweis bei wenig Licht', () => {
		expect(lightPlanHint('auto', 'Bloom', 1200)).toBeNull();
		expect(lightPlanHint('auto', 'Bloom', 720)).toMatchObject({ level: 'info', minutes: 1080 });
	});

	it('ohne Daten kein Hinweis', () => {
		expect(lightPlanHint(undefined, 'Bloom', 720)).toBeNull();
		expect(lightPlanHint('photo', null, 720)).toBeNull();
		expect(lightPlanHint('photo', 'Bloom', null)).toBeNull();
	});
});
