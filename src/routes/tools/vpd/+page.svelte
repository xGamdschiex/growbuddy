<script lang="ts">
	import { calcVPD, getVPDStatus, VPD_TARGETS, PHASE_LABELS } from '$lib/data/science';
	import { xpStore } from '$lib/stores/xp';
	import { t } from '$lib/i18n';
	import { onMount } from 'svelte';
	import RangeMeter from '$lib/components/RangeMeter.svelte';

	let tr: (key: string, params?: Record<string, string | number>) => string = $state((k: string) => k);

	// v1.4.0: awardToolUse in onMount statt Modul-Eval — Modul-Eval feuert beim Bundle-Load,
	// nicht beim tatsächlichen Page-View (SSR/Code-Split-Problem).
	onMount(() => {
		xpStore.awardToolUse('vpd');
		return t.subscribe(v => tr = v);
	});
	let temp = $state(25);
	let rh = $state(60);
	let leafOffset = $state(-2);
	let phase: string = $state('vegetative');

	let vpd = $derived(calcVPD(temp, rh, leafOffset));
	let status = $derived(getVPDStatus(vpd, phase));
	let target = $derived(VPD_TARGETS[phase]);

	const phases = Object.entries(VPD_TARGETS).map(([key, val]) => ({
		key,
		label: PHASE_LABELS[key as keyof typeof PHASE_LABELS] ?? key,
	}));

	function statusColor(s: string): string {
		if (s === 'optimal') return 'text-gb-green';
		if (s === 'low') return 'text-gb-info';
		return 'text-gb-danger';
	}

	function statusLabel(s: string): string {
		if (s === 'optimal') return tr('vpd.optimal');
		if (s === 'low') return tr('vpd.low');
		return tr('vpd.high');
	}
</script>

<div class="px-4 pt-6 max-w-lg mx-auto space-y-6 stagger-children">
	<div>
		<h1 class="text-xl font-bold">{tr('vpd.title')}</h1>
		<p class="text-gb-text-muted text-sm">{tr('vpd.subtitle')}</p>
	</div>

	<!-- VPD Ergebnis -->
	<div class="bg-gb-surface rounded-2xl p-6 text-center">
		<p class="text-5xl font-bold {statusColor(status)}">{vpd.toFixed(2)}</p>
		<p class="text-sm text-gb-text-muted mt-1">kPa</p>
		<p class="text-sm font-medium mt-2 {statusColor(status)}">{statusLabel(status)}</p>
		{#if target}
			<RangeMeter value={vpd} min={0.4} max={2} zoneMin={target.min} zoneMax={target.max} decimals={1} />
		{/if}
	</div>

	<!-- Phase -->
	<div>
		<p class="block text-sm text-gb-text-muted mb-2">{tr('vpd.phase')}</p>
		<div class="grid grid-cols-2 gap-2">
			{#each phases as p}
				<!-- v1.3.81: 44px Touch-Target (WCAG-AA Sweep) -->
				<button
					onclick={() => phase = p.key}
					class="px-3 rounded-lg text-sm transition-colors
						{phase === p.key ? 'grad-green-bg text-gb-bg font-semibold' : 'bg-gb-surface-2 text-gb-text-muted hover:text-gb-text'}"
					style="min-height:44px"
				>
					{p.label}
				</button>
			{/each}
		</div>
	</div>

	<!-- Temperatur -->
	<div>
		<div class="flex justify-between text-sm mb-2">
			<span class="text-gb-text-muted">{tr('vpd.air_temp')}</span>
			<span class="font-medium">{temp}°C</span>
		</div>
		<input type="range" min="15" max="35" step="0.5" bind:value={temp}
			class="w-full accent-gb-green" />
		{#if target}
			<p class="text-xs text-gb-text-muted mt-1">{tr('vpd.recommended', { min: target.temp_min + '°C', max: target.temp_max + '°C' })}</p>
		{/if}
	</div>

	<!-- Luftfeuchtigkeit -->
	<div>
		<div class="flex justify-between text-sm mb-2">
			<span class="text-gb-text-muted">{tr('vpd.humidity')}</span>
			<span class="font-medium">{rh}%</span>
		</div>
		<input type="range" min="20" max="90" step="1" bind:value={rh}
			class="w-full accent-gb-green" />
		{#if target}
			<p class="text-xs text-gb-text-muted mt-1">{tr('vpd.recommended', { min: target.rh_min + '%', max: target.rh_max + '%' })}</p>
		{/if}
	</div>

	<!-- Blatt-Offset -->
	<div>
		<div class="flex justify-between text-sm mb-2">
			<span class="text-gb-text-muted">{tr('vpd.leaf_offset')}</span>
			<span class="font-medium">{leafOffset}°C</span>
		</div>
		<input type="range" min="-5" max="0" step="0.5" bind:value={leafOffset}
			class="w-full accent-gb-green" />
		<p class="text-xs text-gb-text-muted mt-1">{tr('vpd.leaf_temp_info', { offset: leafOffset })}</p>
	</div>

	<!-- Info -->
	<div class="bg-gb-surface rounded-2xl p-4 text-sm text-gb-text-muted space-y-2">
		<p><strong class="text-gb-text">{tr('vpd.what_is')}</strong></p>
		<p>{tr('vpd.explanation')}</p>
		<p><strong class="text-gb-text">{tr('vpd.low')}:</strong> {tr('vpd.too_low')}</p>
		<p><strong class="text-gb-text">{tr('vpd.high')}:</strong> {tr('vpd.too_high')}</p>
	</div>
</div>
