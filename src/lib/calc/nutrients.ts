/**
 * GrowBuddy — Nutrient Calculation Engine
 *
 * Generisch für alle Düngerlinien (Athena, CANNA, BioBizz, AN, GH, Atami).
 *
 * Berechnung:
 * - Schema-Lookup by phase + woche (mit Stretch für längere Strains)
 * - EC-Soll = Schema_EC * faktor/100 * unit_factor + LW_EC * hahn_pct/100 * unit_factor
 * - Produkt-Dosierungen: schema_value * faktor/100 * reservoir_scale
 * - Cleanse ramp (Athena): linear T1→T7
 * - CalMag (optional): Ca-First Logik
 * - Medium-abhängige pH-Korrektur
 */

import type { FeedLine, FeedSchemaRow, GenericCalcInput, DosierungResult, FeedProduct, MixContext, MixStep as MixStepGeneric } from './feedlines/types';
import { getSchemaForWeek, calcProductDosierung, rampSchemaForDay } from './feedlines/types';
import { getFeedLine } from './feedlines/registry';
import { defaultMixSteps } from './feedlines/default-mix';
import type { WasserProfil } from './schema';
import { getWasserProfil, PRODUKTE } from './schema';
import type { ECEinheit } from './units';
import { unitFactor } from './units';
import { calcAutoFaktor, calcFaktor, type FaktorModus } from './factor';
import { calcCalMag, calcHahnPct, calmagEC, type CalMagResult, type CalMagInput } from './calmag';
import { applyRowOverride, getEffectiveFeedLine } from '$lib/stores/feedline-overrides';
import { effectiveSystemFaktor, SYSTEM_FAKTOR_DEFAULTS, displayPrefs, type SystemTyp } from '$lib/stores/display-prefs';
import { get } from 'svelte/store';

import type { CalMagTyp } from './schema';

export interface CalcInput {
  wasserprofil: string;
  phase: string;
  woche: number;
  tag: number;
  strain: string;
  reservoir_L: number;
  faktor_modus: FaktorModus;
  faktor_manuell: number;
  calmag_typ: CalMagTyp;
  ec_einheit: ECEinheit;
  ist_ec?: number;
  ist_ph?: number;
  feedline_id?: string;
  medium?: 'hydro' | 'coco' | 'erde';
  /** Hat der User RO-Wasser? Default: false (die meisten Grower haben kein RO) */
  hat_ro?: boolean;
  /** Custom Wasserprofil (wenn 'Benutzerdefiniert' gewählt) */
  custom_wasser?: { ca: number; mg: number; ec: number; ph: number };
  /** Anbausystem — beeinflusst EC-Dosierung */
  system?: 'topf' | 'autopot' | 'dwc' | 'rdwc';
  /**
   * Geplante Gesamtdauer der aktuellen Phase in Wochen (z.B. Bloom 12W bei Sativa).
   * Bei `total_weeks > schema_wochen` wird die Peak-Woche gehalten und die Fade-Wochen
   * (kind: 'fade') auf das Ende der Phase verschoben. Standard: schema_wochen der Line.
   */
  total_weeks?: number;
  /** Dünge-Korrektur in % (−50…+25, 5er-Schritte): wirkt auf Basis-Dünger, nicht auf CalMag/Flush-Produkte */
  korrektur_pct?: number;
}

export const KORREKTUR_MIN = -50;
export const KORREKTUR_MAX = 25;

/** Korrektur auf den erlaubten Bereich und 5-%-Raster bringen (ungültig → 0). */
export function clampKorrektur(v: number | undefined): number {
  if (v === undefined || !Number.isFinite(v)) return 0;
  return Math.max(KORREKTUR_MIN, Math.min(KORREKTUR_MAX, Math.round(v / 5) * 5));
}

/** EC-Wert passend zur Einheit formatieren (mS/cm 2 Stellen, µS/ppm ganzzahlig). */
export function formatECValue(v: number, unit: ECEinheit): string {
  return unit === 'mS/cm' ? v.toFixed(2) : String(Math.round(v));
}

/**
 * System-Multiplikator auf Dosierfaktor. Hydro-Systeme brauchen niedrigere EC.
 * Werte aus `SYSTEM_FAKTOR_DEFAULTS` (display-prefs). User kann pro System
 * via Settings überschreiben (`displayPrefs.system_faktor`).
 */
export const SYSTEM_FAKTOR = SYSTEM_FAKTOR_DEFAULTS;

/** Effektiven System-Faktor abrufen (User-Override > Default). */
function getSystemFaktor(system: SystemTyp): number {
  try {
    const prefs = get(displayPrefs);
    return effectiveSystemFaktor(system, prefs);
  } catch {
    return SYSTEM_FAKTOR_DEFAULTS[system];
  }
}

// ─── GENERIC RESULT ──────────────────────────────────────────────────────

export interface CalcResult {
  // FeedLine Info
  feedline: FeedLine;

  // Schema reference
  schema: FeedSchemaRow;
  profil: WasserProfil;

  // Factor
  faktor_aktiv: number;
  /** Angewandte Dünge-Korrektur in % (0 = keine) */
  korrektur_pct: number;
  faktor_auto: number;
  /** Kontext-Label für den Faktor: 'Aufbau' | 'Peak' | 'Flush' | 'Wachstum' | 'Klon' */
  intensitaet_label: string;

  // Water mix
  hahn_pct: number;
  ro_L: number;
  lw_L: number;
  lw_ec: number;

  // EC
  ec_ziel_raw: number;
  ec_soll: number;

  // Generische Dosierungen (für alle Lines)
  dosierungen: DosierungResult[];

  // Legacy Athena-Felder (für backwards-compat, 0 bei anderen Lines)
  grow_g: number;
  bloom_g: number;
  core_g: number;
  fade_mL: number;
  cleanse_mL_per_10L: number;
  cleanse_mL_tank: number;

  // CalMag (optional)
  calmag: CalMagResult;

  // pH
  ph_min: number;
  ph_max: number;
  ph_ziel: string;

  // Validations
  ec_check: string;
  ph_check: string;
  ec_budget_ok: boolean;
  ec_budget_warnung: string;

  // Meta-Info für UI
  /** True wenn Feedline organisch (BioBizz) — EC ist nur Richtwert */
  ec_ist_richtwert: boolean;
  /** Stretch-Info: Wenn Woche > schema_wochen, welche Woche wurde tatsächlich genutzt? */
  stretch_info: StretchInfo | null;

  // Mix steps
  mix_steps: MixStep[];
}

export interface StretchInfo {
  /** Vom User angeforderte Woche */
  requested_woche: number;
  /** Tatsächlich verwendete Schema-Woche */
  used_woche: number;
  /** Stretch-Strategie ('repeat_last' | 'repeat_peak' | 'peak_held' | 'fade_shifted') */
  strategy: string;
}

// MixStep aus types.ts re-exportieren für backwards-compat
export type MixStep = MixStepGeneric;

// ─── MAIN CALCULATION ─────────────────────────────────────────────────────

export function calculate(input: CalcInput): CalcResult {
  const feedline_id = input.feedline_id ?? 'athena-pro';
  const baseFeedline = getFeedLine(feedline_id);
  if (!baseFeedline) {
    throw new Error(`FeedLine not found: ${feedline_id}`);
  }
  // User-Struktur-Overrides (Custom-Produkte / Phasen-Wochen-Add/Remove) anwenden
  const feedline = getEffectiveFeedLine(baseFeedline);

  // Schema-Lookup (mit Stretch-Support + total_weeks Skalierung)
  const schemaRaw = getSchemaForWeek(feedline, input.phase, input.woche, input.total_weeks);
  if (!schemaRaw) {
    throw new Error(`Schema not found: ${feedline_id} ${input.phase}|W${input.woche}`);
  }
  // User-Overrides aus Editor-Screen (v1.4.21+) on-the-fly mergen
  const schemaWithOverride = applyRowOverride(feedline_id, schemaRaw);
  // Tag-genaue Flush-Rampe (v1.4.23): wenn ec_ziel_end/dosierungen_end gesetzt → linear Tag 1→7
  const schema = rampSchemaForDay(schemaWithOverride, input.tag);

  // Stretch-Info ermitteln: Liegt die angeforderte Woche außerhalb des Schemas
  // oder wird durch total_weeks ein verschobenes Schema verwendet?
  let stretch_info: StretchInfo | null = null;
  const phaseConfig = feedline.phasen.find(p => p.name === input.phase);
  // Hinweis NUR wenn die tatsächlich verwendete Schema-Woche von der angefragten
  // abweicht (B4-Fix): total_weeks wird aus der Bloom-Dauer abgeleitet und auch in
  // Veg / frühen Bloom-Wochen durchgereicht. Früher feuerte der Block schon, sobald
  // total_weeks > schema_wochen galt (totalScalingAktiv) — dann erschien
  // „Peak-Woche gehalten" obwohl used_woche == requested_woche (irreführend).
  const wocheAbweicht = input.woche !== schema.woche;
  if (phaseConfig && wocheAbweicht) {
    // Erkenne Skalierungs-Typ: Fade verschoben (gemappte Woche ist Fade) hat Vorrang,
    // sonst Peak gehalten (bei echtem Stretch über schema_wochen hinaus).
    const totalScalingAktiv = input.total_weeks !== undefined &&
      input.total_weeks > phaseConfig.schema_wochen;
    let strategy: string = phaseConfig.stretch;
    if (schema.kind === 'fade') {
      strategy = 'fade_shifted';
    } else if (totalScalingAktiv) {
      strategy = 'peak_held';
    }
    stretch_info = {
      requested_woche: input.woche,
      used_woche: schema.woche,
      strategy,
    };
  }

  const profil = getWasserProfil(input.wasserprofil, input.custom_wasser);
  if (!profil) {
    throw new Error(`Wasserprofil not found: ${input.wasserprofil}`);
  }

  const uf = unitFactor(input.ec_einheit);

  // ── Factor ──
  let faktor: number;
  let faktor_auto: number;

  if (feedline.features.auto_faktor && schema.fmin !== undefined && schema.fmax !== undefined) {
    // Athena-Style: Auto-Faktor mit fmin/fmax
    // Vorwoche nachschlagen für glatte Übergänge (kein Rücksprung an Wochengrenzen)
    let prevWeekFmax: number | undefined;
    if (input.woche > 1) {
      const prevSchemaRaw = getSchemaForWeek(feedline, input.phase, input.woche - 1, input.total_weeks);
      const prevSchema = prevSchemaRaw ? applyRowOverride(feedline_id, prevSchemaRaw) : undefined;
      if (prevSchema?.fmax !== undefined) {
        prevWeekFmax = prevSchema.fmax;
      }
    }
    const faktorResult = calcFaktor({
      modus: input.faktor_modus,
      manuell_pct: input.faktor_manuell,
      tag: input.tag,
      schema: { fmin: schema.fmin, fmax: schema.fmax } as any,
      prevWeekFmax,
    });
    faktor = faktorResult.aktiv_pct;
    faktor_auto = faktorResult.auto_pct;
  } else {
    // Andere Lines: Manueller Faktor (Default 100%), geklemmt [20,100] wie Athena
    // (factor.ts). B5-Fix: vorher ungeklemmt → programmatische/importierte Werte
    // (z.B. aus Grow-Snapshot/Sync) konnten die Dosierung überziehen. Der UI-Slider
    // ist bereits auf 20–100 begrenzt; dies deckt nur Nicht-UI-Pfade ab.
    faktor = input.faktor_modus === 'Manuell'
      ? Math.max(20, Math.min(100, input.faktor_manuell))
      : 100;
    faktor_auto = 100;
  }

  // ── Water mix (Hahn-Anteil) ──
  let hahn_pct: number;
  const hat_ro = input.hat_ro === true; // Default false — die meisten Grower haben kein RO
  if (!hat_ro) {
    // Kein RO-Wasser → 100% Leitungswasser
    hahn_pct = 100;
  } else if (feedline.features.calmag_ziele && schema.ca_ziel !== undefined) {
    // Athena: Hahn-Anteil basiert auf Ca-Ziel
    hahn_pct = calcHahnPctGeneric(schema.ca_ziel, profil);
  } else {
    // Andere Lines: Einfacher Hahn-Anteil basiert auf EC-Budget
    hahn_pct = calcHahnPctByEC(schema.ec_ziel, profil);
  }

  const lw_L = round(input.reservoir_L * hahn_pct / 100, 1);
  const ro_L = round(input.reservoir_L * (1 - hahn_pct / 100), 1);
  const lw_ec = round(profil.ec * uf, 2);

  // ── CalMag ──
  let calmag: CalMagResult;
  if (feedline.features.calmag_ziele && schema.ca_ziel !== undefined && schema.mg_ziel !== undefined) {
    // Athena: Volle CalMag-Berechnung mit Ca/Mg-Zielen
    calmag = calcCalMag({
      schema: { ca_ziel: schema.ca_ziel, mg_ziel: schema.mg_ziel } as any,
      profil,
      hahn_pct,
      reservoir_L: input.reservoir_L,
      typ: input.calmag_typ,
    });
  } else if (feedline.features.calmag_empfohlen) {
    // Andere Lines: Vereinfachte CalMag-Berechnung (Schätzwerte)
    const estimated_ca = estimateCalMagTargets(schema.ec_ziel, input.phase);
    calmag = calcCalMag({
      schema: { ca_ziel: estimated_ca.ca, mg_ziel: estimated_ca.mg } as any,
      profil,
      hahn_pct,
      reservoir_L: input.reservoir_L,
      typ: input.calmag_typ,
    });
  } else {
    // Kein CalMag
    calmag = emptyCalMagResult();
  }

  // ── EC-Soll ──
  const ec_ziel_raw = schema.ec_ziel;
  const ist_organisch = feedline.typ === 'organisch';

  // Tatsächlicher Leitungswasser-EC-Anteil im Tank. Ohne RO ist hahn_pct = 100 (reines LW),
  // mit RO wird auf den Ca-Bedarf verdünnt → kleinerer LW-Anteil, kleinere LW-EC.
  const lw_ec_anteil = profil.ec * (hahn_pct / 100);

  // System-Faktor (Topf/AutoPot/DWC/RDWC) — Hydro-Systeme brauchen niedrigere EC.
  const system = input.system ?? 'topf';
  const systemFaktor = getSystemFaktor(system);

  // Dünge-Faktor = Auto-/Manuell-Faktor × System-Faktor.
  //
  // WICHTIG (Audit B2+B3, 2026-11-06): Die Base-Nährstoffe (N-P-K) werden NICHT mehr
  // gegen die Leitungswasser-EC gekürzt.
  //  • B3: Deutsches Leitungswasser ist fast vollständig Härte (Ca/Mg/Bikarbonat; Mainz
  //    ~95% der 0.64 mS/cm). Diese Härte wird bereits über die Ca-First-CalMag-Logik
  //    verrechnet (ca_basis senkt die CalMag-Menge). Die Base-NPK zusätzlich gegen dieselbe
  //    LW-EC zu kürzen wäre Doppelanrechnung → ~20% NPK-Unterdosierung auf hartem Wasser.
  //    Athena-Logik: Härte gegen CalMag, nicht gegen die Base-Linie ("feed the recipe").
  //  • B2: Dadurch ist der RO-Pfad symmetrisch — früher lief die Kürzung NUR ohne RO, sodass
  //    RO (saubereres Wasser!) paradox MEHR Dünger + höhere EC ergab. Jetzt dosiert beides
  //    gleich; RO senkt nur die LW-EC-Last.
  // ec_soll ist damit die PROGNOSTIZIERTE reale Tank-EC (Nährstoff-EC + LW-EC), nicht mehr
  // ein künstlich gehaltener Zielwert.
  // Dünge-Korrektur (v1.7.0): manuelles ± auf die Basis-Dünger bei Über-/Unterversorgung
  // (kleine Schritte; CalMag folgt eigenen Ca/Mg-Zielen, Flush-Produkte eigener Rampe → beide unverändert).
  const korrektur_pct = clampKorrektur(input.korrektur_pct);
  const baseDosierfaktor = systemFaktor !== 1 ? round(faktor * systemFaktor, 1) : faktor;
  const dosierfaktor = korrektur_pct !== 0 ? round(baseDosierfaktor * (1 + korrektur_pct / 100), 1) : baseDosierfaktor;

  // Faktor für Flush-Produkte (z.B. Athena Fade): GEGENLÄUFIG zum sinkenden Dünge-Faktor.
  // Nur System-Anpassung (Hydro-Verdünnung), kein Auto-Faktor — folgt eigener Schema-Rampe.
  const fadeDosierfaktor = round(100 * systemFaktor, 1);

  // EC-Soll = Nährstoff-EC (Schema × Faktor) + reale LW-EC. Bei organischen Lines (BioBizz)
  // ist EC nur grober Richtwert → LW-EC nicht addieren.
  // + CalMag/Mono-Mg-Anteil (v1.6.8): die Produkte bringen eigene Salze mit, die das Schema-EC nicht enthält.
  const calmag_ec = ist_organisch ? 0 : calmagEC(calmag);
  const ec_soll = round(
    ist_organisch
      ? ec_ziel_raw * (dosierfaktor / 100) * uf
      : (ec_ziel_raw * (dosierfaktor / 100) + lw_ec_anteil + calmag_ec) * uf,
    2
  );

  // Warnung bei hoher LW-EC-Last (nur mineralisch, kein RO): empfiehlt RO / niedrigeren
  // Faktor, statt die Nährstoffe still zu kürzen.
  let ec_budget_warnung = '';
  if (!hat_ro && !ist_organisch && profil.ec > 0.05 && ec_ziel_raw > 0) {
    const lw_anteil_am_ziel = lw_ec_anteil / ec_ziel_raw;
    if (lw_anteil_am_ziel >= 0.5) {
      ec_budget_warnung = `Leitungswasser-EC (${round(profil.ec, 2)} mS/cm) macht über die Hälfte der Ziel-EC aus — RO-Wasser beimischen oder Faktor senken.`;
    } else if (ec_soll / uf >= ec_ziel_raw + 0.6) {
      ec_budget_warnung = `Prognostizierte Tank-EC (${round(ec_soll / uf, 2)} mS/cm) liegt deutlich über der Schema-EC — auf hartem Wasser ggf. RO beimischen.`;
    }
  }

  // ── Produkt-Dosierungen (generisch) ──
  const dosierungen: DosierungResult[] = [];
  for (const product of feedline.produkte) {
    // Skip Cleanse — wird separat berechnet (Athena Rampe)
    if (product.key === 'cleanse') continue;

    const schemaMenge = schema.dosierungen[product.key] ?? 0;
    if (schemaMenge <= 0) continue;

    // Phasen-Filter: Nur aktiv in bestimmten Phasen?
    if (product.nur_phasen && product.nur_phasen.length > 0) {
      if (!product.nur_phasen.includes(input.phase)) continue;
    }

    // Flush-Produkte (skaliert_mit_faktor === false) folgen ihrer eigenen Schema-Rampe
    // (steigen im Flush), statt mit dem sinkenden Dünge-Faktor zu schrumpfen.
    const prodFaktor = product.skaliert_mit_faktor === false ? fadeDosierfaktor : dosierfaktor;
    dosierungen.push(calcProductDosierung(product, schemaMenge, input.reservoir_L, prodFaktor));
  }

  // ── Cleanse (Athena-spezifisch: T1→T7 Rampe) ──
  let cleanse_mL_per_10L = 0;
  let cleanse_mL_tank = 0;
  if (feedline.features.cleanse_rampe && schema.cleanse_t1 !== undefined && schema.cleanse_t7 !== undefined) {
    cleanse_mL_per_10L = round(
      schema.cleanse_t1 + (schema.cleanse_t7 - schema.cleanse_t1) * (input.tag - 1) / 6,
      2
    );
    cleanse_mL_tank = round(cleanse_mL_per_10L * (input.reservoir_L / 10), 2);
  }

  // ── Legacy Athena-Felder (backwards-compat) ──
  const grow_g = getDosierungMenge(dosierungen, 'grow');
  const bloom_g = getDosierungMenge(dosierungen, 'bloom');
  const core_g = getDosierungMenge(dosierungen, 'core');
  const fade_mL = getDosierungMenge(dosierungen, 'fade');

  // ── pH (medium-abhängig) ──
  let ph_min = schema.ph_min;
  let ph_max = schema.ph_max;
  const medium = input.medium ?? 'coco';
  if (medium === 'erde' && ph_min < 6.0) {
    ph_min = 6.0;
    ph_max = Math.max(ph_max, 6.5);
  } else if (medium === 'hydro' && ph_max > 6.2) {
    ph_min = Math.min(ph_min, 5.5);
    ph_max = 6.0;
  }
  const ph_ziel = `${ph_min} - ${ph_max}`;

  // ── Validation ──
  let ec_check = '--';
  if (input.ist_ec !== undefined && input.ist_ec > 0) {
    const deviation = Math.abs(input.ist_ec - ec_soll);
    ec_check = deviation < ec_soll * 0.15 ? 'OK' : 'Abweichung > 15%';
  }

  let ph_check = '--';
  if (input.ist_ph !== undefined && input.ist_ph > 0) {
    ph_check = (input.ist_ph >= ph_min && input.ist_ph <= ph_max) ? 'OK' : 'Ausserhalb';
  }

  const ec_budget_ok = profil.ec <= ec_ziel_raw * (dosierfaktor / 100 + 0.3);

  // ── Intensitäts-Label (Kontext für den Faktor beim Wochen-Durchgehen) ──
  const intensitaet_label = calcIntensitaetLabel(feedline, input.phase, schema);

  // ── Mix Steps ──
  const mix_steps = buildMixSteps({
    feedline, dosierungen, calmag,
    cleanse_mL_tank, ro_L, lw_L,
    ph_ziel, ec_soll, input, schema,
  });

  return {
    feedline, schema, profil,
    faktor_aktiv: dosierfaktor,
    korrektur_pct,
    faktor_auto,
    intensitaet_label,
    hahn_pct, ro_L, lw_L, lw_ec,
    ec_ziel_raw, ec_soll,
    dosierungen,
    grow_g, bloom_g, core_g, fade_mL,
    cleanse_mL_per_10L, cleanse_mL_tank,
    calmag,
    ph_min, ph_max, ph_ziel,
    ec_check, ph_check, ec_budget_ok, ec_budget_warnung,
    ec_ist_richtwert: ist_organisch,
    stretch_info,
    mix_steps,
  };
}

// ─── HAHN-ANTEIL HELPERS ─────────────────────────────────────────────────

/** Athena-Style: Hahn-Anteil basiert auf Ca-Ziel des Profils */
function calcHahnPctGeneric(ca_ziel: number, profil: WasserProfil): number {
  if (profil.ca < 0.001) return 100;
  const ratio = ca_ziel / (profil.ca + 0.001);
  return Math.round(Math.min(ratio, 1) * 100);
}

/** Generisch: Hahn-Anteil basiert auf EC-Budget (Leitungswasser-EC vs. Ziel-EC) */
function calcHahnPctByEC(ec_ziel: number, profil: WasserProfil): number {
  if (profil.ec < 0.01) return 100;  // RO Wasser → 100% Hahn
  // Max. Hahn-Anteil so dass LW-EC nicht > 30% des Ziel-EC ausmacht
  const maxHahn = (ec_ziel * 0.3) / profil.ec;
  return Math.round(Math.min(maxHahn, 1) * 100);
}

// ─── CALMAG HELPERS ──────────────────────────────────────────────────────

/** Schätzwerte für Ca/Mg-Ziel basierend auf EC (für Lines ohne eigene Ziele) */
function estimateCalMagTargets(ec_ziel: number, phase: string): { ca: number; mg: number } {
  // Faustregel: Ca ~ 40-50x EC, Mg ~ 15-20x EC
  const isBloom = phase.toLowerCase().includes('bloom') || phase.toLowerCase().includes('flower');
  return {
    ca: round(ec_ziel * (isBloom ? 45 : 35), 0),
    mg: round(ec_ziel * (isBloom ? 18 : 12), 0),
  };
}

/** Leeres CalMag-Result (für Lines ohne CalMag) */
function emptyCalMagResult(): CalMagResult {
  return {
    calmag_mLpL: 0, mono_mg_mLpL: 0,
    calmag_mL_total: 0, mono_mg_mL_total: 0,
    tropfen_pL: 0, tropfen_total: 0,
    ca_ist: 0, mg_ist: 0, mg_via_calmag: 0,
    delta_ca: 0, delta_mg: 0,
    camg_ratio: 0, ratio_ok: true,
    ca_basis: 0, mg_basis: 0,
    delta_ca_needed: 0, delta_mg_needed: 0,
  };
}

// ─── DOSIERUNG HELPER ────────────────────────────────────────────────────

function getDosierungMenge(dosierungen: DosierungResult[], key: string): number {
  const d = dosierungen.find(d => d.product.key === key);
  return d ? d.menge_tank : 0;
}

// ─── MIX STEPS (Strategy-Pattern via line.module) ───────────────────────

interface MixStepInput {
  feedline: FeedLine;
  dosierungen: DosierungResult[];
  calmag: CalMagResult;
  cleanse_mL_tank: number;
  ro_L: number;
  lw_L: number;
  ph_ziel: string;
  ec_soll: number;
  input: CalcInput;
  schema: FeedSchemaRow;
}

function buildMixSteps(p: MixStepInput): MixStep[] {
  // CalMag-Label
  const calmagLabels: Record<string, string> = { A: 'Athena CalMag', B: 'CANNA CalMag', BB: 'BioBizz CalMag' };
  const calmag_name = calmagLabels[p.input.calmag_typ] ?? 'CalMag';

  const ctx: MixContext = {
    line: p.feedline,
    dosierungen: p.dosierungen,
    calmag: {
      calmag_mLpL: p.calmag.calmag_mLpL,
      mono_mg_mLpL: p.calmag.mono_mg_mLpL,
      calmag_mL_total: p.calmag.calmag_mL_total,
      mono_mg_mL_total: p.calmag.mono_mg_mL_total,
    },
    cleanse_mL_tank: p.cleanse_mL_tank,
    ro_L: p.ro_L,
    lw_L: p.lw_L,
    ph_ziel: p.ph_ziel,
    ec_soll: p.ec_soll,
    schema: p.schema,
    input: p.input as unknown as GenericCalcInput,
    calmag_name,
  };

  // Strategy-Pattern: Line-eigenes Modul oder Default-Logik
  if (p.feedline.module?.buildMixSteps) {
    return p.feedline.module.buildMixSteps(ctx);
  }
  return defaultMixSteps(ctx);
}

function round(n: number, decimals: number): number {
  const f = Math.pow(10, decimals);
  return Math.round(n * f) / f;
}

/**
 * Kontext-Label für den Faktor — hilft beim Wochen-Durchgehen einzuordnen,
 * ob man im Aufbau, am Peak oder im Flush ist.
 */
function calcIntensitaetLabel(feedline: FeedLine, phase: string, schema: FeedSchemaRow): string {
  if (schema.kind === 'fade') return 'Flush';
  const p = phase.toLowerCase();
  if (p.includes('clone') || p.includes('klon') || p.includes('steck')) return 'Klon';
  if (p.includes('veg') || p.includes('wachs') || p.includes('grow')) return 'Wachstum';
  // Blüte: Peak vs. Aufbau über fmax relativ zum Phasen-Maximum
  const phaseRows = feedline.schema.filter(r => r.phase === phase && r.kind !== 'fade');
  const maxFmax = Math.max(0, ...phaseRows.map(r => r.fmax ?? 0));
  const curFmax = schema.fmax ?? 0;
  if (maxFmax > 0 && curFmax >= maxFmax - 3) return 'Peak';
  return 'Aufbau';
}
