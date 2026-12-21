/**
 * Grow-Kurzinfo fürs Pi-Display (v1.7.3).
 *
 * Für den Grow, der im Zelt steht, schickt die App eine kleine Zusammenfassung über das Geräte-Relay:
 * Phase/Woche, letztes Gießen (Zeit, Menge, gedüngt, EC/pH) und das EC je Gießen (gemessen, sonst Soll).
 * Bewusst KEINE Fotos, Notizen, Sortennamen. Gesendet wird nur bei Änderung; ohne Zelt-Grow wird sie gelöscht.
 */
import { get } from 'svelte/store';
import { devicesStore, linkedGrowId } from '$lib/stores/devices';
import { growStore } from '$lib/stores/grow';
import type { CheckIn, Grow } from '$lib/stores/grow';
import { displayPrefs } from '$lib/stores/display-prefs';
import { fromMsPerCm } from '$lib/calc/units';
import type { ECEinheit } from '$lib/calc/units';
import { currentPhasePosition, phaseBoundaries } from '$lib/utils/phase';
import { DEFAULT_PPF, PPF_KEY, areaFromSpace, readNumber } from '$lib/utils/lamp-dli';

export const EC_POINTS = 40;
const SENT_KEY = 'growbuddy_grow_card_sent';
const RETRY_MS = 5 * 60_000;

export interface GrowCard {
	v: 1;
	phase: string;
	week: number;
	day: number;
	unit: ECEinheit;
	/** Beginn der aktuellen Phase (Unix-s) – der Pi rechnet daraus den Tag in der Phase (VPD-Kurve) */
	phase_start: number | null;
	/** Zeltfläche (m², aus dem Grow) + Lampen-PPF (DLI-Tool) – für die DLI-Schätzung am Pi */
	area_m2: number | null;
	ppf: number;
	water: { t: number; ml: number | null; mode: 'hand' | 'reservoir'; nutrients: boolean; ec: number | null; ph: number | null } | null;
	ec: [number, number, 0 | 1][];
}

function ecIn(ms: number | null, unit: ECEinheit): number | null {
	if (ms === null || !Number.isFinite(ms)) return null;
	const v = fromMsPerCm(ms, unit);
	return unit === 'mS/cm' ? Math.round(v * 100) / 100 : Math.round(v);
}

export function buildGrowCard(grow: Grow, checkins: CheckIn[], unit: ECEinheit, ppf = DEFAULT_PPF): GrowCard {
	const own = checkins
		.filter((c) => c.grow_id === grow.id)
		.sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime());
	const sec = (c: CheckIn) => Math.floor(new Date(c.created_at).getTime() / 1000);
	const lastWater = [...own].reverse().find((c) => c.watered);
	const pos = currentPhasePosition(grow, own);
	const bounds = phaseBoundaries(grow, own).filter((b) => b.phase === pos.phase);
	const phaseStart = bounds.length ? Math.floor(bounds[bounds.length - 1].start_ms / 1000) : null;
	return {
		v: 1,
		phase: pos.phase,
		week: pos.week,
		day: pos.day,
		unit,
		phase_start: phaseStart,
		area_m2: areaFromSpace(grow.space),
		ppf,
		water: lastWater
			? {
					t: sec(lastWater),
					ml: lastWater.water_ml ?? null,
					mode: lastWater.water_mode ?? 'hand',
					nutrients: !!lastWater.nutrients_given,
					ec: ecIn(lastWater.ec_measured, unit),
					ph: lastWater.ph_measured ?? null,
				}
			: null,
		// v1.7.12: EC je Gießen (gemessen, sonst Soll aus dem Düngerrechner) – Check-ins ohne Gießen zählen nicht.
		// Drittes Feld: 1 = Sollwert.
		ec: own
			.filter((c) => c.watered && ((c.ec_measured ?? 0) > 0 || (c.ec_target ?? 0) > 0))
			.slice(-EC_POINTS)
			.map((c) => {
				const measured = (c.ec_measured ?? 0) > 0;
				return [sec(c), ecIn(measured ? c.ec_measured : (c.ec_target ?? null), unit) as number, measured ? 0 : 1];
			}),
	};
}

let started = false;
let lastTry = 0;
let pendingKey = '';

function sentKey(): string | null {
	try {
		return localStorage.getItem(SENT_KEY);
	} catch {
		return null;
	}
}

function sync(): void {
	const s = get(devicesStore);
	if (s.gate !== 'ok' || !s.bridge || s.error || Date.now() - lastTry < 2000) return;
	const g = get(growStore);
	const active = g.grows.filter((x) => x.status === 'active');
	const id = linkedGrowId(s, active.map((x) => x.id));
	const grow = id ? active.find((x) => x.id === id) : undefined;
	const card = grow ? buildGrowCard(grow, g.checkins, get(displayPrefs).ec_einheit, readNumber(PPF_KEY, DEFAULT_PPF)) : null;
	const key = `${s.bridge.id}:${JSON.stringify(card)}`;
	if (key === sentKey()) return;
	if (key === pendingKey && Date.now() - lastTry < RETRY_MS) return; // Fehlschlag (z. B. SQL fehlt) → später erneut
	lastTry = Date.now();
	pendingKey = key;
	void devicesStore.sendGrowCard(card).then((r) => {
		if (!r.ok) return;
		try {
			localStorage.setItem(SENT_KEY, key);
		} catch {
			/* dann eben nochmal */
		}
	});
}

export function startGrowCardSync(): void {
	if (started || typeof window === 'undefined') return;
	started = true;
	devicesStore.subscribe(sync);
	growStore.subscribe(sync);
	displayPrefs.subscribe(sync);
}
