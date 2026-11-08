/**
 * FeedLine-Overrides Store — User-spezifische Anpassungen der Hersteller-Schema-Werte.
 *
 * Format:
 *   {
 *     "athena-pro": {
 *       "Bloom": {
 *         "5": { ec_ziel: 3.2, dosierungen: { bloom: 22.0 } }
 *       }
 *     }
 *   }
 *
 * Die Overrides werden beim Schema-Lookup automatisch über die Original-Werte gemergt
 * (siehe `getEffectiveFeedLine` in registry).
 *
 * Strategie:
 * - Override == Partial<FeedSchemaRow> → nur überschriebene Felder werden ersetzt
 * - Original-Schema bleibt unverändert
 * - Reset → Override löschen → Original-Wert greift wieder
 *
 * Persistence: localStorage Schlüssel `growbuddy_feedline_overrides`,
 * auch im Backup/Restore enthalten.
 */

import { writable } from 'svelte/store';
import { safeSetItem } from '$lib/utils/storage-safe';
import type { FeedSchemaRow, FeedLine, FeedProduct } from '$lib/calc/feedlines/types';

// ─── TYPES ───────────────────────────────────────────────────────────────

export type SchemaRowOverride = Partial<Omit<FeedSchemaRow, 'phase' | 'woche'>>;

/** Cell-Overrides — flach pro lineId/phase/woche. */
export type CellOverrides = Record<string, Record<string, Record<number, SchemaRowOverride>>>;

/** Strukturelle Overrides (v2): Custom-Produkte und Phase/Wochen-Add/Remove pro Line. */
export interface LineStructure {
	/** Zusätzliche Produkte, die der User dieser Line hinzugefügt hat. */
	products?: FeedProduct[];
	/** Zusätzliche Schema-Zeilen (Wochen) jenseits des Hersteller-Schemas. */
	addedRows?: FeedSchemaRow[];
	/** Zeilen, die der User aus dem Hersteller-Schema entfernt hat. */
	removedRows?: Array<{ phase: string; woche: number }>;
}

export interface OverridesState {
	cells: CellOverrides;
	structure: Record<string, LineStructure>;
}

const STORAGE_KEY = 'growbuddy_feedline_overrides';
/** Aktuelle Format-Version. v2 = Cells + Structure. */
const CURRENT_VERSION = 2;

const EMPTY: OverridesState = { cells: {}, structure: {} };

/**
 * Migriert importierten/geladenen State auf das aktuelle v2-Format.
 * Akzeptiert:
 *   - v2-Format: `{ version: 2, overrides: { cells, structure } }` oder raw `{ cells, structure }`
 *   - v1-Format: `{ version?: 1, overrides?: {lineId: {phase: {woche: patch}}} }` oder raw `{lineId: {...}}`
 *   - Sehr alt: nur lineId-Map ohne Wrapper
 * Returns null bei invalidem Format.
 */
function migrate(parsed: any): OverridesState | null {
	if (typeof parsed !== 'object' || parsed === null) return null;
	const version: number = typeof parsed.version === 'number' ? parsed.version : 1;
	const incoming: any = parsed.overrides ?? parsed;
	if (typeof incoming !== 'object' || incoming === null) return null;

	// v2 erkannt? Schon im Zielformat.
	if (incoming.cells !== undefined || incoming.structure !== undefined) {
		const cells = (incoming.cells ?? {}) as CellOverrides;
		const structure = (incoming.structure ?? {}) as Record<string, LineStructure>;
		return { cells, structure };
	}

	// v1: rohe Cell-Map → in v2 wrappen
	// Sanity-Validate: jeder lineId-Wert muss ein Object sein
	for (const lineId of Object.keys(incoming)) {
		if (typeof incoming[lineId] !== 'object' || incoming[lineId] === null) return null;
	}
	void version;
	return { cells: incoming as CellOverrides, structure: {} };
}

function loadState(): OverridesState {
	if (typeof window === 'undefined' || typeof localStorage === 'undefined') return { cells: {}, structure: {} };
	try {
		const raw = localStorage.getItem(STORAGE_KEY);
		if (!raw) return { cells: {}, structure: {} };
		const parsed = JSON.parse(raw);
		return migrate(parsed) ?? { cells: {}, structure: {} };
	} catch {
		return { cells: {}, structure: {} };
	}
}

// ─── STORE ───────────────────────────────────────────────────────────────

function createOverridesStore() {
	const { subscribe, set, update } = writable<OverridesState>(loadState());

	subscribe(state => {
		safeSetItem(STORAGE_KEY, JSON.stringify(state));
	});

	return {
		subscribe,
		/** Override für eine Schema-Zeile setzen (merge auf vorhandenen Patch). */
		setRow(lineId: string, phase: string, woche: number, patch: SchemaRowOverride) {
			update(s => {
				const cells = { ...s.cells };
				if (!cells[lineId]) cells[lineId] = {};
				if (!cells[lineId][phase]) cells[lineId][phase] = {};
				const existing = cells[lineId][phase][woche] ?? {};
				const merged: SchemaRowOverride = { ...existing, ...patch };
				if (patch.dosierungen) {
					merged.dosierungen = { ...(existing.dosierungen ?? {}), ...patch.dosierungen };
				}
				cells[lineId][phase][woche] = merged;
				return { ...s, cells };
			});
		},
		/** Einzelnen Feld-Override entfernen. */
		clearField(lineId: string, phase: string, woche: number, field: keyof SchemaRowOverride) {
			update(s => {
				const cells: CellOverrides = JSON.parse(JSON.stringify(s.cells));
				const row = cells[lineId]?.[phase]?.[woche];
				if (!row) return s;
				delete row[field];
				if (Object.keys(row).length === 0) {
					delete cells[lineId][phase][woche];
					if (Object.keys(cells[lineId][phase]).length === 0) delete cells[lineId][phase];
					if (Object.keys(cells[lineId]).length === 0) delete cells[lineId];
				}
				return { ...s, cells };
			});
		},
		/** Override für eine ganze Woche entfernen. */
		clearRow(lineId: string, phase: string, woche: number) {
			update(s => {
				const cells: CellOverrides = JSON.parse(JSON.stringify(s.cells));
				if (cells[lineId]?.[phase]?.[woche]) {
					delete cells[lineId][phase][woche];
					if (Object.keys(cells[lineId][phase]).length === 0) delete cells[lineId][phase];
					if (Object.keys(cells[lineId]).length === 0) delete cells[lineId];
				}
				return { ...s, cells };
			});
		},
		/** Alle Overrides für eine Line entfernen (Cells + Structure). */
		clearLine(lineId: string) {
			update(s => {
				const cells = { ...s.cells };
				const structure = { ...s.structure };
				delete cells[lineId];
				delete structure[lineId];
				return { cells, structure };
			});
		},
		/** Custom-Produkt zu einer Line hinzufügen. */
		addProduct(lineId: string, product: FeedProduct) {
			update(s => {
				const structure = { ...s.structure };
				const cur = structure[lineId] ?? {};
				const products = [...(cur.products ?? [])];
				const idx = products.findIndex(p => p.key === product.key);
				if (idx >= 0) products[idx] = product;
				else products.push(product);
				structure[lineId] = { ...cur, products };
				return { ...s, structure };
			});
		},
		/** Custom-Produkt entfernen. */
		removeProduct(lineId: string, key: string) {
			update(s => {
				const structure = { ...s.structure };
				const cur = structure[lineId];
				if (!cur?.products) return s;
				structure[lineId] = { ...cur, products: cur.products.filter(p => p.key !== key) };
				return { ...s, structure };
			});
		},
		/** Schema-Zeile (Woche) hinzufügen. */
		addRow(lineId: string, row: FeedSchemaRow) {
			update(s => {
				const structure = { ...s.structure };
				const cur = structure[lineId] ?? {};
				const addedRows = [...(cur.addedRows ?? [])];
				const idx = addedRows.findIndex(r => r.phase === row.phase && r.woche === row.woche);
				if (idx >= 0) addedRows[idx] = row;
				else addedRows.push(row);
				// removedRows-Einträge für diese Position aufheben (Wiedereinfügen)
				const removedRows = (cur.removedRows ?? []).filter(r => !(r.phase === row.phase && r.woche === row.woche));
				structure[lineId] = { ...cur, addedRows, removedRows };
				return { ...s, structure };
			});
		},
		/** Schema-Zeile (Woche) entfernen — markiert sie als removed (für Hersteller-Schema-Rows), oder entfernt aus addedRows. */
		removeRow(lineId: string, phase: string, woche: number) {
			update(s => {
				const structure = { ...s.structure };
				const cur = structure[lineId] ?? {};
				const addedRows = (cur.addedRows ?? []).filter(r => !(r.phase === phase && r.woche === woche));
				const removedRows = [...(cur.removedRows ?? [])];
				if (!removedRows.some(r => r.phase === phase && r.woche === woche)) {
					removedRows.push({ phase, woche });
				}
				structure[lineId] = { ...cur, addedRows, removedRows };
				return { ...s, structure };
			});
		},
		/** removedRows-Markierung aufheben (Hersteller-Row wieder einblenden). */
		restoreRow(lineId: string, phase: string, woche: number) {
			update(s => {
				const structure = { ...s.structure };
				const cur = structure[lineId];
				if (!cur?.removedRows) return s;
				structure[lineId] = { ...cur, removedRows: cur.removedRows.filter(r => !(r.phase === phase && r.woche === woche)) };
				return { ...s, structure };
			});
		},
		/** Komplett zurücksetzen. */
		reset() {
			set({ cells: {}, structure: {} });
		},
		/** Aktuellen State als JSON exportieren. */
		exportJson(): string {
			let snapshot: OverridesState = EMPTY;
			const unsub = subscribe(s => { snapshot = s; });
			unsub();
			return JSON.stringify({ version: CURRENT_VERSION, overrides: snapshot, exported_at: new Date().toISOString() }, null, 2);
		},
		/** JSON importieren (mergen statt überschreiben). Unterstützt Migrations. */
		importJson(json: string): boolean {
			try {
				const parsed = JSON.parse(json);
				const incoming = migrate(parsed);
				if (incoming === null) return false;
				update(s => ({
					cells: { ...s.cells, ...incoming.cells },
					structure: { ...s.structure, ...incoming.structure },
				}));
				return true;
			} catch {
				return false;
			}
		},
	};
}

export const feedlineOverrides = createOverridesStore();

// ─── HELPER: Synchron lesen (ohne subscribe — für Calc-Engine) ───────────

let _cachedState: OverridesState = EMPTY;
// Subscribe unconditionally — funktioniert in Browser, Node (vitest), SSR.
// Initial-Load liest localStorage nur wenn vorhanden.
feedlineOverrides.subscribe(s => { _cachedState = s; });

/** Synchron alle Overrides lesen — für Calc-Engine ohne Subscribe-Overhead. */
export function getOverrides(): OverridesState {
	return _cachedState;
}

/** Override für eine einzelne Zeile bekommen oder leer. */
export function getRowOverride(lineId: string, phase: string, woche: number): SchemaRowOverride {
	return _cachedState.cells[lineId]?.[phase]?.[woche] ?? {};
}

/**
 * Wendet User-Overrides auf eine Schema-Zeile an.
 * - `dosierungen` werden tief gemergt (Original-Werte bleiben außer für überschriebene Keys)
 * - Andere Felder werden flach überschrieben
 * - Wenn keine Overrides vorhanden → Original-Row zurückgeben (gleiche Referenz)
 */
export function applyRowOverride<R extends FeedSchemaRow>(lineId: string, row: R): R {
	const ov = getRowOverride(lineId, row.phase, row.woche);
	if (!ov || Object.keys(ov).length === 0) return row;
	const merged: R = { ...row, ...ov };
	if (ov.dosierungen) {
		merged.dosierungen = { ...row.dosierungen, ...ov.dosierungen };
	}
	return merged;
}

/** Prüft ob für eine Zeile Overrides existieren. */
export function hasRowOverride(lineId: string, phase: string, woche: number): boolean {
	const ov = _cachedState.cells[lineId]?.[phase]?.[woche];
	return ov !== undefined && Object.keys(ov).length > 0;
}

/**
 * Liefert die effektive FeedLine mit angewandten Struktur-Overrides:
 *   - Custom-Produkte werden in `produkte` ergänzt
 *   - `addedRows` werden ins Schema einsortiert (Phase-Reihenfolge + Woche)
 *   - `removedRows` werden aus dem Schema entfernt
 *   - Cell-Overrides werden NICHT hier angewandt (das macht `applyRowOverride` on-the-fly,
 *     damit Tag-Rampe + Stretch korrekt durch die Engine läuft)
 */
export function getEffectiveFeedLine(line: FeedLine): FeedLine {
	const struct = _cachedState.structure[line.id];
	if (!struct || (!struct.products?.length && !struct.addedRows?.length && !struct.removedRows?.length)) {
		return line;
	}

	const phasenOrder = line.phasen.map(p => p.name);
	function phaseIdx(name: string): number {
		const i = phasenOrder.indexOf(name);
		return i === -1 ? 999 : i;
	}

	let schema = line.schema;
	if (struct.removedRows?.length) {
		const blocked = new Set(struct.removedRows.map(r => `${r.phase}|${r.woche}`));
		schema = schema.filter(r => !blocked.has(`${r.phase}|${r.woche}`));
	}
	if (struct.addedRows?.length) {
		schema = [...schema, ...struct.addedRows];
	}
	// Sortieren: erst nach Phase-Reihenfolge in der Line, dann nach Woche
	schema = [...schema].sort((a, b) => {
		const pi = phaseIdx(a.phase) - phaseIdx(b.phase);
		if (pi !== 0) return pi;
		return a.woche - b.woche;
	});

	const produkte = struct.products?.length ? [...line.produkte, ...struct.products] : line.produkte;
	return { ...line, schema, produkte };
}
