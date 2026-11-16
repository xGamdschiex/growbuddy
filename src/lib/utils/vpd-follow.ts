/**
 * VPD-Ziel folgt der Phase (v1.6.5).
 *
 * Ist die VPD-Steuerung an und das Zelt einem Grow zugeordnet, schickt die App der Bridge bei jedem
 * Phasen-/Wochenwechsel das passende Ziel: Untergrenze des wochengenauen Optimalbands
 * (`vpdBandForWeek`, dieselben Werte wie im Check-in). Läuft, sobald irgendeine Seite die Geräte abruft.
 * Abschaltbar (lokal, je Gerät) – dann bleibt das Ziel von Hand.
 */
import { get } from 'svelte/store';
import { devicesStore, linkedGrowId, pendingKey } from '$lib/stores/devices';
import type { DevicesState } from '$lib/stores/devices';
import { growStore } from '$lib/stores/grow';
import type { CheckIn, Grow } from '$lib/stores/grow';
import { currentPhasePosition } from '$lib/utils/phase';
import { vpdBandForWeek } from '$lib/utils/phase-targets';

export const FOLLOW_KEY = 'growbuddy_vpd_follow';
const RETRY_MS = 10 * 60_000;

export interface PhaseVpdTarget {
	target: number;
	stage: string;
	phase: string;
	week: number;
}

/** Ziel-VPD (Untergrenze des Optimalbands, auf 0,05 gerundet) für die heutige Position des Grows. */
export function phaseVpdTarget(grow: Grow, checkins: CheckIn[]): PhaseVpdTarget | null {
	const pos = currentPhasePosition(grow, checkins);
	const band = vpdBandForWeek(pos.phase, pos.week);
	if (!band) return null;
	const target = Math.min(1.6, Math.max(0.4, Math.round(band.opt[0] * 20) / 20));
	return { target, stage: band.stage, phase: pos.phase, week: pos.week };
}

export function followEnabled(): boolean {
	try {
		return localStorage.getItem(FOLLOW_KEY) !== '0';
	} catch {
		return true;
	}
}

export function setFollowEnabled(on: boolean): void {
	try {
		localStorage.setItem(FOLLOW_KEY, on ? '1' : '0');
	} catch {
		/* nur diese Sitzung */
	}
	if (on) lastTry = 0;
}

/** Was die Steuerung gerade tun würde – für die Anzeige. */
export function followTarget(s: DevicesState): PhaseVpdTarget | null {
	const g = get(growStore);
	const active = g.grows.filter((x) => x.status === 'active');
	const id = linkedGrowId(s, active.map((x) => x.id));
	const grow = id ? active.find((x) => x.id === id) : undefined;
	return grow ? phaseVpdTarget(grow, g.checkins.filter((c) => c.grow_id === grow.id)) : null;
}

let started = false;
let lastTry = 0;

export function startVpdFollow(): void {
	if (started || typeof window === 'undefined') return;
	started = true;
	devicesStore.subscribe((s) => {
		if (s.gate !== 'ok' || !s.bridge?.online || s.error || !followEnabled()) return;
		const fan = s.devices.find((d) => d.kind === 'fan');
		if (!fan?.caps.vpd || fan.vpdMin === null || !fan.linked) return; // nur wenn die VPD-Steuerung an ist
		if (fan.vpdAuto?.on) return; // der Pi führt das Ziel selbst nach Phase (sonst würde die App es ihm abnehmen)
		if (s.pending[pendingKey(fan.key, 'vpd')] || Date.now() - lastTry < RETRY_MS) return;
		const t = followTarget(s);
		if (!t || Math.abs(t.target - fan.vpdMin) < 0.025) return;
		lastTry = Date.now();
		void devicesStore.sendVpd(fan.key, t.target);
	});
}
