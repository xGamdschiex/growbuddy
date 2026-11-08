/**
 * FeedLine System — Generische Types für alle Düngerlinien
 *
 * Jede Düngerlinie (Athena, BioBizz, GH Feeding, Atami, etc.)
 * implementiert dieses Interface. Die Calc-Engine arbeitet generisch damit.
 */

// ─── CORE TYPES ──────────────────────────────────────────────────────────

export interface FeedLine {
  id: string;                      // 'athena-pro', 'biobizz', 'gh-grow', 'atami-bcuzz'
  name: string;                    // 'Athena Pro Line'
  hersteller: string;              // 'Athena Ag'
  typ: 'mineral' | 'organisch' | 'hybrid';
  medien: Medium[];                // Für welche Medien geeignet

  produkte: FeedProduct[];         // Variable Anzahl Produkte
  phasen: PhaseConfig[];           // Phasen-Definition mit flexiblen Wochen
  schema: FeedSchemaRow[];         // Dosierungstabelle

  // Feature-Flags: nicht jede Line hat alles
  features: FeedLineFeatures;

  // Line-spezifische Hinweise für den User
  hinweise?: string[];

  /**
   * Optionale Strategy-Hooks für line-spezifische Logik.
   * Lines können hier eigene Mix-Order, Validation, Hinweise etc. liefern.
   * `nutrients.ts` ruft Hooks mit Fallback auf Default-Logik.
   * Backend-only, kein User-sichtbarer Impact.
   */
  module?: LineModule;
}

// ─── PER-LINE MODULE (Strategy Hooks) ────────────────────────────────────

/**
 * Optionale Logik-Hooks pro Düngerlinie.
 * Lines können selektiv Hooks implementieren. Wenn nicht gesetzt, wird
 * Default-Implementation in `nutrients.ts` verwendet.
 *
 * Vorteile:
 * - Line-spezifische Improvements ohne andere Lines zu brechen
 * - `nutrients.ts` bleibt generisch
 * - Per-Line-Tests können Hooks isoliert testen
 */
export interface LineModule {
  /** Mischreihenfolge: was zuerst, was zuletzt? */
  buildMixSteps?: (ctx: MixContext) => MixStep[];

  /** Custom-Hinweise pro Phase/Woche (z.B. "BioBizz: Top-Dressing diese Woche") */
  weekNotes?: (phase: string, woche: number) => string[];

  /** Input-Validierung (z.B. "BioBizz nicht in DWC empfohlen") */
  validateInput?: (input: GenericCalcInput) => { warnings: string[]; errors: string[] };

  /** Empfohlene Add-Ons für diese Line */
  recommendedAddons?: () => Array<{ name: string; reason: string }>;
}

/** Context der dem Mix-Builder übergeben wird (alle Berechnungs-Resultate). */
export interface MixContext {
  line: FeedLine;
  dosierungen: DosierungResult[];
  /** CalMag-Resultat (any: Type aus calmag.ts, hier nicht hard-coupled) */
  calmag: { calmag_mLpL: number; mono_mg_mLpL: number; calmag_mL_total: number; mono_mg_mL_total: number };
  cleanse_mL_tank: number;
  ro_L: number;
  lw_L: number;
  ph_ziel: string;
  ec_soll: number;
  schema: FeedSchemaRow;
  input: GenericCalcInput;
  /** CalMag-Display-Name z.B. 'Athena CalMag' */
  calmag_name: string;
}

export interface MixStep {
  nr: number;
  label: string;
  detail: string;
  menge: string;
}

export type Medium = 'hydro' | 'coco' | 'erde';

export interface FeedLineFeatures {
  /** Athena-Style Auto-Faktor (fmin/fmax Interpolation über 7 Tage) */
  auto_faktor: boolean;
  /** Hat eigene Ca/Mg-Zielwerte im Schema (Athena) */
  calmag_ziele: boolean;
  /** Hat Cleanse-Produkt mit T1/T7 Rampe (Athena) */
  cleanse_rampe: boolean;
  /** Hat Fade-Out Phase (Athena Bloom W8-9) */
  fade: boolean;
  /** CalMag-Ergänzung empfohlen (für weiches Wasser / RO) */
  calmag_empfohlen: boolean;
}

// ─── PRODUCTS ────────────────────────────────────────────────────────────

export interface FeedProduct {
  key: string;                     // Eindeutiger Schlüssel: 'grow', 'bio_bloom', 'pk1314'
  name: string;                    // Display: 'Pro Grow', 'Bio-Bloom', 'PK 13-14'
  einheit: 'g' | 'mL';            // Pulver vs. Flüssig
  pro: 'L' | '10L';               // Bezugsgröße: BioBizz=mL/L, Athena=g/10L, GH=g/L
  kategorie: ProductKategorie;
  icon: string;                    // Für Mix-UI: 'scale', 'flask', 'beaker', etc.
  /** Nur in bestimmten Phasen aktiv? Leer = alle Phasen */
  nur_phasen?: string[];
  /**
   * Wird die Dosis mit dem Auto/Flush-Dosierfaktor skaliert? Default true.
   * `false` für Flush-Produkte wie Athena Fade: Sie laufen GEGENLÄUFIG zum sinkenden
   * Dünge-Faktor (steigen im Flush), folgen ihrer eigenen Schema-Rampe und werden nur
   * mit dem System-Faktor (Hydro-Verdünnung) skaliert, nicht mit dem Auto-Faktor.
   */
  skaliert_mit_faktor?: boolean;
}

export type ProductKategorie = 'base' | 'supplement' | 'booster' | 'enzyme' | 'stimulator';

// ─── SCHEMA (Dosierungstabelle) ──────────────────────────────────────────

export interface FeedSchemaRow {
  phase: string;                   // Generisch: 'Clone', 'Seedling', 'Growth', etc.
  woche: number;
  ec_ziel: number;                 // mS/cm (alle Lines) — Tag 1 der Woche
  ph_min: number;
  ph_max: number;
  /** Dosierungen pro Produkt-Key → Menge in der Einheit des Produkts (Tag 1 der Woche) */
  dosierungen: Record<string, number>;
  /**
   * Optionale Tag-7-End-Werte für lineare Rampe innerhalb der Woche (z.B. Fade/Flush).
   * Wenn gesetzt, interpoliert die Engine Tag 1→7 linear. Wenn nicht gesetzt, gilt
   * `ec_ziel` / `dosierungen` konstant über alle 7 Tage (= bisheriges Verhalten).
   */
  ec_ziel_end?: number;
  dosierungen_end?: Record<string, number>;
  /** Optional: Athena-spezifische Felder */
  fmin?: number;
  fmax?: number;
  ca_ziel?: number;                // mg/L (Tag 1 der Woche)
  mg_ziel?: number;                // mg/L (Tag 1 der Woche)
  /** Optionale Tag-7-End-Ziele für Ca/Mg (Fade-Rampe). Ca bleibt bewusst > 0 (immobil). */
  ca_ziel_end?: number;            // mg/L
  mg_ziel_end?: number;            // mg/L
  /** Cleanse-Rampe (Athena) */
  cleanse_t1?: number;
  cleanse_t7?: number;
  hinweis?: string;
  /**
   * Klassifikation für Skalierungs-Logik bei langen Strains.
   * - 'build' / undefined: Aufbau-Woche
   * - 'peak': Voll-Peak-Woche (wird wiederholt bei langen Strains)
   * - 'fade': Fade/Taper/Ripen-Woche (wird auf Ende verschoben bei langen Strains)
   * Lines ohne markierte Fade-Wochen fallen auf alte Logik zurück.
   */
  kind?: 'build' | 'peak' | 'fade';
}

/**
 * Liefert die für `tag` (1..7) interpolierte Schema-Zeile.
 * Wenn `ec_ziel_end` / `dosierungen_end` gesetzt sind, wird linear Tag 1 → Tag 7
 * interpoliert (für Flush-Rampe). Sonst Identity.
 */
export function rampSchemaForDay(schema: FeedSchemaRow, tag: number): FeedSchemaRow {
  const hasRamp = schema.ec_ziel_end !== undefined
    || schema.dosierungen_end !== undefined
    || schema.ca_ziel_end !== undefined
    || schema.mg_ziel_end !== undefined;
  if (!hasRamp) return schema;

  const t = Math.max(0, Math.min(6, tag - 1)) / 6;
  const lerp = (a: number, b: number) => a + (b - a) * t;

  const ec = schema.ec_ziel_end !== undefined ? lerp(schema.ec_ziel, schema.ec_ziel_end) : schema.ec_ziel;

  const dosEnd = schema.dosierungen_end ?? schema.dosierungen;
  const dos: Record<string, number> = {};
  const keys = new Set([...Object.keys(schema.dosierungen), ...Object.keys(dosEnd)]);
  for (const key of keys) {
    const start = schema.dosierungen[key] ?? 0;
    const end = dosEnd[key] ?? start;
    dos[key] = lerp(start, end);
  }

  const out: FeedSchemaRow = { ...schema, ec_ziel: ec, dosierungen: dos };
  if (schema.ca_ziel_end !== undefined && schema.ca_ziel !== undefined) {
    out.ca_ziel = lerp(schema.ca_ziel, schema.ca_ziel_end);
  }
  if (schema.mg_ziel_end !== undefined && schema.mg_ziel !== undefined) {
    out.mg_ziel = lerp(schema.mg_ziel, schema.mg_ziel_end);
  }
  return out;
}

// ─── PHASE CONFIG ────────────────────────────────────────────────────────

export interface PhaseConfig {
  name: string;                    // 'Clone', 'Veg', 'Bloom', 'Seedling', 'Growth', etc.
  /** Wochen laut offiziellem Schema */
  schema_wochen: number;
  /** Max. Wochen die der User einstellen kann (für längere Strains) */
  max_wochen: number;
  /** Min. Wochen die der User einstellen kann (für kürzere Indicas). Default: schema_wochen. */
  min_wochen?: number;
  /**
   * Stretch-Strategie: Was passiert bei Wochen > schema_wochen?
   * - 'repeat_last': Letzte Schema-Woche wiederholen
   * - 'repeat_peak': Vorletzte Woche wiederholen (letzte = Flush/Fade)
   *
   * Hinweis: Mit `kind: 'fade'`-Markierung wird die moderne `total_weeks`-Skalierung
   * verwendet (Peak halten + Fade ans Ende verschieben). Stretch ist nur noch Fallback
   * für Lines ohne Fade-Markierung.
   */
  stretch: 'repeat_last' | 'repeat_peak';
}

// ─── CALC I/O (generisch) ────────────────────────────────────────────────

export interface GenericCalcInput {
  feedline_id: string;
  wasserprofil: string;
  phase: string;                   // Generisch, nicht mehr hardcoded Phase type
  woche: number;
  tag: number;                     // 1-7
  strain: string;
  reservoir_L: number;
  faktor_modus: 'Auto' | 'Manuell';
  faktor_manuell: number;
  calmag_typ: 'A' | 'B' | 'BB';   // Athena / CANNA / BioBizz CalMag
  ec_einheit: 'mS/cm' | 'µS/cm' | 'ppm500' | 'ppm700';
  medium?: Medium;                 // Für Lines die medium-abhängig dosieren
  ist_ec?: number;
  ist_ph?: number;
}

export interface DosierungResult {
  product: FeedProduct;
  /** Wert aus Schema (z.B. 20.3 g/10L oder 4 mL/L) */
  menge_schema: number;
  /** Skaliert auf Tank (Reservoir * Faktor) */
  menge_tank: number;
  /** Display-Einheit */
  display: string;                 // z.B. '95.8 g' oder '188 mL'
}

// ─── HELPERS ─────────────────────────────────────────────────────────────

/**
 * Findet die Schema-Zeile für Phase+Woche.
 *
 * Skalierungs-Logik (v1.4.20+):
 * - Wenn die Line Fade-Wochen (`kind: 'fade'`) markiert hat, wird bei langen Strains
 *   die Peak-Woche gehalten und die Fade-Wochen auf das Ende der Total-Bloom verschoben.
 * - `total_weeks` ist die User-konfigurierte Bloom-Gesamtdauer (z.B. Sativa 12W).
 * - Ohne `total_weeks` Fallback auf schema_wochen → Schema unverändert.
 * - Ohne `kind`-Markierungen Fallback auf alte Stretch-Strategie (repeat_last / repeat_peak / hold_ec).
 *
 * User-Overrides (v1.4.21+):
 * - Nach Schema-Lookup werden User-Overrides aus `feedlineOverrides`-Store
 *   on-the-fly über die Original-Zeile gemergt (siehe `applyRowOverride`).
 *   Wenn keine Overrides gesetzt sind → no-op.
 *
 * Beispiel Athena Pro Bloom (Schema 9W, W1-W7 Aufbau/Peak, W8+W9 Fade):
 *   total_weeks=12 → W1-W7=Schema, W8-W10=Schema-W7 (Peak halten), W11=Schema-W8, W12=Schema-W9.
 */
export function getSchemaForWeek(
  line: FeedLine,
  phase: string,
  woche: number,
  total_weeks?: number
): FeedSchemaRow | undefined {
  const phaseConfig = line.phasen.find(p => p.name === phase);
  if (!phaseConfig) {
    // Phase nicht definiert → nur direkter Match
    return line.schema.find(r => r.phase === phase && r.woche === woche);
  }

  const rows = line.schema.filter(r => r.phase === phase);
  if (rows.length === 0) return undefined;

  const fadeRows = rows.filter(r => r.kind === 'fade');
  const peakRows = rows.filter(r => r.kind !== 'fade');

  // ── Fade/Flush IMMER an die letzten N Wochen der effektiven Bloom-Dauer koppeln ──
  // Wichtig (v1.4.24): KEIN total_weeks-Guard mehr. Auch ohne explizite Bloom-Dauer
  // muss der Flush in den tatsächlich letzten `fadeRows.length` Wochen erscheinen —
  // sonst landet der User (manuell gewählte Woche → total_weeks=undefined) im Stretch-
  // Fallback und sieht nie den finalen Flush-Endwert (Bug-Report Lauri 2026-06-18).
  //
  // total = explizit gesetzt, sonst schema_wochen — aber nie kleiner als die angefragte
  // Woche (User kann über die geplante Dauer hinaus sein → Flush wandert mit ans Ende)
  // und nie kleiner als das Schema-Minimum (peak + fade).
  if (fadeRows.length > 0) {
    // Effektive Gesamtdauer: explizit gesetzt, sonst Schema-Default. Nie kleiner als die
    // angefragte Woche (User kann über die Plan-Dauer hinaus sein) und nie kleiner als
    // 1 Peak + alle Fade-Wochen (sonst kein Platz für Aufbau). total_weeks DARF kleiner
    // als schema_wochen sein (kurze Indica) — daher minTotal NICHT auf schema_wochen setzen.
    const minTotal = fadeRows.length + 1;
    const total = Math.max(total_weeks ?? phaseConfig.schema_wochen, woche, minTotal);
    const fadeStart = total - fadeRows.length + 1; // erste Fade-Woche im finalen Schedule

    if (woche < fadeStart) {
      // Aufbau/Peak: exakter Match (deckt custom addedRows in der Peak-Zone),
      // sonst peak-Row nach Index (letzte Peak-Woche wird gehalten)
      const direct = rows.find(r => r.woche === woche && r.kind !== 'fade');
      if (direct) return direct;
      const idx = Math.min(woche - 1, peakRows.length - 1);
      return peakRows[Math.max(0, idx)];
    } else {
      // Fade: mappe auf entsprechende Fade-Woche (clamped auf letzte = finaler Flush)
      const fadeIdx = woche - fadeStart;
      return fadeRows[Math.max(0, Math.min(fadeIdx, fadeRows.length - 1))];
    }
  }

  // ── Direkte Suche (kein Stretch nötig) ──
  const direct = rows.find(r => r.woche === woche);
  if (direct) return direct;

  // ── Fallback: alte Stretch-Strategie (für Lines ohne kind-Markierung) ──
  if (woche > phaseConfig.schema_wochen && woche <= phaseConfig.max_wochen) {
    switch (phaseConfig.stretch) {
      case 'repeat_last':
        return rows[rows.length - 1];
      case 'repeat_peak':
        // Vorletzte Woche (Peak), falls > 1 Woche existiert
        return rows.length > 1 ? rows[rows.length - 2] : rows[rows.length - 1];
      default:
        return rows[rows.length - 1];
    }
  }

  return undefined;
}

/**
 * Gibt alle verfügbaren Wochen für eine Phase zurück (inkl. Stretch)
 */
export function getWochenForPhase(line: FeedLine, phase: string): number[] {
  const config = line.phasen.find(p => p.name === phase);
  if (!config) return [];
  return Array.from({ length: config.max_wochen }, (_, i) => i + 1);
}

/**
 * Berechnet die Dosierung für ein Produkt, skaliert auf Tank
 */
export function calcProductDosierung(
  product: FeedProduct,
  schemaMenge: number,
  reservoir_L: number,
  faktor_pct: number
): DosierungResult {
  const scale = faktor_pct / 100;
  let menge_tank: number;

  if (product.pro === '10L') {
    // Athena-Style: g/10L → skalieren auf Reservoir
    menge_tank = round(schemaMenge * scale * (reservoir_L / 10), 3);
  } else {
    // mL/L oder g/L → skalieren auf Reservoir
    menge_tank = round(schemaMenge * scale * reservoir_L, 3);
  }

  const display = product.einheit === 'g'
    ? `${round(menge_tank, 1)} g`
    : `${round(menge_tank, 1)} mL`;

  return {
    product,
    menge_schema: schemaMenge,
    menge_tank,
    display,
  };
}

/**
 * Berechnet den Grow-Tag (Tag im Gesamtgrow) für beliebige Phasen-Konfigurationen
 */
export function calcGrowDay(line: FeedLine, phase: string, woche: number, tag: number): number {
  let days = 0;
  for (const p of line.phasen) {
    if (p.name === phase) break;
    // Vorherige Phasen: schema_wochen * 7 Tage
    days += p.schema_wochen * 7;
  }
  days += (woche - 1) * 7 + tag;
  return days;
}

/**
 * Gesamtdauer eines Grows in Tagen (alle Phasen schema_wochen)
 */
export function calcTotalDays(line: FeedLine): number {
  return line.phasen.reduce((sum, p) => sum + p.schema_wochen * 7, 0);
}

function round(n: number, decimals: number): number {
  const f = Math.pow(10, decimals);
  return Math.round(n * f) / f;
}
