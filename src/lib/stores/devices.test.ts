/**
 * Geräte-Store Tests — Supabase ist gemockt, Zugriff läuft über das Geräte-Token (kein Konto).
 */

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { get } from 'svelte/store';

const h = vi.hoisted(() => ({ rpc: vi.fn() }));
vi.mock('@supabase/supabase-js', () => ({ createClient: () => ({ rpc: h.rpc }) }));

import { devicesStore, linkedGrowId, liveClimate, newClientToken, pendingKey, timerEnd } from './devices';

const NOW = 1_800_000_000;
function poll(over: Record<string, unknown> = {}, commands: unknown[] = []) {
	return {
		data: {
			now: NOW,
			bridge: { id: 'b1', name: 'Zelt', grow_id: null, last_seen: NOW - 4, pause_until: null, info: { buffered: 0 } },
			devices: [
				{ device_key: 'L1', kind: 'lamp', name: 'MARS', state: { online: true, linked: true, on: true, level: 36, mode: 'auto', fw: '3.4', min: 10, max: 100, caps: { power: false, level: false }, model: 'MARS' } },
				{ device_key: 'F1', kind: 'fan', name: 'MZF002', state: { online: true, linked: true, on: true, level: 45, mode: 'auto', auto: true, rpm: 1800, temp_c: 24.5, rh: 58, caps: { power: false, level: true } } },
			],
			commands,
			...over,
		},
		error: null,
	};
}

let token = '';

/** Koppelt das Gerät und merkt sich das erzeugte Token. */
async function pair() {
	h.rpc.mockResolvedValueOnce({ data: 'b1', error: null }); // client_pair
	h.rpc.mockResolvedValueOnce(poll()); // erster Abruf
	expect((await devicesStore.claim('ABCDEFGH')).ok).toBe(true);
	const call = h.rpc.mock.calls.find((c) => c[0] === 'client_pair')!;
	token = call[1].p_client;
}

describe('devicesStore', () => {
	beforeEach(async () => {
		h.rpc.mockReset();
		h.rpc.mockResolvedValue({ data: null, error: null });
		await devicesStore.unpair();
		h.rpc.mockReset();
	});

	it('Token: 43 Zeichen base64url, jedes Mal neu', () => {
		const a = newClientToken();
		expect(a).toMatch(/^[A-Za-z0-9_-]{43}$/);
		expect(newClientToken()).not.toBe(a);
	});

	it('ohne Kopplung: kein Cloud-Zugriff', async () => {
		expect(get(devicesStore).gate).toBe('pair');
		await devicesStore.refresh();
		expect((await devicesStore.send('F1', 'level', 50)).ok).toBe(false);
		expect((await devicesStore.pause(10)).ok).toBe(false);
		expect((await devicesStore.invite()).ok).toBe(false);
		expect(await devicesStore.history('24h')).toBeNull();
		expect(h.rpc).not.toHaveBeenCalled();
	});

	it('Kopplung schickt Code + neues Token, danach Abruf mit Token', async () => {
		await pair();
		expect(h.rpc).toHaveBeenCalledWith('client_pair', { p_pair_code: 'ABCDEFGH', p_client: token });
		expect(h.rpc).toHaveBeenCalledWith('client_poll', { p_client: token, p_watch: true });
		expect(get(devicesStore).gate).toBe('ok');
	});

	it('falscher Code: bleibt ungekoppelt', async () => {
		h.rpc.mockResolvedValueOnce({ data: null, error: { message: 'invalid code' } });
		expect(await devicesStore.claim('ABCDEFGH')).toEqual({ ok: false, reason: 'invalid code' });
		expect(get(devicesStore).gate).toBe('pair');
	});

	it('bildet den Abruf ab', async () => {
		await pair();
		const s = get(devicesStore);
		expect(s.bridge).toMatchObject({ id: 'b1', online: true, pausedS: 0 });
		const lamp = s.devices.find((d) => d.kind === 'lamp')!;
		const fan = s.devices.find((d) => d.kind === 'fan')!;
		expect(lamp).toMatchObject({ key: 'L1', online: true, linked: true, level: 36, mode: 'auto', firmware: '3.4', caps: { power: false, level: false } });
		expect(fan).toMatchObject({ tempC: 24.5, rh: 58, rpm: 1800, min: 25, mode: 'auto', caps: { power: false, level: true } });
	});

	it('Token auf dem Server unbekannt (anderswo entkoppelt) → zurück zur Kopplung', async () => {
		await pair();
		h.rpc.mockResolvedValueOnce({ data: null, error: { message: 'unknown client' } });
		await devicesStore.refresh();
		const s = get(devicesStore);
		expect(s.gate).toBe('pair');
		expect(s.bridge).toBeNull();
	});

	it('Bridge offline → Geräte gelten als nicht erreichbar, auch wenn der letzte Status "online" sagt', async () => {
		await pair();
		h.rpc.mockResolvedValueOnce(poll({ bridge: { id: 'b1', name: 'Zelt', last_seen: NOW - 600, pause_until: null, info: {} } }));
		await devicesStore.refresh();
		const s = get(devicesStore);
		expect(s.bridge?.online).toBe(false);
		expect(s.devices.every((d) => !d.online && !d.linked)).toBe(true);
	});

	it('Alarme und Lüftungshinweis der Bridge: angezeigt, bei Bridge offline verworfen', async () => {
		await pair();
		const info = { alerts: [{ title: 'Zelt zu heiß', text: '41 °C' }, { x: 1 }], air_hint: { since: 1, ah: 11.6, vpd: 0.9, target: 1.2 } };
		h.rpc.mockResolvedValueOnce(poll({ bridge: { id: 'b1', name: 'Zelt', last_seen: NOW, pause_until: null, info } }));
		await devicesStore.refresh();
		expect(get(devicesStore).bridge).toMatchObject({ alerts: [{ title: 'Zelt zu heiß', text: '41 °C' }], airHint: { ah: 11.6, vpd: 0.9, target: 1.2 } });
		h.rpc.mockResolvedValueOnce(poll({ bridge: { id: 'b1', name: 'Zelt', last_seen: NOW - 600, pause_until: null, info } }));
		await devicesStore.refresh();
		expect(get(devicesStore).bridge).toMatchObject({ alerts: [], airHint: null });
	});

	it('Pause wird als Restzeit nach DB-Uhr geliefert', async () => {
		await pair();
		h.rpc.mockResolvedValueOnce(poll({ bridge: { id: 'b1', name: 'Zelt', last_seen: NOW, pause_until: NOW + 300, info: {} } }));
		await devicesStore.refresh();
		expect(get(devicesStore).bridge?.pausedS).toBe(300);
	});

	it('Befehl: wartet auf die Bestätigung der Bridge', async () => {
		await pair();
		h.rpc.mockResolvedValueOnce({ data: 'cmd-1', error: null }); // client_command
		h.rpc.mockResolvedValueOnce(poll({}, [{ id: 'cmd-1', status: 'sent', error: null }]));
		const result = devicesStore.send('F1', 'level', 45);
		await vi.waitFor(() => expect(get(devicesStore).pending[pendingKey('F1', 'level')]?.id).toBe('cmd-1'));
		expect(h.rpc).toHaveBeenCalledWith('client_command', { p_client: token, p_device_key: 'F1', p_action: 'level', p_value: 45 });
		await vi.waitFor(() => expect(h.rpc).toHaveBeenCalledTimes(4));

		h.rpc.mockResolvedValueOnce(poll({}, [{ id: 'cmd-1', status: 'done', error: null }]));
		await devicesStore.refresh();
		expect(await result).toEqual({ ok: true });
		expect(get(devicesStore).pending).toEqual({});
	});

	it('Befehl: Ablehnung der Bridge kommt mit Grund zurück', async () => {
		await pair();
		h.rpc.mockResolvedValueOnce({ data: 'cmd-2', error: null });
		h.rpc.mockResolvedValueOnce(poll({}, [{ id: 'cmd-2', status: 'failed', error: 'no confirmation' }]));
		expect(await devicesStore.send('F1', 'level', 45)).toEqual({ ok: false, reason: 'no confirmation' });
		expect(get(devicesStore).pending).toEqual({});
	});

	it('Befehl: Fehler der Datenbank (z. B. nicht freigegeben) sofort zurück', async () => {
		await pair();
		h.rpc.mockResolvedValueOnce({ data: null, error: { message: 'unsupported' } });
		expect(await devicesStore.send('L1', 'level', 50)).toEqual({ ok: false, reason: 'unsupported' });
		expect(get(devicesStore).pending).toEqual({});
	});

	it('schnelle Reglerwerte: nacheinander senden, Zwischenwerte auslassen, der letzte gewinnt', async () => {
		await pair();
		const sent: number[] = [];
		let release: (v: unknown) => void = () => {};
		h.rpc.mockImplementation((fn: string, params: { p_value: number }) => {
			if (fn !== 'client_command') return Promise.resolve(poll({}, [{ id: 'cmd-45', status: 'done', error: null }]));
			sent.push(params.p_value);
			return sent.length === 1 ? new Promise((r) => (release = r)) : Promise.resolve({ data: `cmd-${params.p_value}`, error: null });
		});
		const results = [devicesStore.send('F1', 'level', 41)];
		await vi.waitFor(() => expect(sent).toEqual([41]));
		results.push(...[42, 43, 44, 45].map((v) => devicesStore.send('F1', 'level', v)));
		await new Promise((r) => setTimeout(r, 20));
		expect(sent).toEqual([41]);
		release({ data: 'cmd-41', error: null });
		await vi.waitFor(() => expect(sent).toEqual([41, 45]));
		const settled = await Promise.all(results);
		expect(settled.slice(0, 4).every((r) => r.reason === 'superseded')).toBe(true);
		expect(settled[4]).toEqual({ ok: true });
		expect(get(devicesStore).pending).toEqual({});
	});

	it('Automatik-Grenzen: prüft lokal, sendet client_auto und wartet auf die Bridge', async () => {
		await pair();
		const cfg = { t_min: -18, t_max: 30, rh_min: 40, rh_max: 58 };
		expect(await devicesStore.sendAuto('F1', { ...cfg, rh_max: 41 })).toEqual({ ok: false, reason: 'invalid limits' });
		h.rpc.mockResolvedValueOnce({ data: 'cmd-a', error: null });
		h.rpc.mockResolvedValueOnce(poll({}, [{ id: 'cmd-a', status: 'done', error: null }]));
		expect(await devicesStore.sendAuto('F1', cfg)).toEqual({ ok: true });
		expect(h.rpc).toHaveBeenCalledWith('client_auto', { p_client: token, p_device_key: 'F1', p_t_min: -18, p_t_max: 30, p_rh_min: 40, p_rh_max: 58 });
	});

	it('VPD-Steuerung an/aus und Zeitschaltung gehen an die passenden Funktionen', async () => {
		await pair();
		expect((await devicesStore.sendVpd('F1', 2.5)).ok).toBe(false);
		h.rpc.mockResolvedValueOnce({ data: 'cmd-v', error: null });
		h.rpc.mockResolvedValueOnce(poll({}, [{ id: 'cmd-v', status: 'done', error: null }]));
		expect(await devicesStore.sendVpd('F1', 0.85)).toEqual({ ok: true });
		expect(h.rpc).toHaveBeenCalledWith('client_vpd', { p_client: token, p_device_key: 'F1', p_vpd_min: 0.85 });
		h.rpc.mockResolvedValueOnce({ data: 'cmd-o', error: null });
		h.rpc.mockResolvedValueOnce(poll({}, [{ id: 'cmd-o', status: 'done', error: null }]));
		expect(await devicesStore.sendVpd('F1', null)).toEqual({ ok: true });
		expect(h.rpc).toHaveBeenCalledWith('client_vpd', { p_client: token, p_device_key: 'F1', p_vpd_min: null });
		expect((await devicesStore.sendTimer('L1', { start: '14:00', minutes: 50 })).ok).toBe(false);
		h.rpc.mockResolvedValueOnce({ data: 'cmd-t', error: null });
		h.rpc.mockResolvedValueOnce(poll({}, [{ id: 'cmd-t', status: 'done', error: null }]));
		expect(await devicesStore.sendTimer('L1', { start: '06:00', minutes: 720 })).toEqual({ ok: true });
		expect(h.rpc).toHaveBeenCalledWith('client_timer', { p_client: token, p_device_key: 'L1', p_start: '06:00', p_minutes: 720 });
	});

	it('Zelt-Grow: fest zugeordnet, sonst einziger aktiver Grow', async () => {
		await pair();
		const s = get(devicesStore);
		expect(linkedGrowId(s, ['g1'])).toBe('g1');
		expect(linkedGrowId(s, ['g1', 'g2'])).toBeNull();
		const assigned = { ...s, bridge: { ...s.bridge!, growId: 'g2' } };
		expect(linkedGrowId(assigned, ['g1', 'g2'])).toBe('g2');
		expect(linkedGrowId(assigned, ['g1'])).toBeNull(); // zugeordneter Grow nicht mehr aktiv
		expect(liveClimate(s)).toEqual({ temp: 24.5, rh: 58 });
	});

	it('Lichtende aus Start + Dauer', () => {
		expect(timerEnd({ start: '14:00', minutes: 1200 })).toBe('10:00');
		expect(timerEnd({ start: '06:30', minutes: 720 })).toBe('18:30');
	});

	it('Verlauf fragt ein am Raster ausgerichtetes Fenster ab', async () => {
		await pair();
		h.rpc.mockResolvedValueOnce({ data: [{ t: NOW - 300, temp_c: 24, rh: 55, fan_pct: 40, fan_rpm: 1700, lamp_pct: 60, lamp_on: true }], error: null });
		const hist = await devicesStore.history('24h');
		expect(hist).toMatchObject({ bucketS: 300, toS: NOW + 300, fromS: NOW + 300 - 86400 });
		expect(hist?.points).toHaveLength(1);
		expect(h.rpc).toHaveBeenLastCalledWith('client_history', {
			p_client: token,
			p_from: new Date((NOW + 300 - 86400) * 1000).toISOString(),
			p_to: new Date((NOW + 300) * 1000).toISOString(),
			p_bucket_s: 300,
		});
	});

	it('Netzwerkfehler beim Abruf: Fehler anzeigen, Daten behalten', async () => {
		await pair();
		h.rpc.mockResolvedValueOnce({ data: null, error: { message: 'Failed to fetch' } });
		await devicesStore.refresh();
		const s = get(devicesStore);
		expect(s.error).toBe('Failed to fetch');
		expect(s.bridge?.id).toBe('b1');
	});

	it('einladen, pausieren, zuordnen, entkoppeln rufen die passenden Funktionen', async () => {
		await pair();
		h.rpc.mockResolvedValueOnce({ data: { pair_code: 'XYZW2345', expires_s: 900 }, error: null });
		expect(await devicesStore.invite()).toEqual({ ok: true, code: 'XYZW2345', expiresS: 900 });
		h.rpc.mockResolvedValue(poll());
		await devicesStore.pause(10);
		expect(h.rpc).toHaveBeenCalledWith('client_pause', { p_client: token, p_minutes: 10 });
		await devicesStore.assignGrow('g1');
		expect(h.rpc).toHaveBeenCalledWith('client_assign_grow', { p_client: token, p_grow: 'g1' });
		h.rpc.mockResolvedValueOnce({ data: null, error: null });
		expect((await devicesStore.unpair()).ok).toBe(true);
		expect(h.rpc).toHaveBeenCalledWith('client_unpair', { p_client: token });
		expect(get(devicesStore).gate).toBe('pair');
	});
});
