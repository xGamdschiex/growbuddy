/**
 * Stretch-Scaling Tests — Verifiziert v1.4.20 total_weeks-Logik
 *
 * Bei langen Strains (Sativa/Haze) wird die Peak-Woche gehalten und
 * die Fade-Wochen (kind: 'fade') ans Ende der Phase verschoben.
 */

import { describe, it, expect } from 'vitest';
import { getSchemaForWeek } from './types';
import { athenaPro } from './athena-pro';
import { athenaBlended } from './athena-blended';
import { biobizz } from './biobizz';
import { ghHybrids } from './greenhouse-feeding';
import { atamiBcuzz } from './atami-bcuzz';
import { cannaTerra } from './canna';

describe('Stretch-Scaling — Athena Pro Bloom', () => {
	it('total_weeks=9 (= schema_wochen): Schema unverändert', () => {
		const w7 = getSchemaForWeek(athenaPro, 'Bloom', 7, 9);
		expect(w7?.woche).toBe(7);
		expect(w7?.kind).toBeUndefined(); // Peak ist nicht markiert
		const w8 = getSchemaForWeek(athenaPro, 'Bloom', 8, 9);
		expect(w8?.woche).toBe(8);
		expect(w8?.kind).toBe('fade');
		const w9 = getSchemaForWeek(athenaPro, 'Bloom', 9, 9);
		expect(w9?.woche).toBe(9);
		expect(w9?.kind).toBe('fade');
	});

	it('total_weeks=12: Peak (W7) wird auf W8-W10 gehalten, Fade auf W11-W12 verschoben', () => {
		// W1-W7 = Schema W1-W7 (Aufbau + Peak)
		expect(getSchemaForWeek(athenaPro, 'Bloom', 7, 12)?.woche).toBe(7);
		// W8 = Schema W7 (Peak gehalten)
		expect(getSchemaForWeek(athenaPro, 'Bloom', 8, 12)?.woche).toBe(7);
		// W9 = Schema W7 (Peak gehalten)
		expect(getSchemaForWeek(athenaPro, 'Bloom', 9, 12)?.woche).toBe(7);
		// W10 = Schema W7 (Peak gehalten)
		expect(getSchemaForWeek(athenaPro, 'Bloom', 10, 12)?.woche).toBe(7);
		// W11 = Schema W8 (Fade-Start)
		const w11 = getSchemaForWeek(athenaPro, 'Bloom', 11, 12);
		expect(w11?.woche).toBe(8);
		expect(w11?.kind).toBe('fade');
		// W12 = Schema W9 (Fade-Ende)
		const w12 = getSchemaForWeek(athenaPro, 'Bloom', 12, 12);
		expect(w12?.woche).toBe(9);
		expect(w12?.kind).toBe('fade');
	});

	it('total_weeks=10: Peak gehalten + Fade auf W9+W10', () => {
		expect(getSchemaForWeek(athenaPro, 'Bloom', 7, 10)?.woche).toBe(7);
		// W8 = Peak halten (kein Fade noch)
		expect(getSchemaForWeek(athenaPro, 'Bloom', 8, 10)?.woche).toBe(7);
		// W9 = Schema W8 (Fade-Start)
		expect(getSchemaForWeek(athenaPro, 'Bloom', 9, 10)?.woche).toBe(8);
		// W10 = Schema W9 (Fade-Ende)
		expect(getSchemaForWeek(athenaPro, 'Bloom', 10, 10)?.woche).toBe(9);
	});

	it('v1.4.24 Fix: ohne total_weeks landet Bloom W10+ im finalen Flush (W9), nicht W8', () => {
		// Bug-Report Lauri 2026-06-18: ohne total_weeks (z.B. manuell gewählte Woche) griff der
		// Flush nicht in den echten letzten Wochen — Stretch-Fallback lieferte W8 (Flush-Start).
		// Jetzt: Über das Schema hinaus auf das finale Flush-Ende (W9) clampen.
		expect(getSchemaForWeek(athenaPro, 'Bloom', 10)?.woche).toBe(9);
		expect(getSchemaForWeek(athenaPro, 'Bloom', 11)?.woche).toBe(9);
		expect(getSchemaForWeek(athenaPro, 'Bloom', 12)?.woche).toBe(9);
		// Default-9W: W8 = Fade-Start, W9 = Fade-Ende (direkter Match)
		expect(getSchemaForWeek(athenaPro, 'Bloom', 8)?.woche).toBe(8);
		expect(getSchemaForWeek(athenaPro, 'Bloom', 9)?.woche).toBe(9);
		// Mit total_weeks=12: Peak korrekt gehalten (Fade erst W11/W12)
		const newResult = getSchemaForWeek(athenaPro, 'Bloom', 10, 12);
		expect(newResult?.woche).toBe(7);    // Peak (W7) gehalten
		expect(newResult?.dosierungen.bloom).toBe(20.3);
	});

	it('v1.4.24 Fix: Flush greift in echten letzten 2 Wochen unabhängig von total_weeks', () => {
		// 11-Wochen-Bloom ohne explizites total_weeks (woche treibt die Ableitung)
		const w10 = getSchemaForWeek(athenaPro, 'Bloom', 10, 11); // vorletzte
		const w11 = getSchemaForWeek(athenaPro, 'Bloom', 11, 11); // letzte
		expect(w10?.kind).toBe('fade');
		expect(w11?.kind).toBe('fade');
		expect(w10?.woche).toBe(8); // Fade-Start
		expect(w11?.woche).toBe(9); // Fade-Ende
		// W9 (von 11) noch Peak
		expect(getSchemaForWeek(athenaPro, 'Bloom', 9, 11)?.kind).not.toBe('fade');
	});
});

describe('Stretch-Scaling — GH Hybrids Bloom', () => {
	it('total_weeks=10: Ripen (W8) erscheint als W10, Peak (W7) wird gehalten', () => {
		// W7 = Schema W7 (letzte volle Bloom)
		expect(getSchemaForWeek(ghHybrids, 'Bloom', 7, 10)?.woche).toBe(7);
		// W8 = Peak gehalten (W7)
		expect(getSchemaForWeek(ghHybrids, 'Bloom', 8, 10)?.woche).toBe(7);
		// W9 = Peak gehalten (W7)
		expect(getSchemaForWeek(ghHybrids, 'Bloom', 9, 10)?.woche).toBe(7);
		// W10 = Schema W8 (Ripen)
		const w10 = getSchemaForWeek(ghHybrids, 'Bloom', 10, 10);
		expect(w10?.woche).toBe(8);
		expect(w10?.kind).toBe('fade');
	});
});

describe('Stretch-Scaling — Canna Terra Bloom', () => {
	it('total_weeks=10: Peak (W6) gehalten, Fade (W7+W8) auf W9+W10', () => {
		// W6 = letzte non-fade Woche
		expect(getSchemaForWeek(cannaTerra, 'Bloom', 6, 10)?.woche).toBe(6);
		// W7-W8 = Peak gehalten
		expect(getSchemaForWeek(cannaTerra, 'Bloom', 7, 10)?.woche).toBe(6);
		expect(getSchemaForWeek(cannaTerra, 'Bloom', 8, 10)?.woche).toBe(6);
		// W9 = Fade-Start (W7)
		expect(getSchemaForWeek(cannaTerra, 'Bloom', 9, 10)?.woche).toBe(7);
		// W10 = Fade-Ende (W8)
		expect(getSchemaForWeek(cannaTerra, 'Bloom', 10, 10)?.woche).toBe(8);
	});
});

describe('Stretch-Scaling — Atami Bloom (6W Schema)', () => {
	it('total_weeks=8: Peak (W4) gehalten, Fade (W5+W6) auf W7+W8', () => {
		// W4 = letzte non-fade Woche (offizielles Peak)
		expect(getSchemaForWeek(atamiBcuzz, 'Bloom', 4, 8)?.woche).toBe(4);
		// W5-W6 = Peak gehalten
		expect(getSchemaForWeek(atamiBcuzz, 'Bloom', 5, 8)?.woche).toBe(4);
		expect(getSchemaForWeek(atamiBcuzz, 'Bloom', 6, 8)?.woche).toBe(4);
		// W7 = Fade-Start (W5)
		const w7 = getSchemaForWeek(atamiBcuzz, 'Bloom', 7, 8);
		expect(w7?.woche).toBe(5);
		expect(w7?.kind).toBe('fade');
		// W8 = Fade-Ende (W6)
		const w8 = getSchemaForWeek(atamiBcuzz, 'Bloom', 8, 8);
		expect(w8?.woche).toBe(6);
		expect(w8?.kind).toBe('fade');
	});
});

describe('Stretch-Scaling — total_weeks < schema_wochen (kurze Strains)', () => {
	it('total_weeks=7 bei Athena 9W: Fade endet bei W7, Peak verkürzt', () => {
		// fadeStart = total_weeks - fadeRows.length + 1 = 7 - 2 + 1 = 6
		// W1-W5 = Aufbau (Schema W1-W5)
		// W6 = Fade-Start (Schema W8)
		// W7 = Fade-Ende (Schema W9)
		const w6 = getSchemaForWeek(athenaPro, 'Bloom', 6, 7);
		expect(w6?.woche).toBe(8);
		expect(w6?.kind).toBe('fade');
		const w7 = getSchemaForWeek(athenaPro, 'Bloom', 7, 7);
		expect(w7?.woche).toBe(9);
		expect(w7?.kind).toBe('fade');
	});
});

describe('Stretch-Scaling — Veg-Phase ohne fade-Markierung (Fallback)', () => {
	it('Athena Veg W5 (jenseits 4W Schema) ohne total_weeks → repeat_last', () => {
		const w5 = getSchemaForWeek(athenaPro, 'Veg', 5);
		// Stretch repeat_last → letzte Schema-Veg-Woche = W4
		expect(w5?.woche).toBe(4);
	});

	it('Athena Veg W5 mit total_weeks=8 → keine Fade-Markierungen, gibt letzte Peak-Row', () => {
		const w5 = getSchemaForWeek(athenaPro, 'Veg', 5, 8);
		// fadeRows = [] → kein Fade-Mapping → fällt in peak-Branch
		// idx = min(5-1, 4-1) = 3 → Schema W4
		expect(w5?.woche).toBe(4);
	});
});

describe('Stretch-Scaling — fade-Lines ohne total_weeks (v1.4.24)', () => {
	it('BioBizz Bloom W10 ohne total_weeks → finaler Flush (letzte Fade-Woche)', () => {
		// BioBizz hat fade-Rows (W7+W8). Ohne total_weeks koppelt die Engine den Flush
		// trotzdem ans Ende → W10 = letzte Fade-Woche, nicht eine Peak-Wiederholung.
		const w10 = getSchemaForWeek(biobizz, 'Bloom', 10);
		expect(w10?.kind).toBe('fade');
		// vorletzte (W9) = Fade-Start
		const w9 = getSchemaForWeek(biobizz, 'Bloom', 9);
		expect(w9?.kind).toBe('fade');
	});
});

describe('Stretch-Scaling — Direkter Match hat Priorität', () => {
	it('Athena Bloom W3 mit total_weeks=12 → Schema W3 (unverändert)', () => {
		// W3 < fadeStart (=11) → idx = min(2, peakRows.length-1=6) = 2 → peakRows[2] = W3
		const w3 = getSchemaForWeek(athenaPro, 'Bloom', 3, 12);
		expect(w3?.woche).toBe(3);
	});
});
