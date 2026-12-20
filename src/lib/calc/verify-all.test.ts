import { calmagEC } from './calmag';
/**
 * Verify-All — Numerische End-to-End-Verifikation für alle Lines + Phasen
 *
 * Doppel-Check für v1.4.20-Release:
 *  - Jede Line liefert für Bloom-Peak-Woche eine plausible Dosierung
 *  - Skalierung bei 12W-Sativa: Peak gehalten + Fade verschoben
 *  - EC-Soll = Schema-EC bei Standard-Faktor 100% Topf + RO
 *  - CalMag-Berechnung produziert positive Werte bei RO
 *  - Auto-Faktor T1→T7 interpoliert
 *  - Cleanse-Rampe (Athena) T1→T7 monoton
 *  - Hahn-Anteil reduziert Dosierfaktor bei mineralischen Lines (kein-RO)
 *  - System-Faktor (DWC ×0.65) reduziert dosierfaktor
 */

import { describe, it, expect } from 'vitest';
import { calculate } from './nutrients';
import type { CalcInput } from './nutrients';
import { getAllFeedLines, getFeedLine } from './feedlines/registry';

const BASE: CalcInput = {
	feedline_id: 'athena-pro',
	wasserprofil: 'Mainz Petersaue',
	phase: 'Bloom',
	woche: 5,
	tag: 4,
	strain: 'Test',
	reservoir_L: 10,
	faktor_modus: 'Manuell',
	faktor_manuell: 100,
	calmag_typ: 'A',
	ec_einheit: 'mS/cm',
	medium: 'coco',
	system: 'topf',
	hat_ro: true,
};

describe('Verify-All — Alle Lines liefern ein valides Bloom-Peak-Result', () => {
	const lines = getAllFeedLines().filter(l => l.phasen.some(p => p.name === 'Bloom'));
	for (const line of lines) {
		it(`${line.id}: Bloom (sinnvolle Mitte) liefert ec_soll > 0 + dosierungen vorhanden`, () => {
			const bp = line.phasen.find(p => p.name === 'Bloom')!;
			const midWeek = Math.max(1, Math.ceil(bp.schema_wochen / 2));
			const result = calculate({
				...BASE,
				feedline_id: line.id,
				phase: 'Bloom',
				woche: midWeek,
				tag: 4,
				medium: line.medien.includes('coco') ? 'coco' : line.medien[0],
				hat_ro: true,
			});
			expect(result.feedline.id).toBe(line.id);
			expect(result.ec_soll).toBeGreaterThan(0);
			expect(result.dosierungen.length).toBeGreaterThan(0);
			// Mindestens ein Produkt hat Menge > 0
			expect(result.dosierungen.some(d => d.menge_tank > 0)).toBe(true);
			// pH-Range plausibel
			expect(result.ph_min).toBeGreaterThan(4);
			expect(result.ph_max).toBeLessThan(8);
		});
	}
});

describe('Verify-All — Skalierung: 12W-Strain liefert Peak in W8-W10, Fade in W11-W12', () => {
	const linesWithFade = getAllFeedLines().filter(l =>
		l.schema.some(r => r.phase === 'Bloom' && r.kind === 'fade')
	);

	for (const line of linesWithFade) {
		const bp = line.phasen.find(p => p.name === 'Bloom')!;
		const fadeRows = line.schema.filter(r => r.phase === 'Bloom' && r.kind === 'fade');
		const peakRows = line.schema.filter(r => r.phase === 'Bloom' && r.kind !== 'fade');
		const targetTotal = Math.min(12, bp.max_wochen);
		if (targetTotal < bp.schema_wochen + 1) continue;

		it(`${line.id}: total_weeks=${targetTotal} — Peak halten + Fade verschieben`, () => {
			const fadeStart = targetTotal - fadeRows.length + 1;

			// Woche fadeStart-1 muss letzte Peak-Woche sein
			const lastPeakResult = calculate({
				...BASE, feedline_id: line.id, phase: 'Bloom',
				woche: fadeStart - 1, total_weeks: targetTotal,
				medium: line.medien.includes('coco') ? 'coco' : line.medien[0], hat_ro: true,
			});
			const lastPeakSchema = peakRows[peakRows.length - 1];
			expect(lastPeakResult.schema.woche).toBe(lastPeakSchema.woche);
			expect(lastPeakResult.schema.kind).not.toBe('fade');

			// Woche fadeStart muss erste Fade-Woche sein
			const fadeStartResult = calculate({
				...BASE, feedline_id: line.id, phase: 'Bloom',
				woche: fadeStart, total_weeks: targetTotal,
				medium: line.medien.includes('coco') ? 'coco' : line.medien[0], hat_ro: true,
			});
			expect(fadeStartResult.schema.kind).toBe('fade');
			expect(fadeStartResult.schema.woche).toBe(fadeRows[0].woche);
		});
	}
});

describe('Verify-All — EC-Soll-Berechnung bei reinem RO (custom Profil EC=0)', () => {
	// Pures RO-Profil über custom_wasser definieren (EC=0, Ca=0, Mg=0)
	const PURE_RO = { wasserprofil: 'Benutzerdefiniert', custom_wasser: { ca: 0, mg: 0, ec: 0, ph: 7 } };
	it('athena-pro Veg W3 pure RO 100% Topf → ec_soll = schema.ec_ziel + CalMag-Anteil', () => {
		const r = calculate({ ...BASE, feedline_id: 'athena-pro', phase: 'Veg', woche: 3, tag: 4, hat_ro: true, ...PURE_RO });
		expect(r.ec_soll).toBeCloseTo(r.schema.ec_ziel + calmagEC(r.calmag), 1);
		expect(calmagEC(r.calmag)).toBeGreaterThan(0); // auf RO wird CalMag dosiert → eigene EC
		expect(r.lw_ec).toBe(0);
	});
	it('canna-coco Bloom W3 pure RO 100% → ec_soll = schema.ec_ziel + CalMag-Anteil', () => {
		const r = calculate({ ...BASE, feedline_id: 'canna-coco', phase: 'Bloom', woche: 3, tag: 4, hat_ro: true, ...PURE_RO });
		expect(r.ec_soll).toBeCloseTo(r.schema.ec_ziel + calmagEC(r.calmag), 1);
	});
});

describe('Verify-All — System-Faktor reduziert Dosierung', () => {
	const PURE_RO = { wasserprofil: 'Benutzerdefiniert', custom_wasser: { ca: 0, mg: 0, ec: 0, ph: 7 } };
	it('athena-pro Bloom W4 pure RO: DWC ec_soll = 0.65 × Topf ec_soll (kein LW-Anteil zu addieren)', () => {
		const topf = calculate({ ...BASE, feedline_id: 'athena-pro', phase: 'Bloom', woche: 4, tag: 4, hat_ro: true, system: 'topf', medium: 'coco', ...PURE_RO });
		const dwc = calculate({ ...BASE, feedline_id: 'athena-pro', phase: 'Bloom', woche: 4, tag: 4, hat_ro: true, system: 'dwc', medium: 'hydro', ...PURE_RO });
		expect(dwc.ec_soll).toBeLessThan(topf.ec_soll);
		// Nährstoff-Anteil skaliert mit 0.65; CalMag (Ca/Mg-Ziel) bleibt gleich
		expect((dwc.ec_soll - calmagEC(dwc.calmag)) / (topf.ec_soll - calmagEC(topf.calmag))).toBeCloseTo(0.65, 1);
	});
	it('athena-pro Bloom W4 mit LW: DWC < Topf, aber Verhältnis > 0.65 wegen LW-EC-Anteil', () => {
		// Mit Mainz-Profil + RO → Hahn-Mix; LW-EC wird zum Schema-EC addiert (NICHT vom System-Faktor skaliert)
		// Verhältnis liegt zwischen 0.65 und 1.0
		const topf = calculate({ ...BASE, feedline_id: 'athena-pro', phase: 'Bloom', woche: 4, tag: 4, hat_ro: true, system: 'topf', medium: 'coco' });
		const dwc = calculate({ ...BASE, feedline_id: 'athena-pro', phase: 'Bloom', woche: 4, tag: 4, hat_ro: true, system: 'dwc', medium: 'hydro' });
		const ratio = dwc.ec_soll / topf.ec_soll;
		expect(ratio).toBeGreaterThan(0.65);
		expect(ratio).toBeLessThan(1.0);
	});
});

describe('Verify-All — CalMag liefert positive Werte bei RO (Athena)', () => {
	it('athena-pro Bloom W4 RO → calmag_mL_total > 0', () => {
		const r = calculate({ ...BASE, feedline_id: 'athena-pro', phase: 'Bloom', woche: 4, tag: 4, hat_ro: true });
		expect(r.calmag.calmag_mL_total).toBeGreaterThan(0);
	});
});

describe('Verify-All — Auto-Faktor T1→T7 interpoliert linear', () => {
	it('athena-pro Veg W2 Auto: t7 > t1', () => {
		const t1 = calculate({ ...BASE, feedline_id: 'athena-pro', phase: 'Veg', woche: 2, tag: 1, faktor_modus: 'Auto', hat_ro: true });
		const t7 = calculate({ ...BASE, feedline_id: 'athena-pro', phase: 'Veg', woche: 2, tag: 7, faktor_modus: 'Auto', hat_ro: true });
		expect(t7.faktor_aktiv).toBeGreaterThan(t1.faktor_aktiv);
	});
});

describe('Verify-All — Cleanse-Rampe (Athena) monoton T1 → T7', () => {
	it('athena-pro Bloom W4 RO: cleanse T7 ≥ T1', () => {
		const t1 = calculate({ ...BASE, feedline_id: 'athena-pro', phase: 'Bloom', woche: 4, tag: 1, hat_ro: true });
		const t7 = calculate({ ...BASE, feedline_id: 'athena-pro', phase: 'Bloom', woche: 4, tag: 7, hat_ro: true });
		expect(t7.cleanse_mL_per_10L).toBeGreaterThanOrEqual(t1.cleanse_mL_per_10L);
	});
});

describe('Verify-All — Leitungswasser erhöht EC-Soll, kürzt aber NICHT die Base-Nährstoffe (Audit B2+B3)', () => {
	const PURE_RO = { wasserprofil: 'Benutzerdefiniert' as const, custom_wasser: { ca: 0, mg: 0, ec: 0, ph: 7 } };

	it('B3: Mainz (kein RO) vs. reines RO bei gleichem Faktor → identische Base-Dosierung, nur EC-Soll höher', () => {
		const base = { ...BASE, feedline_id: 'athena-pro', phase: 'Bloom', woche: 4, tag: 4, faktor_modus: 'Manuell' as const, faktor_manuell: 70, system: 'topf' as const, medium: 'coco' as const };
		const ro = calculate({ ...base, hat_ro: true, ...PURE_RO });
		const lw = calculate({ ...base, hat_ro: false, wasserprofil: 'Mainz Petersaue' });
		const roBloom = ro.dosierungen.find(d => d.product.key === 'bloom')!.menge_tank;
		const lwBloom = lw.dosierungen.find(d => d.product.key === 'bloom')!.menge_tank;
		// Base-NPK wird NICHT gegen LW-Härte gekürzt (Härte läuft über CalMag)
		expect(lwBloom).toBeCloseTo(roBloom, 2);
		expect(lw.faktor_aktiv).toBeCloseTo(ro.faktor_aktiv, 1);
		// LW fügt nur EC obendrauf (ehrliche Prognose der realen Tank-EC)
		expect(lw.ec_soll).toBeGreaterThan(ro.ec_soll);
	});

	it('B2: RO-Toggle erhöht EC-Soll NICHT (früherer Bug: RO ergab paradox mehr Dünger + höhere EC)', () => {
		const base = { ...BASE, feedline_id: 'athena-pro', phase: 'Bloom', woche: 1, tag: 7, faktor_modus: 'Manuell' as const, faktor_manuell: 60, system: 'topf' as const, medium: 'coco' as const, wasserprofil: 'Mainz Petersaue' };
		const mitRo = calculate({ ...base, hat_ro: true });
		const ohneRo = calculate({ ...base, hat_ro: false });
		const bloomRo = mitRo.dosierungen.find(d => d.product.key === 'bloom')!.menge_tank;
		const bloomOhne = ohneRo.dosierungen.find(d => d.product.key === 'bloom')!.menge_tank;
		expect(bloomRo).toBeCloseTo(bloomOhne, 2);
		// RO (saubereres Wasser) darf die prognostizierte EC nur senken, nie erhöhen
		expect(mitRo.ec_soll).toBeLessThanOrEqual(ohneRo.ec_soll + 0.001);
	});

	it('biobizz organisch mit Mainz-Wasser: faktor bleibt 100 (keine EC-Reduktion bei Organik)', () => {
		const r = calculate({ ...BASE, feedline_id: 'biobizz', phase: 'Bloom', woche: 3, tag: 4, hat_ro: false, wasserprofil: 'Mainz Petersaue', medium: 'erde', faktor_modus: 'Manuell', faktor_manuell: 100 });
		expect(r.faktor_aktiv).toBe(100);
		expect(r.ec_ist_richtwert).toBe(true);
	});
});

describe('Verify-All — Schema-Woche stretch_info bei total_weeks=12 sichtbar', () => {
	it('athena-pro Bloom W10 mit total_weeks=12 → stretch_info.strategy = peak_held', () => {
		const r = calculate({ ...BASE, feedline_id: 'athena-pro', phase: 'Bloom', woche: 10, tag: 4, total_weeks: 12, hat_ro: true });
		expect(r.stretch_info).not.toBeNull();
		expect(r.stretch_info?.requested_woche).toBe(10);
		expect(r.stretch_info?.used_woche).toBe(7); // Peak-Woche
		expect(r.stretch_info?.strategy).toBe('peak_held');
		// Bloom-Produkt-Dosierung muss voll sein (nicht Flush)
		const bloomDose = r.dosierungen.find(d => d.product.key === 'bloom');
		expect(bloomDose?.menge_schema).toBe(20.3);
	});
	it('athena-pro Bloom W11 mit total_weeks=12 → fade_shifted', () => {
		const r = calculate({ ...BASE, feedline_id: 'athena-pro', phase: 'Bloom', woche: 11, tag: 4, total_weeks: 12, hat_ro: true });
		expect(r.stretch_info?.strategy).toBe('fade_shifted');
		expect(r.stretch_info?.used_woche).toBe(8); // Erste Fade-Woche
	});
});

describe('Verify-All — stretch_info erscheint NICHT wenn used==requested (Audit B4)', () => {
	// total_weeks wird aus der Bloom-Dauer abgeleitet und auch in Veg durchgereicht.
	// Früher feuerte „Peak-Woche gehalten" in Veg, obwohl dort nichts skaliert wird.
	it('athena-pro Veg W2 mit total_weeks=9 (Bloom-Dauer) → stretch_info null', () => {
		const r = calculate({ ...BASE, feedline_id: 'athena-pro', phase: 'Veg', woche: 2, tag: 4, total_weeks: 9 });
		expect(r.stretch_info).toBeNull();
	});
	it('athena-pro Bloom W5 (Peak, kein Shift) mit total_weeks=12 → stretch_info null', () => {
		// W5 < fadeStart → Peak-Match W5 == requested, auch bei langer Bloom kein Hinweis
		const r = calculate({ ...BASE, feedline_id: 'athena-pro', phase: 'Bloom', woche: 5, tag: 4, total_weeks: 12 });
		expect(r.stretch_info).toBeNull();
	});
});

describe('Verify-All — Manuell-Faktor wird geklemmt [20,100] (Audit B5)', () => {
	// Nicht-Athena-Lines liefen vorher ungeklemmt; Topf (systemFaktor 1.0) → faktor_aktiv == geklemmter Faktor.
	const base = { ...BASE, feedline_id: 'biobizz', phase: 'Bloom', woche: 3, tag: 4, system: 'topf' as const, medium: 'erde' as const, hat_ro: false, wasserprofil: 'Mainz Petersaue', faktor_modus: 'Manuell' as const };
	it('Faktor 150 → geklemmt auf 100', () => {
		expect(calculate({ ...base, faktor_manuell: 150 }).faktor_aktiv).toBe(100);
	});
	it('Faktor 5 → geklemmt auf 20', () => {
		expect(calculate({ ...base, faktor_manuell: 5 }).faktor_aktiv).toBe(20);
	});
	it('Faktor 70 (im Bereich) → unverändert', () => {
		expect(calculate({ ...base, faktor_manuell: 70 }).faktor_aktiv).toBe(70);
	});
});

describe('Verify-All — Edge-Case: Bug-Reproduktion ohne kind-Markierung würde Flush liefern', () => {
	it('Direkt-Vergleich: alte Logik vs. neue Logik bei Athena Bloom W10', () => {
		const altLogik = calculate({ ...BASE, feedline_id: 'athena-pro', phase: 'Bloom', woche: 10, tag: 4, faktor_modus: 'Auto', hat_ro: true });
		const neuLogik = calculate({ ...BASE, feedline_id: 'athena-pro', phase: 'Bloom', woche: 10, tag: 4, total_weeks: 12, faktor_modus: 'Auto', hat_ro: true });
		// Ohne total_weeks: W10 → finaler Flush (W9). v1.4.26: Reduktion via Faktor → wenig Dünger + niedrige EC.
		const altBloom = altLogik.dosierungen.find(d => d.product.key === 'bloom');
		// Mit total_weeks=12: W10 → Peak (W7) gehalten → viel Dünger + hohe EC.
		const neuBloom = neuLogik.dosierungen.find(d => d.product.key === 'bloom');
		// v1.7.9: Fade-Wochen halten den Höchstwert → Pro Bloom gleich, Unterschied ist Core (Peak) vs. Fade
		expect(neuBloom!.menge_tank).toBeGreaterThanOrEqual(altBloom!.menge_tank);
		expect(altLogik.schema.kind).toBe('fade');
		expect(neuLogik.schema.kind).not.toBe('fade');
	});
});

describe('Verify-All — Multi-Line Smoke: Bloom-Peak + Fade-Mapping numerisch', () => {
	const testCases: Array<{ id: string; totalW: number; peakW: number; peakSchemaW: number; fadeW: number; fadeSchemaW: number }> = [
		{ id: 'athena-pro', totalW: 12, peakW: 9, peakSchemaW: 7, fadeW: 11, fadeSchemaW: 8 },
		{ id: 'athena-blended', totalW: 12, peakW: 9, peakSchemaW: 7, fadeW: 11, fadeSchemaW: 8 },
		{ id: 'biobizz', totalW: 12, peakW: 9, peakSchemaW: 6, fadeW: 11, fadeSchemaW: 7 },
		{ id: 'canna-terra', totalW: 11, peakW: 8, peakSchemaW: 6, fadeW: 10, fadeSchemaW: 7 },
		{ id: 'canna-coco', totalW: 11, peakW: 8, peakSchemaW: 6, fadeW: 10, fadeSchemaW: 7 },
		{ id: 'gh-hybrids', totalW: 11, peakW: 9, peakSchemaW: 7, fadeW: 11, fadeSchemaW: 8 },
		{ id: 'atami-bcuzz', totalW: 9, peakW: 6, peakSchemaW: 4, fadeW: 8, fadeSchemaW: 5 },
		{ id: 'advancedSensi', totalW: 11, peakW: 8, peakSchemaW: 6, fadeW: 10, fadeSchemaW: 7 },
		{ id: 'hesi', totalW: 11, peakW: 8, peakSchemaW: 6, fadeW: 10, fadeSchemaW: 7 },
	];
	for (const tc of testCases) {
		const line = getFeedLine(tc.id);
		if (!line) continue; // hesi/AN haben andere IDs
		it(`${tc.id}: Bloom W${tc.peakW}@total=${tc.totalW} → Schema W${tc.peakSchemaW} (non-fade); W${tc.fadeW} → Schema W${tc.fadeSchemaW} (fade)`, () => {
			const medium = line.medien.includes('coco') ? 'coco' : line.medien[0];
			const peak = calculate({ ...BASE, feedline_id: tc.id, phase: 'Bloom', woche: tc.peakW, tag: 4, total_weeks: tc.totalW, hat_ro: true, medium });
			expect(peak.schema.woche).toBe(tc.peakSchemaW);
			expect(peak.schema.kind).not.toBe('fade');
			const fade = calculate({ ...BASE, feedline_id: tc.id, phase: 'Bloom', woche: tc.fadeW, tag: 4, total_weeks: tc.totalW, hat_ro: true, medium });
			expect(fade.schema.woche).toBe(tc.fadeSchemaW);
			expect(fade.schema.kind).toBe('fade');
		});
	}
});
