<script lang="ts">
	/**
	 * Geräte (v1.6.0) — Lampe + Abluft über die Raspberry-Pi-Bridge.
	 * Die App spricht kein Bluetooth: Status, Befehle und Verlauf laufen über Supabase,
	 * gekoppelt per Geräte-Token (kein Konto). Alles andere in der App bleibt lokal.
	 * Freigegeben ist nur, was die Bridge für das Modell als sicher meldet (caps).
	 */
	import { onMount } from 'svelte';
	import { t } from '$lib/i18n';
	import { AUTO_LIMITS, devicesStore, INITIAL_DEVICES_STATE, pendingKey, timerEnd, VPD_LIMITS } from '$lib/stores/devices';
	import type { AutoCfg, DeviceInfo, DevicesState, RampCfg, TimerCfg } from '$lib/stores/devices';
	import { growStore, activeGrows } from '$lib/stores/grow';
	import type { Grow, GrowState } from '$lib/stores/grow';
	import { toastStore } from '$lib/stores/toast';
	import { roomVPD } from '$lib/data/science';
	import { classifyValue, targetFor } from '$lib/utils/phase-targets';
	import type { MetricKey } from '$lib/utils/phase-targets';
	import { currentPhasePosition } from '$lib/utils/phase';
	import { hapticLight, hapticSuccess, hapticError } from '$lib/utils/haptic';
	import { formatPairCode, normalizePairCode, vpdCeiling } from '$lib/utils/devices';
	import Skeleton from '$lib/components/Skeleton.svelte';
	import ClimateChart from '$lib/components/ClimateChart.svelte';
	import { followEnabled, followTarget, setFollowEnabled } from '$lib/utils/vpd-follow';

	type Tr = (key: string, params?: Record<string, string | number>) => string;

	let tr = $state<Tr>((k) => k);
	let dev = $state<DevicesState>(INITIAL_DEVICES_STATE);
	let grows = $state<GrowState>({ grows: [], checkins: [] });
	let active = $state<Grow[]>([]);

	onMount(() => {
		const subs = [
			t.subscribe((v) => (tr = v)),
			devicesStore.subscribe((v) => (dev = v)),
			growStore.subscribe((v) => (grows = v)),
			activeGrows.subscribe((v) => (active = v)),
			devicesStore.start(),
		];
		return () => subs.forEach((u) => u());
	});

	let lamp = $derived(dev.devices.find((d) => d.kind === 'lamp') ?? null);
	let fan = $derived(dev.devices.find((d) => d.kind === 'fan') ?? null);

	// ─── Klima + Zielwerte ───────────────────────────────────────────────
	// Zielwerte kommen aus der Phase des zugeordneten Grows (bei genau einem aktiven Grow implizit).
	let grow = $derived(
		(dev.bridge?.growId ? active.find((g) => g.id === dev.bridge?.growId) : null) ?? (active.length === 1 ? active[0] : null),
	);
	let phase = $derived(grow ? currentPhasePosition(grow, grows.checkins).phase : null);
	let tempC = $derived(fan?.online ? fan.tempC : null);
	let rh = $derived(fan?.online ? fan.rh : null);
	let vpd = $derived(tempC !== null && rh !== null ? roomVPD(tempC, rh, lamp?.online ? lamp.on : null) : null);
	// Bei ausgeschaltetem Licht gelten die Tag-Zielwerte nicht → dann gar nicht bewerten.
	let lightsOff = $derived(lamp?.online === true && lamp.on === false);
	let vpdTarget = $derived(phase ? targetFor('vpd', phase) : null);
	let ratingHint = $derived.by(() => {
		if (!phase) return '';
		if (lightsOff) return tr('devices.no_rating_night');
		if (!vpdTarget) return tr('devices.no_rating_phase', { phase });
		return tr('devices.target', { min: vpdTarget.min, max: vpdTarget.max, phase });
	});

	function tone(metric: MetricKey, value: number | null): string {
		const c = value !== null && phase && !lightsOff ? classifyValue(metric, phase, value) : null;
		return c === 'in' ? 'text-gb-green' : c === 'low' ? 'text-gb-info' : c === 'high' ? 'text-gb-danger' : 'text-gb-text';
	}

	// ─── Steuerung ───────────────────────────────────────────────────────
	let drag = $state<Record<string, number>>({});

	function shownLevel(d: DeviceInfo): number {
		return drag[d.key] ?? dev.pending[pendingKey(d.key, 'level')]?.value ?? d.level ?? d.min;
	}

	function canControl(d: DeviceInfo): boolean {
		return d.online && d.linked && d.caps.level && !dev.error && dev.bridge?.online === true && dev.bridge.pausedS === 0;
	}

	const REASONS: Record<string, string> = {
		offline: 'devices.reason_offline',
		timeout: 'devices.reason_timeout',
		paused: 'devices.reason_paused',
		'no confirmation': 'devices.reason_noconfirm',
		'rate limit': 'devices.reason_rate',
		unsupported: 'devices.reason_unsupported',
		invalid: 'devices.reason_invalid',
		'invalid limits': 'devices.reason_invalid',
	};

	async function commitLevel(d: DeviceInfo, value: number) {
		const rest = { ...drag };
		delete rest[d.key];
		drag = rest;
		hapticLight();
		const res = await devicesStore.send(d.key, 'level', value);
		if (res.ok) {
			hapticSuccess();
		} else if (res.reason !== 'superseded') {
			hapticError();
			const key = res.reason ? REASONS[res.reason] : undefined;
			toastStore.warning(tr('devices.cmd_failed', { reason: key ? tr(key) : (res.reason ?? '?') }));
		}
	}

	// ─── Lüfter-Automatik ────────────────────────────────────────────────
	let autoDraft = $state<AutoCfg | null>(null);

	function sameAuto(a: AutoCfg, b: AutoCfg): boolean {
		return a.t_min === b.t_min && a.t_max === b.t_max && a.rh_min === b.rh_min && a.rh_max === b.rh_max;
	}

	function canAuto(d: DeviceInfo): boolean {
		return d.online && d.linked && d.caps.auto && !dev.error && dev.bridge?.online === true && dev.bridge.pausedS === 0;
	}

	async function toggleFanreg(d: DeviceInfo) {
		const fr = d.fanReg;
		if (!fr) return;
		hapticLight();
		const res = await devicesStore.sendFanreg(d.key, !fr.on, fr.min, fr.max);
		if (res.ok) {
			hapticSuccess();
			toastStore.success(tr(fr.on ? 'devices.fanreg_off_ok' : 'devices.fanreg_on_ok'));
		} else if (res.reason !== 'superseded') {
			hapticError();
			const key = res.reason ? REASONS[res.reason] : undefined;
			toastStore.warning(tr('devices.cmd_failed', { reason: key ? tr(key) : (res.reason ?? '?') }));
		}
	}

	// Grenzen der Lüfterregelung (leiser/stärker) – gelten sofort, die Regelung sucht darin neu
	let fanDraft = $state<{ min: number; max: number } | null>(null);

	async function saveFanLimits(d: DeviceInfo) {
		if (!fanDraft || !d.fanReg) return;
		hapticLight();
		const { min, max } = fanDraft;
		const res = await devicesStore.sendFanreg(d.key, d.fanReg.on, min, max);
		if (res.ok) {
			fanDraft = null;
			hapticSuccess();
			toastStore.success(tr('devices.fanreg_limits_ok', { min, max }));
		} else if (res.reason !== 'superseded') {
			hapticError();
			const key = res.reason ? REASONS[res.reason] : undefined;
			toastStore.warning(tr('devices.cmd_failed', { reason: key ? tr(key) : (res.reason ?? '?') }));
		}
	}

	async function saveAuto(d: DeviceInfo) {
		if (!autoDraft) return;
		hapticLight();
		const res = await devicesStore.sendAuto(d.key, autoDraft);
		if (res.ok) {
			autoDraft = null;
			hapticSuccess();
			toastStore.success(tr('devices.auto_ok'));
		} else if (res.reason !== 'superseded') {
			hapticError();
			const key = res.reason ? REASONS[res.reason] : undefined;
			toastStore.warning(tr('devices.cmd_failed', { reason: key ? tr(key) : (res.reason ?? '?') }));
		}
	}

	// ─── VPD-Steuerung ───────────────────────────────────────────────────
	/** undefined = unverändert, null = aus, Zahl = Ziel-Minimum */
	let vpdDraft = $state<number | null | undefined>(undefined);
	let follow = $state(followEnabled());

	async function saveVpd(d: DeviceInfo) {
		if (vpdDraft === undefined) return;
		hapticLight();
		const res = await devicesStore.sendVpd(d.key, vpdDraft);
		if (res.ok) {
			vpdDraft = undefined;
			hapticSuccess();
			toastStore.success(tr('devices.vpd_ok'));
		} else if (res.reason !== 'superseded') {
			hapticError();
			const key = res.reason ? REASONS[res.reason] : undefined;
			toastStore.warning(tr('devices.cmd_failed', { reason: key ? tr(key) : (res.reason ?? '?') }));
		}
	}

	// ─── Sonnenauf-/-untergang ───────────────────────────────────────────
	let rampDraft = $state<RampCfg | null>(null);

	async function saveRamp(d: DeviceInfo) {
		if (!rampDraft) return;
		hapticLight();
		const res = await devicesStore.sendRamp(d.key, rampDraft);
		if (res.ok) {
			rampDraft = null;
			hapticSuccess();
			toastStore.success(tr('devices.ramp_ok'));
		} else if (res.reason !== 'superseded') {
			hapticError();
			const key = res.reason ? REASONS[res.reason] : undefined;
			toastStore.warning(tr('devices.cmd_failed', { reason: key ? tr(key) : (res.reason ?? '?') }));
		}
	}

	// ─── Lampen-Zeitschaltung ────────────────────────────────────────────
	let timerDraft = $state<TimerCfg | null>(null);
	const LIGHT_OPTIONS = [720, 840, 960, 1080, 1140, 1200, 1260, 1320, 1440];

	function fmtHours(min: number): string {
		return `${min / 60}`.replace('.', ',') + ' h';
	}

	function canTimer(d: DeviceInfo): boolean {
		return d.online && d.linked && d.caps.timer && !dev.error && dev.bridge?.online === true && dev.bridge.pausedS === 0;
	}

	async function saveTimer(d: DeviceInfo) {
		if (!timerDraft) return;
		hapticLight();
		const res = await devicesStore.sendTimer(d.key, timerDraft);
		if (res.ok) {
			timerDraft = null;
			hapticSuccess();
			toastStore.success(tr('devices.timer_ok'));
		} else if (res.reason !== 'superseded') {
			hapticError();
			const key = res.reason ? REASONS[res.reason] : undefined;
			toastStore.warning(tr('devices.cmd_failed', { reason: key ? tr(key) : (res.reason ?? '?') }));
		}
	}

	// ─── Kopplung ────────────────────────────────────────────────────────
	let code = $state('');
	let pairing = $state(false);
	let pairMsg = $state<string | null>(null);

	async function pair() {
		const c = normalizePairCode(code);
		if (c.length !== 8 || pairing) return;
		pairing = true;
		pairMsg = null;
		const res = await devicesStore.claim(c);
		pairing = false;
		if (res.ok) {
			code = '';
			hapticSuccess();
			toastStore.success(tr('devices.pair_ok'));
		} else {
			hapticError();
			pairMsg = tr(res.reason === 'invalid code' ? 'devices.pair_bad' : 'devices.cloud_error');
		}
	}

	// ─── Bridge ──────────────────────────────────────────────────────────
	let confirmUnpair = $state(false);
	let busy = $state(false);

	async function run(action: () => Promise<{ ok: boolean }>) {
		if (busy) return;
		busy = true;
		hapticLight();
		const res = await action();
		busy = false;
		if (!res.ok) toastStore.warning(tr('devices.cloud_error'));
	}

	let invite = $state<{ code: string; until: number } | null>(null);

	async function makeInvite() {
		if (busy) return;
		busy = true;
		hapticLight();
		const res = await devicesStore.invite();
		busy = false;
		if (res.ok && res.code) invite = { code: res.code, until: (dev.now || Date.now() / 1000) + (res.expiresS ?? 900) };
		else toastStore.warning(tr('devices.cloud_error'));
	}

	function clock(s: number): string {
		return new Date(s * 1000).toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' });
	}

	function day(s: number): string {
		return new Date(s * 1000).toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit' });
	}

	function lastSeenText(s: number): string {
		return dev.now - s > 86400 ? `${day(s)} ${clock(s)}` : clock(s);
	}
</script>

{#snippet deviceCard(d: DeviceInfo)}
	{@const pending = !!dev.pending[pendingKey(d.key, 'level')]}
	<div class="bg-gb-surface rounded-xl p-4 space-y-3 {d.online ? '' : 'opacity-60'}">
		<div class="flex items-center justify-between gap-2">
			<div class="min-w-0">
				<p class="font-semibold">{d.kind === 'lamp' ? '💡' : '🌀'} {tr(d.kind === 'lamp' ? 'devices.lamp' : 'devices.fan')}</p>
				<p class="text-xs text-gb-text-muted truncate">{d.model}{d.firmware ? ` · v${d.firmware}` : ''}</p>
			</div>
			{#if d.online && d.on !== null}
				<span class="text-xs px-2 py-1 rounded-full font-semibold shrink-0 {d.on ? 'bg-gb-green/15 text-gb-green' : 'bg-gb-surface-2 text-gb-text-muted'}">
					{#if d.kind === 'lamp'}{tr(d.on ? 'devices.on' : 'devices.off')}{:else}{tr(d.on ? 'devices.fan_running' : 'devices.fan_idle')}{/if}
				</span>
			{/if}
		</div>

		{#if !d.online}
			<p class="text-sm text-gb-text-muted">{tr('devices.dev_offline')}</p>
		{:else}
			<div>
				<div class="flex justify-between text-sm mb-2">
					<span class="text-gb-text-muted">{tr(d.kind === 'lamp' ? 'devices.brightness' : 'devices.fan_speed')}</span>
					<span class="font-medium">
						{shownLevel(d)}%{#if pending}<span class="text-xs text-gb-text-muted font-normal"> · {tr('devices.pending')}</span>{/if}
					</span>
				</div>
				{#if d.caps.level}
					<input type="range" min={d.min} max={d.max} step="1" value={shownLevel(d)}
						disabled={!canControl(d)}
						aria-label={tr(d.kind === 'lamp' ? 'devices.brightness' : 'devices.fan_speed')}
						oninput={(e) => (drag = { ...drag, [d.key]: Number(e.currentTarget.value) })}
						onchange={(e) => commitLevel(d, Number(e.currentTarget.value))}
						class="w-full accent-gb-green disabled:opacity-50" style="min-height:44px" />
				{:else}
					<div class="h-2 rounded-full bg-gb-surface-2 overflow-hidden">
						<div class="h-full bg-gb-green/60" style="width: {d.level ?? 0}%"></div>
					</div>
				{/if}
			</div>

			{#if d.kind === 'fan' && d.rpm !== null}
				<p class="text-xs text-gb-text-muted">{tr('devices.rpm', { rpm: d.rpm })}</p>
			{/if}
			{#if d.kind === 'fan' && d.fanReg && d.caps.fanreg}
				{@const fr = d.fanReg}
				{@const frPending = !!dev.pending[pendingKey(d.key, 'fanreg')]}
				{@const lim = fanDraft ?? { min: fr.min, max: fr.max }}
				<div class="rounded-lg bg-gb-surface-2 p-3 space-y-1">
					<div class="flex items-center justify-between gap-2">
						<p class="text-sm font-medium">🌀 {tr('devices.fanreg_title', { min: fr.min, max: fr.max })}</p>
						<button type="button" role="switch" aria-checked={fr.on} aria-label={tr('devices.fanreg_title', { min: fr.min, max: fr.max })}
							disabled={!canAuto(d) || frPending} onclick={() => toggleFanreg(d)}
							class="relative w-12 h-7 rounded-full transition-colors disabled:opacity-50 shrink-0 {fr.on ? 'bg-gb-green' : 'bg-gb-surface'}">
							<span class="absolute top-1 w-5 h-5 rounded-full bg-white transition-all {fr.on ? 'left-6' : 'left-1'}"></span>
						</button>
					</div>
					{#if fr.on}
						<p class="text-xs text-gb-text-muted">{tr(`devices.fanreg_phase_${fr.phase ?? 'start'}`)}{fr.reason ? ` · ${fr.reason}` : ''}</p>
						<p class="text-xs text-gb-text-muted">
							{#if fr.vpd !== null}VPD {fr.vpd.toFixed(2)} kPa{#if d.vpdMin !== null} · {tr('devices.fanreg_target', { t: d.vpdMin.toFixed(2) })}{/if}{/if}{#if fr.nextS !== null && fr.nextS > 0} · {tr('devices.fanreg_next', { min: Math.max(1, Math.round(fr.nextS / 60)) })}{/if}
						</p>
						{#if fr.last}
							<p class="text-xs text-gb-text-muted">{tr('devices.fanreg_last', { time: new Date(fr.last.t * 1000).toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' }), from: fr.last.from, to: fr.last.to, why: fr.last.why })}</p>
						{/if}
						{#if fr.best}
							<p class="text-xs {d.vpdMin !== null && fr.best.vpd < d.vpdMin - 0.05 ? 'text-gb-warning' : 'text-gb-text-muted'}">{tr(fr.best.src === 'measured' ? 'devices.fanreg_best_measured' : 'devices.fanreg_best', { level: fr.best.level, v: fr.best.vpd.toFixed(2), t: fr.best.temp.toFixed(1) })}{#if d.vpdMin !== null && fr.best.vpd < d.vpdMin - 0.05} – {tr('devices.fanreg_unreachable')}{/if}</p>
						{/if}
						<p class="text-[11px] text-gb-text-muted">{tr('devices.fanreg_hint')}</p>
					{:else}
						<p class="text-xs text-gb-text-muted">{tr('devices.fanreg_switch_hint', { min: fr.min, max: fr.max })}</p>
					{/if}
					{#each [{ k: 'max', label: 'devices.fanreg_max', lo: lim.min + 5, hi: 100 }, { k: 'min', label: 'devices.fanreg_min', lo: 25, hi: lim.max - 5 }] as row}
						{@const v = lim[row.k as 'min' | 'max']}
						<div class="flex items-center justify-between gap-2 pt-1">
							<span class="text-sm">{tr(row.label)}</span>
							<div class="flex items-center gap-2">
								<button type="button" aria-label="{tr(row.label)} −" disabled={!canAuto(d) || frPending || v <= row.lo}
									onclick={() => (fanDraft = { ...lim, [row.k]: Math.max(row.lo, v - 5) })}
									class="w-11 h-11 rounded-lg bg-gb-surface text-lg font-semibold disabled:opacity-40">−</button>
								<span class="w-16 text-center font-semibold tabular-nums">{v} %</span>
								<button type="button" aria-label="{tr(row.label)} +" disabled={!canAuto(d) || frPending || v >= row.hi}
									onclick={() => (fanDraft = { ...lim, [row.k]: Math.min(row.hi, v + 5) })}
									class="w-11 h-11 rounded-lg bg-gb-surface text-lg font-semibold disabled:opacity-40">+</button>
							</div>
						</div>
					{/each}
					{#if fanDraft && (fanDraft.min !== fr.min || fanDraft.max !== fr.max)}
						<div class="flex gap-2 pt-1">
							<button type="button" onclick={() => (fanDraft = null)} disabled={frPending}
								class="flex-1 bg-gb-bg border border-gb-border rounded-xl text-sm" style="min-height:44px">{tr('general.cancel')}</button>
							<button type="button" onclick={() => saveFanLimits(d)} disabled={frPending || !canAuto(d)}
								class="flex-1 bg-gb-green text-gb-bg font-semibold rounded-xl text-sm disabled:opacity-50" style="min-height:44px">
								{frPending ? tr('devices.pending') : tr('devices.fanreg_limits_save')}
							</button>
						</div>
					{/if}
				</div>
			{/if}
			{#if d.kind === 'fan' && d.vpdIssue}
				{@const ceil = d.vpdIssue.kind === 'humid' ? vpdCeiling(d.fanReg, d.vpdMin) : null}
				<p class="text-sm bg-gb-warning/10 border border-gb-warning/30 text-gb-warning rounded-lg p-3">
					⚠️ {ceil ? tr('tent.vpd_humid_reach', { reach: ceil.reach.toFixed(2), level: ceil.level, target: (d.vpdMin ?? 0).toFixed(2) })
						: tr(d.vpdIssue.kind === 'humid' ? 'tent.vpd_humid' : 'tent.vpd_dry', { since: `${Math.max(1, Math.round((dev.now - d.vpdIssue.since) / 60))} min` })}
				</p>
			{/if}

			{#if d.kind === 'fan' && d.caps.auto && d.autoCfg}
				{@const cfg = autoDraft ?? d.autoCfg}
				{@const autoPending = !!dev.pending[pendingKey(d.key, 'auto')]}
				<div class="border-t border-gb-border pt-3 space-y-2">
					<p class="font-medium text-sm">{tr('devices.auto_title')}</p>
					<p class="text-xs text-gb-text-muted">{tr('devices.auto_hint')}</p>
					{#if d.fanReg?.on}
						<p class="text-xs text-gb-text-muted">{tr('devices.fanreg_auto_note')}</p>
					{:else}
					{#each [{ k: 'rh_max', label: 'devices.auto_rh_max', unit: '%', lo: Math.max(AUTO_LIMITS.rh[0] + 2, cfg.rh_min + 2), hi: AUTO_LIMITS.rh[1], byVpd: d.vpdMin !== null }, { k: 't_max', label: 'devices.auto_t_max', unit: '°C', lo: Math.max(AUTO_LIMITS.t[0] + 2, cfg.t_min + 2), hi: AUTO_LIMITS.t[1], byVpd: false }] as row}
						{@const v = cfg[row.k as 'rh_max' | 't_max']}
						<div class="flex items-center justify-between gap-2">
							<span class="text-sm">{tr(row.label)}{#if row.byVpd}<span class="block text-xs text-gb-text-muted">{tr('devices.vpd_controls')}</span>{/if}</span>
							<div class="flex items-center gap-2">
								<button type="button" aria-label="−" disabled={!canAuto(d) || row.byVpd || v <= row.lo}
									onclick={() => (autoDraft = { ...cfg, [row.k]: v - 1 })}
									class="w-11 h-11 rounded-lg bg-gb-surface-2 text-lg font-semibold disabled:opacity-40">−</button>
								<span class="w-16 text-center font-semibold tabular-nums">{v} {row.unit}</span>
								<button type="button" aria-label="+" disabled={!canAuto(d) || row.byVpd || v >= row.hi}
									onclick={() => (autoDraft = { ...cfg, [row.k]: v + 1 })}
									class="w-11 h-11 rounded-lg bg-gb-surface-2 text-lg font-semibold disabled:opacity-40">+</button>
							</div>
						</div>
					{/each}
					{/if}
					{#if autoDraft && !sameAuto(autoDraft, d.autoCfg)}
						<div class="flex gap-2 pt-1">
							<button type="button" onclick={() => (autoDraft = null)} disabled={autoPending}
								class="flex-1 bg-gb-bg border border-gb-border rounded-xl text-sm" style="min-height:44px">{tr('general.cancel')}</button>
							<button type="button" onclick={() => saveAuto(d)} disabled={autoPending || !canAuto(d)}
								class="flex-1 bg-gb-green text-gb-bg font-semibold rounded-xl text-sm disabled:opacity-50" style="min-height:44px">
								{autoPending ? tr('devices.pending') : tr('devices.auto_save')}
							</button>
						</div>
					{/if}
				</div>
			{/if}

			{#if d.kind === 'fan' && d.caps.vpd}
				{@const vpdPending = !!dev.pending[pendingKey(d.key, 'vpd')]}
				{@const shown = vpdDraft ?? d.vpdMin}
				<div class="border-t border-gb-border pt-3 space-y-2">
					<div class="flex items-center justify-between gap-2">
						<p class="font-medium text-sm">{tr('devices.vpd_title')}</p>
						<button type="button" role="switch" aria-checked={shown !== null} aria-label={tr('devices.vpd_title')}
							disabled={!canAuto(d) || vpdPending}
							onclick={() => (vpdDraft = shown === null ? (followTarget(dev)?.target ?? vpdTarget?.min ?? 0.8) : null)}
							class="relative w-12 h-7 rounded-full transition-colors disabled:opacity-50 {shown !== null ? 'bg-gb-green' : 'bg-gb-surface-2'}">
							<span class="absolute top-1 w-5 h-5 rounded-full bg-white transition-all {shown !== null ? 'left-6' : 'left-1'}"></span>
						</button>
					</div>
					<p class="text-xs text-gb-text-muted">{tr('devices.vpd_hint')}</p>
					{#if shown !== null && d.vpdAuto?.on}
						<p class="text-xs text-gb-text-muted">
							{tr('devices.vpd_pi_auto', { target: (d.vpdAuto.target ?? shown).toFixed(2) })}
							{#if d.vpdAuto.end !== null && d.vpdAuto.endT !== null}
								{tr('devices.vpd_pi_auto_end', { end: d.vpdAuto.end.toFixed(2), date: new Date(d.vpdAuto.endT * 1000).toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit' }) })}
							{/if}
						</p>
					{/if}
					{#if shown !== null}
						{@const ft = d.vpdAuto?.on ? null : followTarget(dev)}
						{#if !d.vpdAuto?.on}
						<label class="flex items-center justify-between gap-2 text-sm">
							<span>{tr('devices.vpd_follow')}
								<span class="block text-xs text-gb-text-muted">
									{ft ? tr('devices.vpd_follow_now', { stage: ft.stage, target: ft.target.toFixed(2) }) : tr('devices.vpd_follow_none')}
								</span>
							</span>
							<input type="checkbox" class="w-5 h-5 accent-gb-green" checked={follow}
								onchange={(e) => { follow = e.currentTarget.checked; setFollowEnabled(follow); vpdDraft = undefined; }} />
						</label>
						{/if}
						<div class="flex items-center justify-between gap-2">
							<span class="text-sm">{tr('devices.vpd_min')}</span>
							<div class="flex items-center gap-2">
								<button type="button" aria-label="−" disabled={!canAuto(d) || (follow && !!ft) || shown <= VPD_LIMITS[0]}
									onclick={() => (vpdDraft = Math.round((shown - 0.05) * 100) / 100)}
									class="w-11 h-11 rounded-lg bg-gb-surface-2 text-lg font-semibold disabled:opacity-40">−</button>
								<span class="w-20 text-center font-semibold tabular-nums">{shown.toFixed(2)} kPa</span>
								<button type="button" aria-label="+" disabled={!canAuto(d) || (follow && !!ft) || shown >= VPD_LIMITS[1]}
									onclick={() => (vpdDraft = Math.round((shown + 0.05) * 100) / 100)}
									class="w-11 h-11 rounded-lg bg-gb-surface-2 text-lg font-semibold disabled:opacity-40">+</button>
							</div>
						</div>
						{#if vpdTarget}
							<p class="text-xs text-gb-text-muted">{tr('devices.vpd_suggest', { min: vpdTarget.min, max: vpdTarget.max, phase: phase ?? '' })}</p>
						{/if}
					{/if}
					{#if vpdDraft !== undefined && vpdDraft !== d.vpdMin}
						<div class="flex gap-2 pt-1">
							<button type="button" onclick={() => (vpdDraft = undefined)} disabled={vpdPending}
								class="flex-1 bg-gb-bg border border-gb-border rounded-xl text-sm" style="min-height:44px">{tr('general.cancel')}</button>
							<button type="button" onclick={() => saveVpd(d)} disabled={vpdPending || !canAuto(d)}
								class="flex-1 bg-gb-green text-gb-bg font-semibold rounded-xl text-sm disabled:opacity-50" style="min-height:44px">
								{vpdPending ? tr('devices.pending') : tr('devices.auto_save')}
							</button>
						</div>
					{/if}
				</div>
			{/if}

			{#if d.kind === 'lamp' && d.caps.ramp && d.rampCfg}
				{@const rc = rampDraft ?? d.rampCfg}
				{@const rampPending = !!dev.pending[pendingKey(d.key, 'ramp')]}
				<div class="border-t border-gb-border pt-3 space-y-2">
					<p class="font-medium text-sm">{tr('devices.ramp_title')}</p>
					<p class="text-xs text-gb-text-muted">{tr('devices.ramp_hint')}</p>
					{#each [{ k: 'level', label: 'devices.ramp_level', step: 2, lo: 10, hi: 100, fmt: (v: number) => `${v} %` }, { k: 'rise', label: 'devices.ramp_rise', step: 5, lo: 0, hi: 120, fmt: (v: number) => (v ? `${v} min` : tr('devices.off')) }, { k: 'set', label: 'devices.ramp_set', step: 5, lo: 0, hi: 120, fmt: (v: number) => (v ? `${v} min` : tr('devices.off')) }] as row}
						{@const v = rc[row.k as keyof RampCfg]}
						<div class="flex items-center justify-between gap-2">
							<span class="text-sm">{tr(row.label)}</span>
							<div class="flex items-center gap-2">
								<button type="button" aria-label="−" disabled={!canTimer(d) || v <= row.lo}
									onclick={() => (rampDraft = { ...rc, [row.k]: Math.max(row.lo, v - row.step) })}
									class="w-11 h-11 rounded-lg bg-gb-surface-2 text-lg font-semibold disabled:opacity-40">−</button>
								<span class="w-16 text-center font-semibold tabular-nums">{row.fmt(v)}</span>
								<button type="button" aria-label="+" disabled={!canTimer(d) || v >= row.hi}
									onclick={() => (rampDraft = { ...rc, [row.k]: Math.min(row.hi, v + row.step) })}
									class="w-11 h-11 rounded-lg bg-gb-surface-2 text-lg font-semibold disabled:opacity-40">+</button>
							</div>
						</div>
					{/each}
					{#if rc.set > 0}
						<p class="text-xs text-gb-warning">⚠️ {tr('devices.ramp_set_warn')}</p>
					{/if}
					{#if rampDraft && (rampDraft.rise !== d.rampCfg.rise || rampDraft.set !== d.rampCfg.set || rampDraft.level !== d.rampCfg.level)}
						<div class="flex gap-2 pt-1">
							<button type="button" onclick={() => (rampDraft = null)} disabled={rampPending}
								class="flex-1 bg-gb-bg border border-gb-border rounded-xl text-sm" style="min-height:44px">{tr('general.cancel')}</button>
							<button type="button" onclick={() => saveRamp(d)} disabled={rampPending || !canTimer(d)}
								class="flex-1 bg-gb-green text-gb-bg font-semibold rounded-xl text-sm disabled:opacity-50" style="min-height:44px">
								{rampPending ? tr('devices.pending') : tr('devices.auto_save')}
							</button>
						</div>
					{/if}
				</div>
			{/if}

			{#if d.kind === 'lamp' && d.caps.timer && d.timerCfg}
				{@const tcfg = timerDraft ?? d.timerCfg}
				{@const timerPending = !!dev.pending[pendingKey(d.key, 'timer')]}
				<div class="border-t border-gb-border pt-3 space-y-2">
					<p class="font-medium text-sm">{tr('devices.timer_title')}</p>
					<p class="text-sm">
						{tr('devices.timer_now', { start: tcfg.start, end: timerEnd(tcfg), on: fmtHours(tcfg.minutes), off: fmtHours(1440 - tcfg.minutes) })}
					</p>
					<div class="grid grid-cols-2 gap-2">
						<label class="text-xs text-gb-text-muted">{tr('devices.timer_start')}
							<input type="time" step="900" value={tcfg.start} disabled={!canTimer(d)}
								onchange={(e) => { const v = e.currentTarget.value; if (/^\d\d:\d\d$/.test(v)) timerDraft = { ...tcfg, start: v }; }}
								class="mt-1 w-full bg-gb-bg border border-gb-border rounded-lg px-3 text-sm text-gb-text" style="min-height:44px" />
						</label>
						<label class="text-xs text-gb-text-muted">{tr('devices.timer_hours')}
							<select value={tcfg.minutes} disabled={!canTimer(d)}
								onchange={(e) => (timerDraft = { ...tcfg, minutes: Number(e.currentTarget.value) })}
								class="mt-1 w-full bg-gb-bg border border-gb-border rounded-lg px-3 text-sm text-gb-text" style="min-height:44px">
								{#each LIGHT_OPTIONS as m}<option value={m}>{fmtHours(m)} / {fmtHours(1440 - m)}</option>{/each}
							</select>
						</label>
					</div>
					<p class="text-xs text-gb-text-muted">{tr('devices.timer_hint')}</p>
					{#if timerDraft && (timerDraft.start !== d.timerCfg.start || timerDraft.minutes !== d.timerCfg.minutes)}
						<div class="flex gap-2 pt-1">
							<button type="button" onclick={() => (timerDraft = null)} disabled={timerPending}
								class="flex-1 bg-gb-bg border border-gb-border rounded-xl text-sm" style="min-height:44px">{tr('general.cancel')}</button>
							<button type="button" onclick={() => saveTimer(d)} disabled={timerPending || !canTimer(d)}
								class="flex-1 bg-gb-green text-gb-bg font-semibold rounded-xl text-sm disabled:opacity-50" style="min-height:44px">
								{timerPending ? tr('devices.pending') : tr('devices.auto_save')}
							</button>
						</div>
					{/if}
				</div>
			{/if}

			{#if d.mode === 'cmd'}
				<p class="text-sm bg-gb-danger/10 border border-gb-danger/30 text-gb-danger rounded-lg p-3">
					⚠️ {tr(d.kind === 'lamp' ? 'devices.lamp_manual' : 'devices.fan_manual')}
				</p>
			{:else if d.mode === 'auto'}
				<p class="text-xs text-gb-green">✓ {tr(d.kind === 'lamp' ? 'devices.lamp_auto' : 'devices.fan_auto')}</p>
			{/if}

			{#if d.kind === 'lamp' && !d.caps.level && !d.caps.ramp}
				<p class="text-xs text-gb-text-muted">{tr('devices.lamp_locked')}</p>
			{:else if d.caps.level && !d.linked}
				<p class="text-xs text-gb-warning">{tr('devices.no_link')}</p>
			{/if}

			{#if d.clockSkewS !== null && Math.abs(d.clockSkewS) >= 120}
				<p class="text-xs text-gb-warning">⚠️ {tr('devices.clock_warn', { min: Math.round(Math.abs(d.clockSkewS) / 60) })}</p>
			{/if}
		{/if}
	</div>
{/snippet}

<div class="px-4 pt-6 max-w-lg mx-auto space-y-5 pb-24">
	<div>
		<a href="/tools" class="text-gb-text-muted text-sm hover:text-gb-text">&larr; {tr('nav.tools')}</a>
		<h1 class="text-xl font-bold mt-2">{tr('devices.title')}</h1>
		<p class="text-gb-text-muted text-sm">{tr('devices.subtitle')}</p>
	</div>

	{#if dev.gate === 'loading' || (dev.gate === 'ok' && !dev.loaded)}
		<Skeleton lines={3} />
	{:else if dev.gate === 'ok' && !dev.bridge}
		<div class="bg-gb-danger/10 border border-gb-danger/30 rounded-xl p-4 text-sm text-gb-danger">{tr('devices.cloud_error')}</div>
	{:else if dev.gate === 'pair' || !dev.bridge}
		<!-- Kopplung -->
		<form class="bg-gb-surface rounded-xl p-5 space-y-3" onsubmit={(e) => { e.preventDefault(); pair(); }}>
			<div>
				<p class="font-semibold">{tr('devices.pair_title')}</p>
				<p class="text-sm text-gb-text-muted mt-1">{tr('devices.pair_hint')}</p>
			</div>
			<input type="text" value={formatPairCode(code)} oninput={(e) => { code = normalizePairCode(e.currentTarget.value); pairMsg = null; }}
				placeholder="ABCD-EFGH" autocapitalize="characters" autocomplete="off" spellcheck="false" maxlength="9"
				aria-label={tr('devices.pair_title')}
				class="w-full bg-gb-bg border border-gb-border rounded-lg px-3 text-center text-lg font-mono tracking-widest" style="min-height:48px" />
			{#if pairMsg}<p class="text-sm text-gb-danger">{pairMsg}</p>{/if}
			<button type="submit" disabled={normalizePairCode(code).length !== 8 || pairing}
				class="w-full bg-gb-green text-gb-bg font-semibold rounded-xl disabled:opacity-50" style="min-height:48px">
				{tr('devices.pair_btn')}
			</button>
			<p class="text-xs text-gb-text-muted">🔒 {tr('devices.cloud_note')}</p>
		</form>
	{:else}
		{#if dev.error}
			<div class="bg-gb-danger/10 border border-gb-danger/30 rounded-xl p-3 text-sm text-gb-danger">{tr('devices.cloud_error')}</div>
		{/if}

		<!-- Bridge-Status -->
		<div class="flex items-center gap-2 text-sm">
			<span aria-hidden="true" class="w-2.5 h-2.5 rounded-full shrink-0 {dev.bridge.pausedS > 0 ? 'bg-gb-warning' : dev.bridge.online ? 'bg-gb-green' : 'bg-gb-danger'}"></span>
			<span class={dev.bridge.online ? 'text-gb-text-muted' : 'text-gb-danger'}>
				{#if dev.bridge.pausedS > 0}
					{tr('devices.paused', { min: Math.ceil(dev.bridge.pausedS / 60) })}
				{:else if dev.bridge.online}
					{tr('devices.bridge_online')}
				{:else if dev.bridge.lastSeen !== null}
					{tr('devices.bridge_offline', { t: lastSeenText(dev.bridge.lastSeen) })}
				{:else}
					{tr('devices.bridge_never')}
				{/if}
			</span>
		</div>

		{#each dev.bridge.alerts as a}
			<p class="text-sm bg-gb-danger/10 border border-gb-danger/30 text-gb-danger rounded-lg p-3"><span class="font-semibold">🚨 {a.title}</span>{a.text ? ` – ${a.text}` : ''}</p>
		{/each}
		{#if dev.bridge.airHint}
			<p class="text-sm bg-gb-warning/10 border border-gb-warning/30 text-gb-warning rounded-lg p-3">
				🪟 {tr('tent.air_hint', { ah: dev.bridge.airHint.ah.toFixed(1), vpd: dev.bridge.airHint.vpd.toFixed(2), target: dev.bridge.airHint.target.toFixed(2) })}
			</p>
		{/if}

		<!-- Klima -->
		<div class="bg-gb-surface rounded-xl p-4">
			<h2 class="text-sm font-semibold text-gb-text-muted uppercase tracking-wide mb-3">{tr('devices.climate')}</h2>
			{#if tempC !== null || rh !== null}
				<div class="grid grid-cols-3 gap-2 text-center">
					<div>
						<p class="text-2xl font-bold {tone('temp', tempC)}">{tempC !== null ? tempC.toFixed(1) : '–'}<span class="text-sm font-medium">°C</span></p>
						<p class="text-xs text-gb-text-muted">{tr('devices.metric_temp')}</p>
					</div>
					<div>
						<p class="text-2xl font-bold {tone('rh', rh)}">{rh !== null ? rh.toFixed(1) : '–'}<span class="text-sm font-medium">%</span></p>
						<p class="text-xs text-gb-text-muted">{tr('devices.metric_rh')}</p>
					</div>
					<div>
						<p class="text-2xl font-bold {tone('vpd', vpd)}">{vpd !== null ? vpd.toFixed(2) : '–'}<span class="text-sm font-medium ml-0.5">kPa</span></p>
						<p class="text-xs text-gb-text-muted">{tr('devices.metric_vpd')}</p>
					</div>
				</div>
				{#if ratingHint}<p class="text-xs text-gb-text-muted mt-3 text-center">{ratingHint}</p>{/if}
			{:else}
				<p class="text-sm text-gb-text-muted">{tr('devices.no_values')}</p>
			{/if}
		</div>

		{#if lamp}{@render deviceCard(lamp)}{/if}
		{#if fan}{@render deviceCard(fan)}{/if}

		<!-- Verlauf -->
		<div class="bg-gb-surface rounded-xl p-4 space-y-3">
			<h2 class="text-sm font-semibold text-gb-text-muted uppercase tracking-wide">{tr('devices.history')}</h2>
			<ClimateChart {dev} {tr} />
		</div>

		<!-- Bridge -->
		<div class="space-y-2">
			<h2 class="text-sm font-semibold text-gb-text-muted uppercase tracking-wide">{tr('devices.bridge')}</h2>
			<div class="bg-gb-surface rounded-xl p-4 space-y-4">
				{#if active.length > 1}
					<div>
						<label for="dev-grow" class="block text-xs text-gb-text-muted mb-1">{tr('devices.assign')}</label>
						<select id="dev-grow" value={dev.bridge.growId ?? ''} disabled={busy}
							onchange={(e) => { const v = e.currentTarget.value; run(() => devicesStore.assignGrow(v || null)); }}
							class="w-full bg-gb-bg border border-gb-border rounded-lg px-3 text-sm" style="min-height:44px">
							<option value="">{tr('devices.assign_none')}</option>
							{#each active as g}<option value={g.id}>{g.name}</option>{/each}
						</select>
					</div>
				{/if}

				<div class="space-y-2">
					<p class="font-medium text-sm">{tr('devices.pause_title')}</p>
					<p class="text-xs text-gb-text-muted">{tr('devices.pause_hint')}</p>
					{#if dev.bridge.pausedS > 0}
						<button onclick={() => run(() => devicesStore.pause(0))} disabled={busy}
							class="w-full bg-gb-green text-gb-bg font-semibold rounded-xl text-sm disabled:opacity-50" style="min-height:44px">{tr('devices.resume')}</button>
					{:else}
						<button onclick={() => run(() => devicesStore.pause(10))} disabled={busy || !dev.bridge.online}
							class="w-full bg-gb-surface-2 text-gb-text font-medium rounded-xl text-sm disabled:opacity-50" style="min-height:44px">{tr('devices.pause_btn', { min: 10 })}</button>
					{/if}
					<p class="text-xs text-gb-text-dim">{tr('devices.emergency')}</p>
				</div>

				{#if (dev.bridge.buffered ?? 0) >= 3}
					<p class="text-xs text-gb-text-muted">{tr('devices.buffered', { n: dev.bridge.buffered ?? 0 })}</p>
				{/if}

				{#if dev.bridge.ntfy}
					<div class="space-y-2">
						<p class="font-medium text-sm">🔔 {tr('devices.ntfy_title')}</p>
						<p class="text-xs text-gb-text-muted">{tr('devices.ntfy_hint')}</p>
						<p class="text-center font-mono text-sm bg-gb-bg rounded-lg py-2 select-all break-all">{dev.bridge.ntfy}</p>
						<a href="https://ntfy.sh/{dev.bridge.ntfy}" target="_blank" rel="noopener"
							class="block text-center w-full bg-gb-surface-2 text-gb-text font-medium rounded-xl text-sm py-3">{tr('devices.ntfy_open')}</a>
					</div>
				{/if}

				<div class="space-y-2">
					<p class="font-medium text-sm">{tr('devices.invite_title')}</p>
					<p class="text-xs text-gb-text-muted">{tr('devices.invite_hint')}</p>
					{#if invite && invite.until > dev.now}
						<p class="text-center text-2xl font-mono font-bold tracking-widest select-all">{formatPairCode(invite.code)}</p>
						<p class="text-xs text-gb-text-muted text-center">{tr('devices.invite_valid', { min: Math.max(1, Math.ceil((invite.until - dev.now) / 60)) })}</p>
					{:else}
						<button onclick={makeInvite} disabled={busy}
							class="w-full bg-gb-surface-2 text-gb-text font-medium rounded-xl text-sm disabled:opacity-50" style="min-height:44px">{tr('devices.invite_btn')}</button>
					{/if}
				</div>

				<button onclick={() => (confirmUnpair = true)} class="w-full text-gb-danger text-sm font-medium" style="min-height:44px">{tr('devices.unpair')}</button>
			</div>
		</div>
	{/if}
</div>

{#if confirmUnpair}
	<div class="fixed inset-0 bg-black/60 z-[200] flex items-end sm:items-center justify-center p-4"
		onclick={() => (confirmUnpair = false)}
		onkeydown={(e) => { if (e.key === 'Escape') confirmUnpair = false; }}
		role="presentation">
		<div class="bg-gb-surface w-full max-w-sm rounded-2xl p-5 space-y-4"
			onclick={(e) => e.stopPropagation()}
			onkeydown={(e) => e.stopPropagation()}
			role="dialog" aria-modal="true" tabindex="-1">
			<div>
				<p class="font-semibold text-base">{tr('devices.unpair_title')}</p>
				<p class="text-sm text-gb-text-muted mt-2">{tr('devices.unpair_text')}</p>
			</div>
			<div class="flex gap-3 pt-1">
				<button onclick={() => (confirmUnpair = false)}
					class="flex-1 bg-gb-bg border border-gb-border text-gb-text font-medium rounded-xl" style="min-height:48px">{tr('general.cancel')}</button>
				<button onclick={() => { confirmUnpair = false; run(() => devicesStore.unpair()); }}
					class="flex-1 bg-gb-danger text-white font-medium rounded-xl" style="min-height:48px">{tr('devices.unpair')}</button>
			</div>
		</div>
	</div>
{/if}
