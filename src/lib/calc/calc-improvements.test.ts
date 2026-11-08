import { describe, it, expect } from 'vitest';
import { calculate, type CalcInput } from './nutrients';
import { getSchemaForWeek } from './feedlines/types';
import { athenaPro } from './feedlines/athena-pro';

function input(overrides: Partial<CalcInput> = {}): CalcInput {
  return {
    feedline_id: 'athena-pro', wasserprofil: 'RO / Destilliert', phase: 'Bloom',
    woche: 1, tag: 4, strain: '', reservoir_L: 10, faktor_modus: 'Auto',
    faktor_manuell: 100, calmag_typ: 'A', ec_einheit: 'mS/cm', medium: 'coco',
    hat_ro: true, system: 'topf', ...overrides,
  };
}

describe('v1.4.28 — Intensitäts-Label (Faktor-Kontext)', () => {
  it('Veg → "Wachstum"', () => {
    expect(calculate(input({ phase: 'Veg', woche: 2 })).intensitaet_label).toBe('Wachstum');
  });
  it('Clone → "Klon"', () => {
    expect(calculate(input({ phase: 'Clone', woche: 1 })).intensitaet_label).toBe('Klon');
  });
  it('Bloom frühe Woche → "Aufbau"', () => {
    expect(calculate(input({ phase: 'Bloom', woche: 1 })).intensitaet_label).toBe('Aufbau');
  });
  it('Bloom Peak-Woche → "Peak"', () => {
    expect(calculate(input({ phase: 'Bloom', woche: 6 })).intensitaet_label).toBe('Peak');
  });
  it('Bloom Fade-Woche → "Flush"', () => {
    expect(calculate(input({ phase: 'Bloom', woche: 9, total_weeks: 9 })).intensitaet_label).toBe('Flush');
  });
});

describe('v1.4.28 — W7 Peak-Plateau (lange Bloom hält echten Peak)', () => {
  it('12W Bloom: gehaltene Peak-Wochen (W8-W10) haben Peak-Faktor (≈ W6)', () => {
    const w6 = calculate(input({ phase: 'Bloom', woche: 6, tag: 7, total_weeks: 12 })).faktor_aktiv;
    const w9 = calculate(input({ phase: 'Bloom', woche: 9, tag: 7, total_weeks: 12 })).faktor_aktiv;
    expect(w9).toBe(w6); // Plateau auf echtem Peak, nicht abgesenkt
  });
  it('W7 ist volle Peak-Woche (fmax 77, kein Taper)', () => {
    const row = getSchemaForWeek(athenaPro, 'Bloom', 7, 9);
    expect(row?.fmax).toBe(77);
  });
  it('Flush bleibt in den letzten 2 Wochen (12W → W11+W12 fade)', () => {
    expect(getSchemaForWeek(athenaPro, 'Bloom', 11, 12)?.kind).toBe('fade');
    expect(getSchemaForWeek(athenaPro, 'Bloom', 12, 12)?.kind).toBe('fade');
    expect(getSchemaForWeek(athenaPro, 'Bloom', 10, 12)?.kind).not.toBe('fade');
  });
});

describe('v1.4.28 — Ca:Mg-Ratio wissenschaftlich (1.5–3.5 ok, Ziel 3:1)', () => {
  it('typischer Athena-Peak (Ca 110/Mg 50 ≈ 2.2) ist ratio_ok', () => {
    const r = calculate(input({ phase: 'Bloom', woche: 5, tag: 7 }));
    expect(r.calmag.camg_ratio).toBeGreaterThanOrEqual(1.5);
    expect(r.calmag.ratio_ok).toBe(true);
  });
});
