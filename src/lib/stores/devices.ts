/**
 * Geräte-Store — Lampe/Abluft über die Raspberry-Pi-Bridge (v1.6.0).
 *
 * Die App spricht nie selbst Bluetooth: Die Bridge neben dem Zelt gleicht Status, Messwerte
 * und Befehle über Supabase-Funktionen ab (siehe supabase-schema.sql, Block GERÄTE-RELAY).
 * Ausnahme vom Lokal-only-Prinzip: NUR Geräte-Daten laufen über die Cloud, Grows/Check-ins/Fotos nie.
 *
 * Kein Konto: Beim Koppeln erzeugt die App ein zufälliges Geräte-Token (localStorage).
 * Die Datenbank kennt nur dessen Hash. Wer das Token hat, sieht und steuert die Bridge.
 */

import { writable, get } from 'svelte/store';
import type { SupabaseClient } from '@supabase/supabase-js';
import { bridgeOnline, historyWindow, type HistoryPoint, type HistoryRange } from '$lib/utils/devices';

export type DeviceAction = 'power' | 'level' | 'auto' | 'vpd' | 'timer' | 'ramp' | 'fanreg';

/** Sonnenauf-/-untergang: Dauer je 0–120 min (0 = aus), Ziel-Helligkeit 10–100 %. Die Bridge fährt die Rampen. */
export interface RampCfg {
	rise: number;
	set: number;
	level: number;
}

export function validRamp(r: RampCfg): boolean {
	return [r.rise, r.set, r.level].every(Number.isInteger) && r.rise >= 0 && r.rise <= 120 && r.set >= 0 && r.set <= 120 && r.level >= 10 && r.level <= 100;
}

function parseRamp(v: any): RampCfg | null {
	const r = { rise: v?.rise, set: v?.set, level: v?.level };
	return typeof r.rise === 'number' && typeof r.set === 'number' && typeof r.level === 'number' && validRamp(r) ? r : null;
}

export interface TimerCfg {
	/** Lichtbeginn in Ortszeit "HH:MM" */
	start: string;
	/** Lichtdauer in Minuten (60–1440, 15er-Schritte) */
	minutes: number;
}

export const VPD_LIMITS = [0.4, 1.6] as const;

export function validTimer(c: TimerCfg): boolean {
	return /^([01]\d|2[0-3]):[0-5]\d$/.test(c.start) && Number.isInteger(c.minutes) && c.minutes >= 60 && c.minutes <= 1440 && c.minutes % 15 === 0;
}

function parseTimer(v: any): TimerCfg | null {
	const t = { start: v?.start, minutes: v?.minutes };
	return typeof t.start === 'string' && typeof t.minutes === 'number' && validTimer(t) ? t : null;
}

/** Lichtende "HH:MM" aus Start + Dauer */
export function timerEnd(c: TimerCfg): string {
	const [h, m] = c.start.split(':').map(Number);
	const end = (h * 60 + m + c.minutes) % 1440;
	return `${String(Math.floor(end / 60)).padStart(2, '0')}:${String(end % 60).padStart(2, '0')}`;
}

/** Lüfter-Automatik: läuft, wenn Feuchte bzw. Temperatur über dem Maximum liegt (Hysterese ±1). */
export interface AutoCfg {
	t_min: number;
	t_max: number;
	rh_min: number;
	rh_max: number;
}

export const AUTO_LIMITS = { t: [-18, 45], rh: [20, 95] } as const;
export type DeviceGate = 'loading' | 'ok' | 'pair';

export interface DeviceInfo {
	key: string;
	kind: 'lamp' | 'fan';
	model: string;
	/** Bridge erreichbar UND Gerät meldet sich gerade (Status jünger als 30 s) */
	online: boolean;
	/** Bridge hat eine eigene Verbindung zum Gerät → Befehle möglich */
	linked: boolean;
	/** Lampe: an. Abluft: läuft gerade (die Automatik des Lüfters schaltet selbst). */
	on: boolean | null;
	level: number | null;
	/** "auto" = Zeitschaltung/Automatik des Geräts aktiv, "cmd" = abgeschaltet */
	mode: 'auto' | 'cmd' | null;
	firmware: string | null;
	min: number;
	max: number;
	/** Was die Bridge für dieses Modell freigibt (nur am echten Gerät bestätigte Befehle) */
	caps: { power: boolean; level: boolean; auto: boolean; vpd: boolean; timer: boolean; ramp: boolean; fanreg: boolean };
	/** Lampe: Sonnenauf-/-untergang + Ziel-Helligkeit */
	rampCfg: RampCfg | null;
	/** VPD-Steuerung (Bridge führt rF-Max nach): Ziel-Minimum in kPa, null = aus */
	vpdMin: number | null;
	/** VPD-Ziel seit ≥ 20 min nicht gehalten: zu feucht / sehr trocken (meldet die Bridge) */
	vpdIssue: { kind: 'humid' | 'dry'; since: number } | null;
	/** VPD-Ziel führt der Pi automatisch nach Phase (Kurve, max. 0,05 kPa/Tag); end/endT = wohin die Rampe läuft */
	vpdAuto: { on: boolean; target: number | null; end: number | null; endT: number | null; floor: number | null; ramp: Partial<Record<'seedling' | 'veg' | 'bloom', number>> | null } | null;
	/** Lüfterregelung der Bridge (Sweet-Spot-Suche zwischen min und max); null = Gerät kann es nicht */
	fanReg: { on: boolean; min: number; max: number; reason: string | null; phase: string | null; vpd: number | null; score: number | null; nextS: number | null;
		/** beste Stufe: gemessen (src measured, reach = höchster erreichbarer VPD) oder grobe Modell-Schätzung */
		best: { level: number; vpd: number; temp: number; src: 'measured' | 'model'; reach: number | null } | null;
		/** letzte Bewertung (Unix-s) und letzte Stufen-Änderung */
		checkedT: number | null; last: { t: number; from: number; to: number; why: string } | null } | null;
	/** Lampen-Zeitschaltung in Ortszeit (die Lampe meldet sie nicht selbst zurück) */
	timerCfg: TimerCfg | null;
	/** Zuletzt gesetzte Automatik-Grenzen (Gerät meldet sie nicht selbst zurück) */
	autoCfg: AutoCfg | null;
	rpm: number | null;
	tempC: number | null;
	rh: number | null;
	clockSkewS: number | null;
}

export interface BridgeInfo {
	id: string;
	name: string;
	growId: string | null;
	lastSeen: number | null;
	online: boolean;
	/** Restsekunden der Bluetooth-Pause, 0 = läuft */
	pausedS: number;
	/** Messzeilen, die auf dem Pi noch auf Übertragung warten */
	buffered: number | null;
	/** Geheimes ntfy-Thema für Alarme aufs Handy (null = aus) */
	ntfy: string | null;
	/** Außensensor (passiv mitgelesen von der Bridge, v1.7.9) – null, wenn keiner/zu alt */
	outdoor: { temp: number | null; rh: number | null; bat: number | null; ageS: number | null } | null;
	/** Gemeldete Alarme der Bridge (dieselben wie Push/Display) */
	alerts: { title: string; text: string }[];
	/** Raumluft zu feucht → lüften (g/m³, VPD und Ziel in kPa) */
	airHint: { ah: number; vpd: number; target: number } | null;
}

export interface PendingCommand {
	seq: number;
	id: string | null;
	value: number;
	since: number;
}

export interface DevicesState {
	gate: DeviceGate;
	loaded: boolean;
	error: string | null;
	/** DB-Zeit des letzten Abrufs (s) */
	now: number;
	bridge: BridgeInfo | null;
	devices: DeviceInfo[];
	/** Schlüssel: `${deviceKey}:${action}` */
	pending: Record<string, PendingCommand>;
}

export interface CommandResult {
	ok: boolean;
	reason?: string;
}

export interface InviteResult extends CommandResult {
	code?: string;
	expiresS?: number;
}

export interface DeviceHistory {
	points: HistoryPoint[];
	fromS: number;
	toS: number;
	bucketS: number;
}

export const INITIAL_DEVICES_STATE: DevicesState = {
	gate: 'loading',
	loaded: false,
	error: null,
	now: 0,
	bridge: null,
	devices: [],
	pending: {},
};

export const CLIENT_KEY = 'growbuddy_device_client';
const POLL_MS = 3000;
const PENDING_TIMEOUT_MS = 25_000;

/**
 * Welcher Grow steht im Zelt der Bridge? Fest zugeordnet (bridge.growId, gilt für alle gekoppelten Geräte),
 * sonst implizit der einzige aktive Grow.
 */
export function linkedGrowId(s: DevicesState, activeGrowIds: string[]): string | null {
	if (!s.bridge) return null;
	if (s.bridge.growId) return activeGrowIds.includes(s.bridge.growId) ? s.bridge.growId : null;
	return activeGrowIds.length === 1 ? activeGrowIds[0] : null;
}

/** Aktuelle Sensorwerte des Lüfters (null, wenn nicht frisch) */
export function liveClimate(s: DevicesState): { temp: number; rh: number } | null {
	const fan = s.devices.find((d) => d.kind === 'fan');
	return fan?.online && fan.tempC !== null && fan.rh !== null ? { temp: fan.tempC, rh: fan.rh } : null;
}

export function pendingKey(deviceKey: string, action: DeviceAction): string {
	return `${deviceKey}:${action}`;
}

/** 32 Byte Zufall, base64url → 43 Zeichen. */
export function newClientToken(): string {
	const b = new Uint8Array(32);
	crypto.getRandomValues(b);
	return btoa(String.fromCharCode(...b))
		.replace(/\+/g, '-')
		.replace(/\//g, '_')
		.replace(/=+$/, '');
}

function readToken(): string | null {
	try {
		const v = localStorage.getItem(CLIENT_KEY);
		return v && v.length >= 32 ? v : null;
	} catch {
		return null;
	}
}

function writeToken(v: string | null): void {
	try {
		if (v) localStorage.setItem(CLIENT_KEY, v);
		else localStorage.removeItem(CLIENT_KEY);
	} catch {
		/* Speicher voll/gesperrt → Kopplung gilt nur bis zum Neustart */
	}
}

// Supabase erst laden, wenn die Geräte-Seite gebraucht wird (kein Cloud-Code im Rest der App).
let clientPromise: Promise<SupabaseClient> | null = null;
function cloud(): Promise<SupabaseClient> {
	clientPromise ??= import('@supabase/supabase-js').then(({ createClient }) =>
		createClient(import.meta.env.VITE_SUPABASE_URL, import.meta.env.VITE_SUPABASE_ANON_KEY, {
			auth: {
				persistSession: false,
				autoRefreshToken: false,
				detectSessionInUrl: false,
			},
		}),
	);
	return clientPromise;
}

/** Zeitlimit je Abfrage: friert Android die App im Hintergrund ein, kann ein laufender Request sonst ewig hängen. */
export const RPC_TIMEOUT_MS = 15_000;

async function rpc(fn: string, params: Record<string, unknown>): Promise<{ data: any; error: string | null }> {
	let timer: ReturnType<typeof setTimeout> | undefined;
	try {
		const sb = await cloud();
		const timeout = new Promise<never>((_, reject) => {
			timer = setTimeout(() => reject(new Error('timeout')), RPC_TIMEOUT_MS);
		});
		const { data, error } = await Promise.race([sb.rpc(fn, params), timeout]);
		return { data, error: error ? error.message : null };
	} catch (e) {
		return { data: null, error: e instanceof Error ? e.message : String(e) };
	} finally {
		clearTimeout(timer);
	}
}

function num(v: unknown): number | null {
	return typeof v === 'number' && Number.isFinite(v) ? v : null;
}

function parseAuto(v: any): AutoCfg | null {
	const n = (x: unknown) => (typeof x === 'number' && Number.isFinite(x) ? x : null);
	const t_min = n(v?.t_min),
		t_max = n(v?.t_max),
		rh_min = n(v?.rh_min),
		rh_max = n(v?.rh_max);
	return t_min !== null && t_max !== null && rh_min !== null && rh_max !== null ? { t_min, t_max, rh_min, rh_max } : null;
}

/** Gleiche Regeln wie Bridge/Datenbank: ganze Zahlen, im Bereich, Min mindestens 2 unter Max. */
export function validAuto(c: AutoCfg): boolean {
	const int = (x: number) => Number.isInteger(x);
	return (
		[c.t_min, c.t_max, c.rh_min, c.rh_max].every(int) &&
		c.t_min >= AUTO_LIMITS.t[0] &&
		c.t_max <= AUTO_LIMITS.t[1] &&
		c.t_min <= c.t_max - 2 &&
		c.rh_min >= AUTO_LIMITS.rh[0] &&
		c.rh_max <= AUTO_LIMITS.rh[1] &&
		c.rh_min <= c.rh_max - 2
	);
}

function mapDevice(raw: any, bridgeUp: boolean): DeviceInfo {
	const st = raw?.state ?? {};
	const kind: 'lamp' | 'fan' = raw?.kind === 'fan' ? 'fan' : 'lamp';
	return {
		key: String(raw?.device_key ?? ''),
		kind,
		model: String(st.model ?? raw?.name ?? ''),
		online: bridgeUp && st.online === true,
		linked: bridgeUp && st.linked === true,
		on: typeof st.on === 'boolean' ? st.on : null,
		level: num(st.level),
		mode: st.mode === 'auto' || st.mode === 'cmd' ? st.mode : null,
		firmware: typeof st.fw === 'string' ? st.fw : null,
		min: num(st.min) ?? (kind === 'fan' ? 25 : 10),
		max: num(st.max) ?? 100,
		caps: {
			power: st.caps?.power === true,
			level: st.caps?.level === true,
			auto: st.caps?.auto === true,
			vpd: st.caps?.vpd === true,
			timer: st.caps?.timer === true,
			ramp: st.caps?.ramp === true,
			fanreg: st.caps?.fanreg === true,
		},
		autoCfg: parseAuto(st.auto_cfg),
		vpdMin: num(st.vpd_min),
		vpdAuto: st.vpd_auto && typeof st.vpd_auto === 'object'
			? { on: st.vpd_auto.on === true, target: num(st.vpd_auto.target), end: num(st.vpd_auto.end), endT: num(st.vpd_auto.end_t), floor: num(st.vpd_auto.floor),
				ramp: st.vpd_auto.ramp && typeof st.vpd_auto.ramp === 'object'
					? Object.fromEntries((['seedling', 'veg', 'bloom'] as const).filter((k) => typeof st.vpd_auto.ramp[k] === 'number').map((k) => [k, st.vpd_auto.ramp[k] as number]))
					: null }
			: null,
		fanReg: st.fanreg && typeof st.fanreg === 'object' && typeof st.fanreg.min === 'number' && typeof st.fanreg.max === 'number'
			? { on: st.fanreg.on === true, min: st.fanreg.min, max: st.fanreg.max,
				reason: typeof st.fanreg.reason === 'string' ? st.fanreg.reason.slice(0, 80) : null,
				phase: typeof st.fanreg.phase === 'string' ? st.fanreg.phase : null,
				vpd: num(st.fanreg.vpd), score: num(st.fanreg.score), nextS: num(st.fanreg.next_s),
				best: st.fanreg.best && typeof st.fanreg.best.level === 'number' && typeof st.fanreg.best.vpd === 'number' && typeof st.fanreg.best.temp === 'number'
					? { level: st.fanreg.best.level, vpd: st.fanreg.best.vpd, temp: st.fanreg.best.temp,
						src: st.fanreg.best.src === 'measured' ? 'measured' : 'model', reach: num(st.fanreg.best.reach) } : null, checkedT: num(st.fanreg.checked_t),
				last: st.fanreg.last && typeof st.fanreg.last.t === 'number' && typeof st.fanreg.last.from === 'number' && typeof st.fanreg.last.to === 'number'
					? { t: st.fanreg.last.t, from: st.fanreg.last.from, to: st.fanreg.last.to, why: typeof st.fanreg.last.why === 'string' ? st.fanreg.last.why.slice(0, 80) : '' }
					: null }
			: null,
		vpdIssue: (st.vpd_issue?.kind === 'humid' || st.vpd_issue?.kind === 'dry') && typeof st.vpd_issue?.since === 'number' ? { kind: st.vpd_issue.kind, since: st.vpd_issue.since } : null,
		timerCfg: parseTimer(st.timer_cfg),
		rampCfg: parseRamp(st.ramp_cfg),
		rpm: num(st.rpm),
		tempC: num(st.temp_c),
		rh: num(st.rh),
		clockSkewS: num(st.clock_skew_s),
	};
}

/** Stundenverlauf-Cache (Zeitraum → Punkte), siehe hourly() */
const hourlyCache = new Map<string, { at: number; points: HistoryPoint[] }>();

function createDevicesStore() {
	const store = writable<DevicesState>(INITIAL_DEVICES_STATE);
	const { subscribe, update } = store;
	const resolvers = new Map<number, (r: CommandResult) => void>();
	const sending = new Map<string, Promise<void>>();
	let seq = 0;
	let token: string | null = null;
	let inFlight = false;
	let inFlightSince = 0;
	let pollSeq = 0;
	let watchers = 0;
	let timer: ReturnType<typeof setInterval> | null = null;

	function settle(s: number, result: CommandResult): void {
		resolvers.get(s)?.(result);
		resolvers.delete(s);
	}

	function setToken(v: string | null): void {
		token = v;
		writeToken(v);
		const prev = get(store);
		if (v) {
			store.set({ ...INITIAL_DEVICES_STATE, gate: 'ok' });
			return;
		}
		// Kein Zugriff mehr → nichts Altes anzeigen, offene Befehle beenden
		for (const p of Object.values(prev.pending)) settle(p.seq, { ok: false, reason: 'offline' });
		store.set({ ...INITIAL_DEVICES_STATE, gate: 'pair', loaded: true });
	}

	token = readToken();
	store.set({
		...INITIAL_DEVICES_STATE,
		gate: token ? 'ok' : 'pair',
		loaded: !token,
	});

	function apply(data: any): void {
		const now = num(data?.now) ?? Date.now() / 1000;
		const b = data?.bridge ?? null;
		let bridge: BridgeInfo | null = null;
		let devices: DeviceInfo[] = [];
		if (b) {
			const lastSeen = num(b.last_seen);
			const pauseUntil = num(b.pause_until);
			const online = bridgeOnline(lastSeen, now);
			bridge = {
				id: String(b.id),
				name: String(b.name ?? ''),
				growId: typeof b.grow_id === 'string' ? b.grow_id : null,
				lastSeen,
				online,
				pausedS: pauseUntil !== null && pauseUntil > now ? Math.ceil(pauseUntil - now) : 0,
				buffered: num(b.info?.buffered),
				ntfy: typeof b.info?.ntfy === 'string' && /^[A-Za-z0-9_-]{8,64}$/.test(b.info.ntfy) ? b.info.ntfy : null,
				outdoor: b.info?.outdoor && typeof b.info.outdoor === 'object'
					? { temp: num(b.info.outdoor.temp), rh: num(b.info.outdoor.rh), bat: num(b.info.outdoor.bat), ageS: num(b.info.outdoor.age_s) }
					: null,
				// Bridge offline → letzter Stand sagt nichts mehr
				alerts: online && Array.isArray(b.info?.alerts)
					? b.info.alerts
							.filter((a: any) => typeof a?.title === 'string')
							.slice(0, 6)
							.map((a: any) => ({ title: a.title.slice(0, 80), text: typeof a.text === 'string' ? a.text.slice(0, 200) : '' }))
					: [],
				airHint: online && num(b.info?.air_hint?.ah) !== null && num(b.info?.air_hint?.vpd) !== null && num(b.info?.air_hint?.target) !== null
					? { ah: b.info.air_hint.ah, vpd: b.info.air_hint.vpd, target: b.info.air_hint.target }
					: null,
			};
			devices = (Array.isArray(data.devices) ? data.devices : []).map((d: any) => mapDevice(d, online));
		}

		// Offene Befehle gegen die Rückmeldung der Bridge abgleichen
		const cmds = new Map<string, any>((Array.isArray(data?.commands) ? data.commands : []).map((c: any) => [String(c.id), c]));
		const before = get(store).pending;
		const done: Array<[string, PendingCommand, CommandResult]> = [];
		for (const [key, p] of Object.entries(before)) {
			const c = p.id ? cmds.get(p.id) : undefined;
			if (c?.status === 'done') done.push([key, p, { ok: true }]);
			else if (c?.status === 'failed') done.push([key, p, { ok: false, reason: String(c.error ?? 'failed') }]);
			else if (Date.now() - p.since > PENDING_TIMEOUT_MS) done.push([key, p, { ok: false, reason: 'timeout' }]);
		}
		update((s) => {
			const pending = { ...s.pending };
			for (const [key, p] of done) if (pending[key]?.seq === p.seq) delete pending[key];
			return { ...s, loaded: true, error: null, now, bridge, devices, pending };
		});
		for (const [, p, result] of done) settle(p.seq, result);
	}

	/** Server kennt das Token nicht mehr (auf anderem Gerät entkoppelt) → neu koppeln. */
	function lost(error: string | null): boolean {
		if (error && /unknown client|invalid client/.test(error)) {
			setToken(null);
			return true;
		}
		return false;
	}

	async function refresh(): Promise<void> {
		const t = token;
		// Hängender Abruf (z. B. App war eingefroren) blockiert höchstens kurz, danach neu versuchen
		if (!t || (inFlight && Date.now() - inFlightSince < RPC_TIMEOUT_MS + 5_000)) return;
		inFlight = true;
		inFlightSince = Date.now();
		const seq = ++pollSeq;
		try {
			const { data, error } = await rpc('client_poll', {
				p_client: t,
				p_watch: true,
			});
			if (token !== t) return; // inzwischen entkoppelt
			if (lost(error)) return;
			if (error) update((s) => ({ ...s, loaded: true, error }));
			else apply(data);
		} finally {
			if (seq === pollSeq) inFlight = false; // ein später zurückkommender alter Abruf gibt nicht den neuen frei
		}
	}

	async function call(fn: string, params: Record<string, unknown>): Promise<CommandResult> {
		if (!token) return { ok: false, reason: 'offline' };
		const { error } = await rpc(fn, { p_client: token, ...params });
		if (lost(error)) return { ok: false, reason: 'offline' };
		if (error) return { ok: false, reason: error };
		await refresh();
		return { ok: true };
	}

	/** Befehl einreihen. Löst erst auf, wenn die Bridge bestätigt/ablehnt (oder nach 25 s). Neuer Befehl gleicher Art löst den alten ab. */
	async function enqueue(
		deviceKey: string,
		action: DeviceAction,
		value: number,
		fn: string,
		params: Record<string, unknown>,
	): Promise<CommandResult> {
		const s = get(store);

		if (s.gate !== 'ok' || !s.bridge || !token) return { ok: false, reason: 'offline' };
		const key = pendingKey(deviceKey, action);
		const prev = s.pending[key];
		if (prev) settle(prev.seq, { ok: false, reason: 'superseded' });
		const mySeq = ++seq;
		const result = new Promise<CommandResult>((resolve) => resolvers.set(mySeq, resolve));
		update((st) => ({
			...st,
			pending: {
				...st.pending,
				[key]: { seq: mySeq, id: null, value, since: Date.now() },
			},
		}));

		const fail = (reason: string) => {
			update((st) => {
				if (st.pending[key]?.seq !== mySeq) return st;
				const pending = { ...st.pending };
				delete pending[key];
				return { ...st, pending };
			});
			settle(mySeq, { ok: false, reason });
		};
		// Je Gerät/Aktion immer nur ein Aufruf gleichzeitig, sonst können sich schnelle Reglerwerte
		// im Netz überholen. Wer in der Warteschlange schon abgelöst wurde, sendet gar nicht erst.
		const t = token;
		const turn = (sending.get(key) ?? Promise.resolve()).then(async () => {
			if (get(store).pending[key]?.seq !== mySeq) return;
			const { data, error } = await rpc(fn, { p_client: t, ...params });
			if (error) {
				if (!lost(error)) fail(error);
				return;
			}
			update((st) =>
				st.pending[key]?.seq === mySeq
					? {
							...st,
							pending: {
								...st.pending,
								[key]: { ...st.pending[key], id: String(data) },
							},
						}
					: st,
			);
			void refresh();
		});
		sending.set(key, turn);
		return result;
	}

	function onVisible(): void {
		if (document.visibilityState !== 'hidden') void refresh();
	}

	return {
		subscribe,
		refresh,

		/** Abruf alle 3 s, solange die Seite offen und sichtbar ist. Rückgabe: Stop-Funktion. */
		start(): () => void {
			watchers++;
			if (watchers === 1 && typeof document !== 'undefined') {
				void refresh();
				timer = setInterval(onVisible, POLL_MS);
				document.addEventListener('visibilitychange', onVisible);
			}
			let stopped = false;
			return () => {
				if (stopped) return;
				stopped = true;
				watchers--;
				if (watchers === 0 && typeof document !== 'undefined') {
					if (timer) clearInterval(timer);
					timer = null;
					document.removeEventListener('visibilitychange', onVisible);
				}
			};
		},

		/** Dieses Gerät per Kopplungscode (vom Pi oder von einem gekoppelten Gerät) anmelden. */
		async claim(code: string): Promise<CommandResult> {
			const t = newClientToken();
			const { error } = await rpc('client_pair', {
				p_pair_code: code,
				p_client: t,
			});
			if (error) return { ok: false, reason: error };
			setToken(t);
			await refresh();
			return { ok: true };
		},

		/** Code für ein weiteres Gerät (z. B. Browser am PC) erzeugen, 15 min gültig. */
		async invite(): Promise<InviteResult> {
			if (!token) return { ok: false, reason: 'offline' };
			const { data, error } = await rpc('client_invite', { p_client: token });
			if (lost(error)) return { ok: false, reason: 'offline' };
			if (error || typeof data?.pair_code !== 'string') return { ok: false, reason: error ?? 'failed' };
			return {
				ok: true,
				code: data.pair_code,
				expiresS: num(data.expires_s) ?? 900,
			};
		},

		/**
		 * Befehl einreihen. Das Promise löst erst auf, wenn die Bridge ihn bestätigt oder abgelehnt hat
		 * (oder nach 25 s ohne Antwort). Ein neuer Befehl gleicher Art löst den alten ab ("superseded").
		 */
		send(deviceKey: string, action: 'power' | 'level', value: number): Promise<CommandResult> {
			return enqueue(deviceKey, action, value, 'client_command', {
				p_device_key: deviceKey,
				p_action: action,
				p_value: Math.round(value),
			});
		},

		/** Automatik-Grenzen des Lüfters setzen (wartet wie send() auf die Bestätigung der Bridge). */
		sendAuto(deviceKey: string, cfg: AutoCfg): Promise<CommandResult> {
			if (!validAuto(cfg)) return Promise.resolve({ ok: false, reason: 'invalid limits' });
			return enqueue(deviceKey, 'auto', cfg.rh_max, 'client_auto', {
				p_device_key: deviceKey,
				p_t_min: cfg.t_min,
				p_t_max: cfg.t_max,
				p_rh_min: cfg.rh_min,
				p_rh_max: cfg.rh_max,
			});
		},

		/** Grow-Kurzinfo fürs Pi-Display (letztes Gießen + EC-Verlauf, keine Fotos/Notizen); null löscht sie. */
		async sendGrowCard(card: object | null): Promise<CommandResult> {
			if (!token) return { ok: false, reason: 'offline' };
			const { error } = await rpc('client_grow_card', { p_client: token, p_card: card });
			return error ? { ok: false, reason: error } : { ok: true };
		},

		/** VPD-Steuerung: Ziel-Minimum in kPa, null = aus. Die Bridge führt dann rF-Max laufend nach. */
		sendVpd(deviceKey: string, vpdMin: number | null): Promise<CommandResult> {
			if (vpdMin !== null && !(vpdMin >= VPD_LIMITS[0] && vpdMin <= VPD_LIMITS[1])) {
				return Promise.resolve({ ok: false, reason: 'invalid limits' });
			}
			return enqueue(deviceKey, 'vpd', vpdMin ?? 0, 'client_vpd', {
				p_device_key: deviceKey,
				p_vpd_min: vpdMin === null ? null : Math.round(vpdMin * 100) / 100,
			});
		},

		/** Lüfterregelung des Pi (Sweet-Spot-Suche zwischen min und max) an/aus. Braucht SQL v1.7.12. */
		sendFanreg(deviceKey: string, on: boolean, min: number, max: number): Promise<CommandResult> {
			if (!(min >= 25 && max <= 100 && min <= max - 5)) return Promise.resolve({ ok: false, reason: 'invalid limits' });
			return enqueue(deviceKey, 'fanreg', on ? 1 : 0, 'client_fanreg', { p_device_key: deviceKey, p_on: on, p_min: min, p_max: max });
		},

		/** Lampen-Zeitschaltung: Start in Ortszeit ("HH:MM"), Lichtdauer in Minuten. */
		sendRamp(deviceKey: string, cfg: RampCfg): Promise<CommandResult> {
			if (!validRamp(cfg)) return Promise.resolve({ ok: false, reason: 'invalid limits' });
			return enqueue(deviceKey, 'ramp', cfg.level, 'client_ramp', {
				p_device_key: deviceKey,
				p_rise: cfg.rise,
				p_set: cfg.set,
				p_level: cfg.level,
			});
		},

		sendTimer(deviceKey: string, cfg: TimerCfg): Promise<CommandResult> {
			if (!validTimer(cfg)) return Promise.resolve({ ok: false, reason: 'invalid limits' });
			return enqueue(deviceKey, 'timer', cfg.minutes, 'client_timer', {
				p_device_key: deviceKey,
				p_start: cfg.start,
				p_minutes: cfg.minutes,
			});
		},

		/** Verlauf für einen beliebigen Zeitraum (z. B. ganze Grow-Dauer), höchstens ~480 Punkte. */
		async historyBetween(fromS: number, toS: number): Promise<DeviceHistory | null> {
			if (get(store).gate !== 'ok' || !token || toS <= fromS) return null;
			const bucketS = Math.max(300, Math.ceil((toS - fromS) / 480 / 300) * 300);
			const from = Math.floor(fromS / bucketS) * bucketS;
			const to = Math.ceil(toS / bucketS) * bucketS;
			const { data, error } = await rpc('client_history', {
				p_client: token,
				p_from: new Date(from * 1000).toISOString(),
				p_to: new Date(to * 1000).toISOString(),
				p_bucket_s: bucketS,
			});
			if (error || !Array.isArray(data)) return null;
			return { points: data as HistoryPoint[], fromS: from, toS: to, bucketS };
		},

		/**
		 * Stundenraster über beliebig lange Zeiträume (für Tageswerte), in Stücken à 20 Tage.
		 * Ergebnis wird je Zeitraum ~10 min zwischengespeichert. null bei Fehler/ohne Kopplung.
		 */
		async hourly(fromS: number, toS: number): Promise<HistoryPoint[] | null> {
			if (get(store).gate !== 'ok' || !token || toS <= fromS) return null;
			const H = 3600, CHUNK = 480 * H;
			const from = Math.floor(fromS / H) * H;
			const to = Math.ceil(toS / H) * H;
			const key = `${from}-${to}`;
			const hit = hourlyCache.get(key);
			if (hit && Date.now() - hit.at < 600_000) return hit.points;
			const points: HistoryPoint[] = [];
			for (let a = from; a < to; a += CHUNK) {
				const b = Math.min(to, a + CHUNK);
				const { data, error } = await rpc('client_history', {
					p_client: token,
					p_from: new Date(a * 1000).toISOString(),
					p_to: new Date(b * 1000).toISOString(),
					p_bucket_s: H,
				});
				if (error || !Array.isArray(data)) return null;
				points.push(...(data as HistoryPoint[]));
			}
			hourlyCache.set(key, { at: Date.now(), points });
			return points;
		},

		/** Verlauf, serverseitig auf das Raster des Zeitraums verdichtet. */
		async history(range: HistoryRange): Promise<DeviceHistory | null> {
			const s = get(store);
			if (s.gate !== 'ok' || !s.bridge || !token) return null;
			const w = historyWindow(s.now || Date.now() / 1000, range);
			const { data, error } = await rpc('client_history', {
				p_client: token,
				p_from: new Date(w.fromS * 1000).toISOString(),
				p_to: new Date(w.toS * 1000).toISOString(),
				p_bucket_s: w.bucketS,
			});
			if (error || !Array.isArray(data)) return null;
			return { points: data as HistoryPoint[], ...w };
		},

		/** Bluetooth für N Minuten freigeben (0 = fortsetzen). */
		pause(minutes: number): Promise<CommandResult> {
			return call('client_pause', { p_minutes: minutes });
		},

		assignGrow(growId: string | null): Promise<CommandResult> {
			return call('client_assign_grow', { p_grow: growId });
		},

		/** Dieses Gerät abmelden. War es das letzte, löscht der Server Bridge-Daten + Verlauf. */
		async unpair(): Promise<CommandResult> {
			if (!token) return { ok: false, reason: 'offline' };
			const { error } = await rpc('client_unpair', { p_client: token });
			if (error && !/unknown client|invalid client/.test(error)) return { ok: false, reason: error };
			setToken(null);
			return { ok: true };
		},
	};
}

export const devicesStore = createDevicesStore();
