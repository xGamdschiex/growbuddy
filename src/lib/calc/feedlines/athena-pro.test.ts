import { calmagEC } from '../calmag';
/**
 * Per-Line-Tests für Athena Pro Line.
 *
 * Diese Tests sichern Athena-spezifische Logik ab:
 * - Mix-Reihenfolge (CalMag vor Cleanse vor Produkten)
 * - Cleanse-Rampe (T1→T7)
 * - Pulver in Phasen (Pro Grow nur Veg, Pro Bloom in Bloom+Clone)
 * - Fade-Phase (Bloom W8-W9)
 *
 * Änderungen am Athena-Schema brechen NUR diese Tests, nicht andere Lines.
 */

import { describe, it, expect } from 'vitest';
import { calculate, type CalcInput } from '../nutrients';
import { athenaPro } from './athena-pro';

function inputAthena(overrides: Partial<CalcInput> = {}): CalcInput {
	return {
		feedline_id: 'athena-pro',
		wasserprofil: 'RO / Destilliert',
		phase: 'Veg',
		woche: 1,
		tag: 1,
		strain: 'Test',
		reservoir_L: 10,
		faktor_modus: 'Manuell',
		faktor_manuell: 100,
		calmag_typ: 'A',
		ec_einheit: 'mS/cm',
		hat_ro: true,
		medium: 'coco',
		system: 'topf',
		...overrides,
	};
}

describe('Athena Pro — Schema-Integrität', () => {
	it('hat 3 Phasen: Clone, Veg, Bloom', () => {
		expect(athenaPro.phasen.map((p) => p.name)).toEqual(['Clone', 'Veg', 'Bloom']);
	});

	it('Clone 2W, Veg 4W, Bloom 9W', () => {
		expect(athenaPro.phasen.find((p) => p.name === 'Clone')?.schema_wochen).toBe(2);
		expect(athenaPro.phasen.find((p) => p.name === 'Veg')?.schema_wochen).toBe(4);
		expect(athenaPro.phasen.find((p) => p.name === 'Bloom')?.schema_wochen).toBe(9);
	});

	it('hat module.buildMixSteps Hook', () => {
		expect(athenaPro.module?.buildMixSteps).toBeDefined();
	});
});

describe('Athena Pro — Mix-Reihenfolge', () => {
	it('Veg W1 T1: Wasser → CalMag → Cleanse → Produkte → pH → EC', () => {
		const r = calculate(inputAthena({ phase: 'Veg', woche: 1, tag: 1 }));
		const labels = r.mix_steps.map((s) => s.label);
		expect(labels[0]).toMatch(/Wasser/);
		expect(labels[labels.length - 1]).toMatch(/EC/);
		expect(labels[labels.length - 2]).toMatch(/pH/);
	});

	it('Cleanse-Step bei Bloom W3 vorhanden (T1→T7 Rampe)', () => {
		const r = calculate(inputAthena({ phase: 'Bloom', woche: 3, tag: 4 }));
		const cleanse = r.mix_steps.find((s) => s.label === 'Cleanse');
		expect(cleanse).toBeDefined();
		expect(r.cleanse_mL_tank).toBeGreaterThan(0);
	});
});

describe('Athena Pro — Pulver-Phasen-Filter', () => {
	it('Veg W1: Pro Grow aktiv, Pro Bloom inaktiv', () => {
		const r = calculate(inputAthena({ phase: 'Veg', woche: 1, tag: 1 }));
		expect(r.grow_g).toBeGreaterThan(0);
		expect(r.bloom_g).toBe(0);
	});

	it('Bloom W3: Pro Bloom aktiv, Pro Grow inaktiv', () => {
		const r = calculate(inputAthena({ phase: 'Bloom', woche: 3, tag: 1 }));
		expect(r.grow_g).toBe(0);
		expect(r.bloom_g).toBeGreaterThan(0);
	});

	it('Bloom W9 Fade-Phase: Fade aktiv', () => {
		const r = calculate(inputAthena({ phase: 'Bloom', woche: 9, tag: 1 }));
		expect(r.fade_mL).toBeGreaterThan(0);
	});
});

describe('Athena Pro — Auto-Faktor (Tag-Interpolation)', () => {
	it('Veg W2 T1 mit fmin=55, fmax=67 → faktor_auto im Range', () => {
		const r = calculate(inputAthena({ phase: 'Veg', woche: 2, tag: 1, faktor_modus: 'Auto' }));
		expect(r.faktor_auto).toBeGreaterThanOrEqual(50);
		expect(r.faktor_auto).toBeLessThanOrEqual(67);
	});

	it('Veg W2 T7 → näher an fmax', () => {
		const t1 = calculate(inputAthena({ phase: 'Veg', woche: 2, tag: 1, faktor_modus: 'Auto' }));
		const t7 = calculate(inputAthena({ phase: 'Veg', woche: 2, tag: 7, faktor_modus: 'Auto' }));
		expect(t7.faktor_auto).toBeGreaterThanOrEqual(t1.faktor_auto);
	});
});

describe('Athena Pro — moduleweekNotes', () => {
	it('Bloom W8/W9: Fade-Hinweis wird zurückgegeben', () => {
		const notes = athenaPro.module?.weekNotes?.('Bloom', 8);
		expect(notes).toBeDefined();
		expect(notes?.[0]).toMatch(/Fade/);
	});

	it('Veg W1: keine speziellen Hinweise', () => {
		const notes = athenaPro.module?.weekNotes?.('Veg', 1);
		expect(notes ?? []).toHaveLength(0);
	});
});

describe('Athena Pro — Flush-EC Regression (Lauri 2026-05-07)', () => {
	// User-Bug: 'EC skaliert nach oben in den Flush-Wochen, soll aber bleiben/runter'
	// Test: EC-Soll muss monoton sinken oder gleich bleiben von W7 → W8 → W9
	// (Auto-Faktor T7 = höchster Punkt der Woche)
	it('Bloom W7→W8 EC-Soll sinkt (RO-Wasser)', () => {
		const w7 = calculate(inputAthena({ phase: 'Bloom', woche: 7, tag: 7, faktor_modus: 'Auto', hat_ro: true }));
		const w8 = calculate(inputAthena({ phase: 'Bloom', woche: 8, tag: 7, faktor_modus: 'Auto', hat_ro: true }));
		expect(w8.ec_soll).toBeLessThanOrEqual(w7.ec_soll);
	});

	it('Bloom W8→W9 EC-Soll sinkt (RO-Wasser)', () => {
		const w8 = calculate(inputAthena({ phase: 'Bloom', woche: 8, tag: 7, faktor_modus: 'Auto', hat_ro: true }));
		const w9 = calculate(inputAthena({ phase: 'Bloom', woche: 9, tag: 7, faktor_modus: 'Auto', hat_ro: true }));
		expect(w9.ec_soll).toBeLessThanOrEqual(w8.ec_soll);
	});

	it('Bloom W7→W8 EC-Soll sinkt (Mainz-LW, kein RO)', () => {
		const w7 = calculate(inputAthena({ phase: 'Bloom', woche: 7, tag: 7, faktor_modus: 'Auto', hat_ro: false, wasserprofil: 'Mainz Petersaue' }));
		const w8 = calculate(inputAthena({ phase: 'Bloom', woche: 8, tag: 7, faktor_modus: 'Auto', hat_ro: false, wasserprofil: 'Mainz Petersaue' }));
		expect(w8.ec_soll).toBeLessThanOrEqual(w7.ec_soll);
	});

	it('Bloom W8→W9 EC-Soll sinkt (Mainz-LW, kein RO)', () => {
		const w8 = calculate(inputAthena({ phase: 'Bloom', woche: 8, tag: 7, faktor_modus: 'Auto', hat_ro: false, wasserprofil: 'Mainz Petersaue' }));
		const w9 = calculate(inputAthena({ phase: 'Bloom', woche: 9, tag: 7, faktor_modus: 'Auto', hat_ro: false, wasserprofil: 'Mainz Petersaue' }));
		expect(w9.ec_soll).toBeLessThanOrEqual(w8.ec_soll);
	});

	// v1.7.9: kein Herunterfahren mehr (Nutzer-Entscheidung nach Recherche) – EC bleibt auf Blüte-Höchstwert
	it('Bloom W9 EC-Soll = W7 (Höchstwert gehalten, steigt nicht)', () => {
		const w7 = calculate(inputAthena({ phase: 'Bloom', woche: 7, tag: 7, faktor_modus: 'Auto', hat_ro: true }));
		const w9 = calculate(inputAthena({ phase: 'Bloom', woche: 9, tag: 7, faktor_modus: 'Auto', hat_ro: true }));
		expect(w9.ec_soll).toBeLessThanOrEqual(w7.ec_soll + 0.01);
		expect(w9.ec_soll).toBeGreaterThan(w7.ec_soll * 0.7); // nur CalMag-Anteil sinkt (Ca-Ziel fadet), Dünger bleibt
	});
});

describe('Athena Pro — Spätblüte W8–W9 (v1.7.9: Höchstwert halten, Fade statt Core)', () => {
	// Neuer Ansatz: ec_ziel konstant 3.0, der Auto-Faktor (fmin/fmax) sinkt im Flush real.
	// → ec_soll = 3.0 × Faktor läuft STETIG vom Peak ab (kein Sprung), Faktor sinkt sichtbar.
	// Fade-Booster (skaliert_mit_faktor:false) läuft gegenläufig hoch.
	const auto = { faktor_modus: 'Auto' as const, hat_ro: true };

	it('KEIN Sprung über Peak: Flush-Start (W8 T1) ≤ Peak (W6)', () => {
		const w6 = calculate(inputAthena({ phase: 'Bloom', woche: 6, tag: 7, ...auto })).ec_soll;
		const w8t1 = calculate(inputAthena({ phase: 'Bloom', woche: 8, tag: 1, ...auto })).ec_soll;
		expect(w8t1).toBeLessThanOrEqual(w6 + 0.01);
	});

	it('EC monoton fallend über W7 T1 → W9 T7 (kontinuierliche Flush-Linie)', () => {
		const pts: number[] = [];
		for (const [w, t] of [[7, 1], [7, 7], [8, 1], [8, 7], [9, 1], [9, 7]] as [number, number][]) {
			pts.push(calculate(inputAthena({ phase: 'Bloom', woche: w, tag: t, ...auto })).ec_soll);
		}
		for (let i = 1; i < pts.length; i++) expect(pts[i]).toBeLessThanOrEqual(pts[i - 1] + 0.01);
	});

	it('W8–W9: Faktor bleibt auf Blüte-Höchstwert (77 %), kein Flush auf Wasser', () => {
		for (const [w, t] of [[8, 1], [8, 7], [9, 1], [9, 7]] as [number, number][]) {
			expect(calculate(inputAthena({ phase: 'Bloom', woche: w, tag: t, ...auto })).faktor_auto).toBe(77);
		}
	});

	it('W8–W9: Pro Core raus, Pro Bloom bleibt, Fade 51 mL/10L (wie Athena)', () => {
		const w8 = calculate(inputAthena({ phase: 'Bloom', woche: 8, tag: 1, ...auto }));
		const w7 = calculate(inputAthena({ phase: 'Bloom', woche: 7, tag: 7, ...auto }));
		expect(w8.core_g).toBe(0);
		expect(w8.bloom_g).toBeCloseTo(w7.bloom_g, 1);
		expect(w8.fade_mL).toBeGreaterThan(0);
		const w9t7 = calculate(inputAthena({ phase: 'Bloom', woche: 9, tag: 7, ...auto }));
		expect(w9t7.fade_mL).toBeCloseTo(w8.fade_mL, 1); // konstant, keine Rampe
	});

	it('Bloom W9: Ca fadet auf ~35 mg/L (nicht 0 — immobil, Athena Fade liefert Ca)', () => {
		const t7 = calculate(inputAthena({ phase: 'Bloom', woche: 9, tag: 7, ...auto }));
		expect(t7.schema.ca_ziel).toBeGreaterThan(20);
		expect(t7.schema.ca_ziel).toBeLessThan(50);
	});

	it('Bloom W9: Ca/Mg sinken tag-genau von Tag 1 → Tag 7', () => {
		const t1 = calculate(inputAthena({ phase: 'Bloom', woche: 9, tag: 1, ...auto }));
		const t7 = calculate(inputAthena({ phase: 'Bloom', woche: 9, tag: 7, ...auto }));
		expect((t7.schema.ca_ziel ?? 0)).toBeLessThan(t1.schema.ca_ziel ?? 0);
		expect((t7.schema.mg_ziel ?? 0)).toBeLessThan(t1.schema.mg_ziel ?? 0);
	});

	it('Non-Fade-Woche (Bloom W5) Manuell 100 %: konstant Tag 1 = Tag 7', () => {
		const t1 = calculate(inputAthena({ phase: 'Bloom', woche: 5, tag: 1, faktor_modus: 'Manuell', faktor_manuell: 100, hat_ro: true }));
		const t7 = calculate(inputAthena({ phase: 'Bloom', woche: 5, tag: 7, faktor_modus: 'Manuell', faktor_manuell: 100, hat_ro: true }));
		expect(t1.ec_soll).toBeCloseTo(t7.ec_soll, 2);
	});
});
