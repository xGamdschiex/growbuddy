<script lang="ts">
	import { calcDLI, ppfdForDLI, DLI_TARGETS } from '$lib/data/science';
	import { xpStore } from '$lib/stores/xp';
	import { t } from '$lib/i18n';
	import { onMount } from 'svelte';
	import RangeMeter from '$lib/components/RangeMeter.svelte';
	import { devicesStore, INITIAL_DEVICES_STATE, linkedGrowId } from '$lib/stores/devices';
	import type { DevicesState } from '$lib/stores/devices';
	import { activeGrows } from '$lib/stores/grow';
	import type { Grow } from '$lib/stores/grow';
	import { AREA_KEY, DEFAULT_PPF, PPF_KEY, areaFromSpace, estimateDLI, estimatePPFD, readNumber, writeNumber } from '$lib/utils/lamp-dli';

	let tr: (k: string, opts?: Record<string, string | number>) => string = $state((k: string) => k);

	// v1.4.0: awardToolUse in onMount (siehe vpd)
	onMount(() => {
		xpStore.awardToolUse('dli');
		return t.subscribe(v => tr = v);
	});
	let ppfd = $state(600);
	let hours = $state(18);
	let phase: string = $state('vegetative');

	// v1.6.6: Schätzung aus der eigenen Lampe (Pi-Bridge): Ziel-Helligkeit + Zeitschaltung + Zeltfläche
	let dev = $state<DevicesState>(INITIAL_DEVICES_STATE);
	let active = $state<Grow[]>([]);
	onMount(() => {
		const subs = [devicesStore.subscribe((v) => (dev = v)), activeGrows.subscribe((v) => (active = v)), devicesStore.start()];
		return () => subs.forEach((u) => u());
	});
	let lamp = $derived(dev.gate === 'ok' ? dev.devices.find((d) => d.kind === 'lamp' && d.timerCfg) ?? null : null);
	let tentGrow = $derived(active.find((g) => g.id === linkedGrowId(dev, active.map((x) => x.id))) ?? null);
	let ppf100 = $state(readNumber(PPF_KEY, DEFAULT_PPF));
	let areaCm = $state(readNumber(AREA_KEY, 0));
	let area = $derived(areaCm > 0 ? areaCm / 10_000 : (areaFromSpace(tentGrow?.space) ?? 1.44));
	let lampLevel = $derived(lamp?.rampCfg?.level ?? lamp?.level ?? 0);
	let lampPpfd = $derived(estimatePPFD(ppf100, lampLevel, area));
	let lampDli = $derived(lamp?.timerCfg ? estimateDLI(ppf100, area, lamp.timerCfg.minutes, lampLevel, lamp.rampCfg?.rise ?? 0, lamp.rampCfg?.set ?? 0) : null);

	function useLamp() {
		if (!lamp?.timerCfg) return;
		ppfd = Math.round(lampPpfd / 10) * 10;
		hours = Math.round(lamp.timerCfg.minutes / 60);
	}

	let dli = $derived(calcDLI(ppfd, hours));
	let target = $derived(DLI_TARGETS[phase]);

	function dliStatus(d: number, t: typeof target): string {
		if (!t) return 'text-gb-text';
		if (d < t.dli_min) return 'text-gb-info';
		if (d > t.dli_max) return 'text-gb-warning';
		return 'text-gb-green';
	}

	let phases = $derived([
		{ key: 'seedling', label: tr('dli.seedling'), hours: 18 },
		{ key: 'vegetative', label: tr('dli.vegetative'), hours: 18 },
		{ key: 'flower', label: tr('dli.flower'), hours: 12 },
		{ key: 'flower_co2', label: tr('dli.flower_co2'), hours: 12 },
	]);
</script>

<div class="px-4 pt-6 max-w-lg mx-auto space-y-6 stagger-children">
	<div>
		<h1 class="text-xl font-bold">{tr('dli.title')}</h1>
		<p class="text-gb-text-muted text-sm">{tr('dli.subtitle')}</p>
	</div>

	<!-- Aus der eigenen Lampe (Schätzung) -->
	{#if lamp?.timerCfg}
		<div class="bg-gb-surface rounded-2xl p-4 space-y-3">
			<div class="flex items-center justify-between gap-2">
				<p class="font-semibold">💡 {tr('dli.lamp_title')}</p>
				<span class="text-[11px] text-gb-text-muted">{tr('dli.lamp_estimate')}</span>
			</div>
			<div class="grid grid-cols-2 gap-2 text-center">
				<div>
					<p class="text-2xl font-bold">{Math.round(lampPpfd)}</p>
					<p class="text-[11px] text-gb-text-muted">PPFD µmol/m²/s · {lampLevel} %</p>
				</div>
				<div>
					<p class="text-2xl font-bold text-gb-green">{lampDli !== null ? lampDli.toFixed(1) : '–'}</p>
					<p class="text-[11px] text-gb-text-muted">DLI mol/m²/{tr('dli.day')} · {lamp.timerCfg.minutes / 60} h</p>
				</div>
			</div>
			<div class="grid grid-cols-2 gap-2">
				<label class="text-xs text-gb-text-muted">{tr('dli.lamp_ppf')}
					<input type="number" min="100" max="3000" step="10" value={ppf100}
						onchange={(e) => { const v = Number(e.currentTarget.value); if (v >= 100 && v <= 3000) { ppf100 = v; writeNumber(PPF_KEY, v); } }}
						class="mt-1 w-full bg-gb-bg border border-gb-border rounded-lg px-3 text-sm text-gb-text" style="min-height:40px" />
				</label>
				<label class="text-xs text-gb-text-muted">{tr('dli.lamp_area')}
					<input type="text" inputmode="numeric" placeholder={tentGrow?.space || '120x120'}
						onchange={(e) => { const a = areaFromSpace(e.currentTarget.value); areaCm = a ? a * 10_000 : 0; writeNumber(AREA_KEY, areaCm || 0); }}
						class="mt-1 w-full bg-gb-bg border border-gb-border rounded-lg px-3 text-sm text-gb-text" style="min-height:40px" />
				</label>
			</div>
			<p class="text-[11px] text-gb-text-muted">{tr('dli.lamp_note', { area: area.toFixed(2) })}</p>
			<button type="button" onclick={useLamp} class="w-full bg-gb-surface-2 rounded-xl text-sm font-medium" style="min-height:44px">{tr('dli.lamp_use')}</button>
		</div>
	{/if}

	<!-- DLI Ergebnis -->
	<div class="bg-gb-surface rounded-2xl p-6 text-center">
		<p class="text-5xl font-bold {dliStatus(dli, target)}">{dli.toFixed(1)}</p>
		<p class="text-sm text-gb-text-muted mt-1">mol/m²/Tag</p>
		{#if target}
			<RangeMeter value={dli} min={0} max={65} zoneMin={target.dli_min} zoneMax={target.dli_max} decimals={0} />
		{/if}
	</div>

	<!-- Phase -->
	<div>
		<p class="block text-sm text-gb-text-muted mb-2">{tr('dli.phase')}</p>
		<div class="grid grid-cols-2 gap-2">
			{#each phases as p}
				<!-- v1.3.81: 44px Touch-Target (WCAG-AA Sweep) -->
				<button
					onclick={() => { phase = p.key; hours = p.hours; }}
					class="px-3 rounded-lg text-sm transition-colors
						{phase === p.key ? 'grad-green-bg text-gb-bg font-semibold' : 'bg-gb-surface-2 text-gb-text-muted hover:text-gb-text'}"
					style="min-height:44px"
				>
					{p.label}
				</button>
			{/each}
		</div>
	</div>

	<!-- PPFD -->
	<div>
		<div class="flex justify-between text-sm mb-2">
			<span class="text-gb-text-muted">{tr('dli.ppfd')}</span>
			<span class="font-medium">{ppfd} µmol/m²/s</span>
		</div>
		<input type="range" min="50" max="1500" step="10" bind:value={ppfd}
			class="w-full accent-gb-green" />
		{#if target}
			<p class="text-xs text-gb-text-muted mt-1">{tr('dli.recommended', { min: target.ppfd_min, max: target.ppfd_max })}</p>
		{/if}
	</div>

	<!-- Photoperiode -->
	<div>
		<div class="flex justify-between text-sm mb-2">
			<span class="text-gb-text-muted">{tr('dli.photoperiod')}</span>
			<span class="font-medium">{hours}h</span>
		</div>
		<input type="range" min="6" max="24" step="1" bind:value={hours}
			class="w-full accent-gb-green" />
	</div>

	<!-- Empfehlung -->
	{#if target}
		<div class="bg-gb-surface rounded-2xl p-4 space-y-2 text-sm">
			<p class="font-medium">{tr('dli.for_target', { min: target.dli_min, max: target.dli_max })}</p>
			<p class="text-gb-text-muted">{tr('dli.min_ppfd')} <span class="text-gb-text font-medium">{ppfdForDLI(target.dli_min, hours)}</span> µmol/m²/s</p>
			<p class="text-gb-text-muted">{tr('dli.max_ppfd')} <span class="text-gb-text font-medium">{ppfdForDLI(target.dli_max, hours)}</span> µmol/m²/s</p>
			{#if phase === 'flower_co2'}
				<p class="text-gb-warning text-xs mt-2">{tr('dli.co2_warning')}</p>
			{/if}
		</div>
	{/if}

	<!-- Info -->
	<div class="bg-gb-surface rounded-2xl p-4 text-sm text-gb-text-muted space-y-2">
		<p><strong class="text-gb-text">{tr('dli.what_is')}</strong></p>
		<p>{tr('dli.explanation')}</p>
	</div>
</div>
