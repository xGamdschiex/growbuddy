<script lang="ts">
	/**
	 * Zelt-Karte im Grow (v1.6.4): verknüpft die Pi-Bridge mit diesem Grow.
	 * Live-Klima bewertet nach Phasen-Zielen, Hinweis „VPD nicht haltbar“, Lichtplan passend zu Sorte/Phase,
	 * Klima-Verlauf. Zuordnung gilt für alle gekoppelten Geräte (liegt bei der Bridge).
	 */
	import { onMount } from 'svelte';
	import { t } from '$lib/i18n';
	import { devicesStore, INITIAL_DEVICES_STATE, linkedGrowId, liveClimate, timerEnd } from '$lib/stores/devices';
	import type { DevicesState } from '$lib/stores/devices';
	import { activeGrows } from '$lib/stores/grow';
	import type { Grow } from '$lib/stores/grow';
	import { toastStore } from '$lib/stores/toast';
	import { roomVPD } from '$lib/data/science';
	import { classifyValue } from '$lib/utils/phase-targets';
	import type { MetricKey } from '$lib/utils/phase-targets';
	import { lightPlanHint } from '$lib/utils/light-plan';
	import { DEFAULT_PPF, PPF_KEY, areaFromSpace, estimateDLI, readNumber } from '$lib/utils/lamp-dli';
	import { hapticLight, hapticSuccess, hapticError } from '$lib/utils/haptic';
	import ClimateChart from '$lib/components/ClimateChart.svelte';
	import { vpdCeiling } from '$lib/utils/devices';

	type Tr = (key: string, params?: Record<string, string | number>) => string;
	let { grow, phase }: { grow: Grow; phase: string | null } = $props();

	let tr = $state<Tr>((k) => k);
	let dev = $state<DevicesState>(INITIAL_DEVICES_STATE);
	let active = $state<Grow[]>([]);
	onMount(() => {
		const subs = [
			t.subscribe((v) => (tr = v)),
			devicesStore.subscribe((v) => (dev = v)),
			activeGrows.subscribe((v) => (active = v)),
			devicesStore.start(),
		];
		return () => subs.forEach((u) => u());
	});

	let ready = $derived(dev.gate === 'ok' && !!dev.bridge && grow.status === 'active');
	let linkedId = $derived(linkedGrowId(dev, active.map((g) => g.id)));
	let linked = $derived(linkedId === grow.id);
	let otherGrow = $derived(linkedId && linkedId !== grow.id ? active.find((g) => g.id === linkedId) ?? null : null);
	let explicit = $derived(dev.bridge?.growId === grow.id);
	let live = $derived(liveClimate(dev));
	let lamp = $derived(dev.devices.find((d) => d.kind === 'lamp') ?? null);
	let vpd = $derived(live ? roomVPD(live.temp, live.rh, lamp?.online ? lamp.on : null) : null);
	let fan = $derived(dev.devices.find((d) => d.kind === 'fan') ?? null);
	let lightsOff = $derived(lamp?.online === true && lamp.on === false);
	let hint = $derived(lightPlanHint(grow.strain_type, phase, lamp?.timerCfg?.minutes ?? null));
	let busy = $state(false);
	let confirmLight = $state(false);

	function tone(metric: MetricKey, value: number | null): string {
		const c = value !== null && phase && !lightsOff ? classifyValue(metric, phase, value) : null;
		return c === 'in' ? 'text-gb-green' : c === 'low' ? 'text-gb-info' : c === 'high' ? 'text-gb-danger' : 'text-gb-text';
	}

	function since(s: number): string {
		const min = Math.max(1, Math.round((dev.now - s) / 60));
		return min < 90 ? `${min} min` : `${Math.round(min / 60)} h`;
	}

	async function assign(id: string | null) {
		if (busy) return;
		busy = true;
		hapticLight();
		const res = await devicesStore.assignGrow(id);
		busy = false;
		if (res.ok) hapticSuccess();
		else {
			hapticError();
			toastStore.warning(tr('devices.cloud_error'));
		}
	}

	async function applyLight() {
		if (!lamp?.timerCfg || !hint || busy) return;
		busy = true;
		confirmLight = false;
		const res = await devicesStore.sendTimer(lamp.key, { start: lamp.timerCfg.start, minutes: hint.minutes });
		busy = false;
		if (res.ok) {
			hapticSuccess();
			toastStore.success(tr('devices.timer_ok'));
		} else if (res.reason !== 'superseded') {
			hapticError();
			toastStore.warning(tr('devices.cmd_failed', { reason: res.reason ?? '?' }));
		}
	}
</script>

{#if ready}
	<div class="bg-gb-surface rounded-xl p-4 space-y-3">
		<div class="flex items-center justify-between gap-2">
			<a href="/tools/devices" class="text-sm font-semibold hover:text-gb-green">📡 {tr('tent.title')} →</a>
			<span class="flex items-center gap-1.5 text-[11px] text-gb-text-muted">
				<span class="w-2 h-2 rounded-full {dev.bridge?.online && !dev.error ? 'bg-gb-green' : 'bg-gb-danger'}"></span>
				{dev.bridge?.online && !dev.error ? tr('home.tent_online') : tr('home.tent_offline')}
			</span>
		</div>

		{#if !linked}
			<p class="text-sm text-gb-text-muted">
				{otherGrow ? tr('tent.linked_other', { name: otherGrow.name }) : tr('tent.not_linked')}
			</p>
			<button type="button" onclick={() => assign(grow.id)} disabled={busy}
				class="w-full bg-gb-green text-gb-bg font-semibold rounded-xl text-sm disabled:opacity-50" style="min-height:44px">
				{tr('tent.link_btn')}
			</button>
		{:else}
			<div class="grid grid-cols-3 gap-2 text-center">
				<div>
					<p class="text-xl font-bold tabular-nums {tone('temp', live?.temp ?? null)}">{live ? live.temp.toFixed(1) : '–'}<span class="text-xs font-medium">°C</span></p>
					<p class="text-[11px] text-gb-text-muted">{tr('devices.metric_temp')}</p>
				</div>
				<div>
					<p class="text-xl font-bold tabular-nums {tone('rh', live?.rh ?? null)}">{live ? live.rh.toFixed(1) : '–'}<span class="text-xs font-medium">%</span></p>
					<p class="text-[11px] text-gb-text-muted">{tr('devices.metric_rh')}</p>
				</div>
				<div>
					<p class="text-xl font-bold tabular-nums {tone('vpd', vpd)}">{vpd !== null ? vpd.toFixed(2) : '–'}<span class="text-xs font-medium"> kPa</span></p>
					<p class="text-[11px] text-gb-text-muted">VPD</p>
				</div>
			</div>
			{#if lightsOff}<p class="text-[11px] text-gb-text-muted text-center">{tr('devices.no_rating_night')}</p>{/if}

			{#if fan?.vpdIssue}
				{@const ceil = fan.vpdIssue.kind === 'humid' ? vpdCeiling(fan.fanReg, fan.vpdMin) : null}
				<p class="text-sm bg-gb-warning/10 border border-gb-warning/30 text-gb-warning rounded-lg p-3">
					⚠️ {ceil ? tr('tent.vpd_humid_reach', { reach: ceil.reach.toFixed(2), level: ceil.level, target: (fan.vpdMin ?? 0).toFixed(2) })
						: tr(fan.vpdIssue.kind === 'humid' ? 'tent.vpd_humid' : 'tent.vpd_dry', { since: since(fan.vpdIssue.since) })}
				</p>
			{/if}

			{#if lamp?.timerCfg}
				{@const lvl = lamp.rampCfg?.level ?? lamp.level ?? 0}
				{@const area = areaFromSpace(grow.space)}
				{#if area}
					<a href="/tools/dli" class="block text-xs text-gb-text-muted hover:text-gb-green">
						☀️ {tr('tent.dli', { dli: estimateDLI(readNumber(PPF_KEY, DEFAULT_PPF), area, lamp.timerCfg.minutes, lvl, lamp.rampCfg?.rise ?? 0, lamp.rampCfg?.set ?? 0).toFixed(1) })}
					</a>
				{/if}
				<p class="text-xs text-gb-text-muted">
					💡 {tr('devices.timer_now', { start: lamp.timerCfg.start, end: timerEnd(lamp.timerCfg), on: `${lamp.timerCfg.minutes / 60} h`.replace('.', ','), off: `${(1440 - lamp.timerCfg.minutes) / 60} h`.replace('.', ',') })}
				</p>
			{/if}
			{#if hint && lamp?.caps.timer}
				<div class="rounded-lg p-3 text-sm {hint.level === 'warn' ? 'bg-gb-warning/10 border border-gb-warning/30 text-gb-warning' : 'bg-gb-surface-2 text-gb-text-muted'}">
					<p>{hint.level === 'warn' ? '⚠️' : 'ℹ️'} {tr(hint.key, { h: hint.minutes / 60 })}</p>
					{#if confirmLight}
						<div class="flex gap-2 mt-2">
							<button type="button" onclick={() => (confirmLight = false)} class="flex-1 bg-gb-bg border border-gb-border rounded-lg text-gb-text" style="min-height:40px">{tr('general.cancel')}</button>
							<button type="button" onclick={applyLight} disabled={busy} class="flex-1 bg-gb-green text-gb-bg font-semibold rounded-lg disabled:opacity-50" style="min-height:40px">
								{tr('tent.light_confirm', { h: hint.minutes / 60, off: (1440 - hint.minutes) / 60 })}
							</button>
						</div>
					{:else}
						<button type="button" onclick={() => (confirmLight = true)} disabled={busy || !lamp.online}
							class="mt-2 text-xs font-semibold underline disabled:opacity-50">{tr('tent.light_apply', { h: hint.minutes / 60, off: (1440 - hint.minutes) / 60 })}</button>
					{/if}
				</div>
			{/if}

			<ClimateChart {dev} {tr} compact />

			{#if explicit}
				<button type="button" onclick={() => assign(null)} disabled={busy} class="w-full text-xs text-gb-text-muted" style="min-height:36px">
					{tr('tent.unlink_btn')}
				</button>
			{/if}
		{/if}
	</div>
{/if}
