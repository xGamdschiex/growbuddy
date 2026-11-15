<script lang="ts">
	/**
	 * Klima-Verlauf der Pi-Bridge (Temperatur / Luftfeuchte / VPD) mit Zeitraum-Wahl, Antippen-Wert
	 * und Ø-VPD der letzten 24 h. Genutzt auf der Startseite und unter Tools → Geräte.
	 */
	import { untrack } from 'svelte';
	import { devicesStore } from '$lib/stores/devices';
	import type { DeviceHistory, DevicesState } from '$lib/stores/devices';
	import { calcVPD } from '$lib/data/science';
	import { CHART_COLORS } from '$lib/utils/chart-colors';
	import { darkBands, fillGaps, linePath, nearestIndex, xAt, yAt, yDomain } from '$lib/utils/devices';
	import type { HistoryRange } from '$lib/utils/devices';

	type Metric = 'temp' | 'rh' | 'vpd';
	type Tr = (key: string, params?: Record<string, string | number>) => string;

	let { dev, tr, compact = false }: { dev: DevicesState; tr: Tr; compact?: boolean } = $props();
	const isCompact = untrack(() => compact); // Größe/Startwert nur beim Anlegen

	const BOX = { width: 320, height: isCompact ? 110 : 150, padX: 10, padTop: 12, padBottom: 20 };
	const METRICS: Record<Metric, { color: string; unit: string; digits: number; label: string }> = {
		temp: { color: CHART_COLORS.temp, unit: '°C', digits: 1, label: 'devices.metric_temp' },
		rh: { color: CHART_COLORS.rh, unit: '%', digits: 1, label: 'devices.metric_rh' },
		vpd: { color: CHART_COLORS.vpd, unit: ' kPa', digits: 2, label: 'devices.metric_vpd' },
	};
	const RANGES: HistoryRange[] = ['24h', '7d', '30d'];

	let range = $state<HistoryRange>('24h');
	let metric = $state<Metric>(isCompact ? 'vpd' : 'temp');
	let hist = $state<DeviceHistory | null>(null);
	let day24 = $state<DeviceHistory | null>(null);
	let hover = $state<number | null>(null);
	let bridgeId = $derived(dev.bridge?.id ?? null);
	let slot = $derived(Math.floor(dev.now / 300)); // alle 5 min kommt eine neue Zeile
	let histReq = 0;
	let avgReq = 0;

	$effect(() => {
		const id = bridgeId;
		const r = range;
		void slot;
		if (!id) {
			hist = null;
			return;
		}
		const my = ++histReq;
		devicesStore.history(r).then((h) => {
			if (my === histReq) hist = h;
		});
	});

	// Ø-VPD immer über die letzten 24 h, unabhängig vom gewählten Zeitraum
	$effect(() => {
		const id = bridgeId;
		void slot;
		if (!id) {
			day24 = null;
			return;
		}
		const my = ++avgReq;
		devicesStore.history('24h').then((h) => {
			if (my === avgReq) day24 = h;
		});
	});

	let vpdAvg = $derived.by(() => {
		const vals = (day24?.points ?? [])
			.filter((p) => p.temp_c !== null && p.rh !== null)
			.map((p) => calcVPD(p.temp_c as number, p.rh as number));
		return vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null;
	});

	let chart = $derived.by(() => {
		if (!hist) return null;
		const slots = fillGaps(hist.points, hist.fromS, hist.toS, hist.bucketS);
		const values = slots.map((p) => {
			if (!p) return null;
			if (metric === 'temp') return p.temp_c;
			if (metric === 'rh') return p.rh;
			return p.temp_c !== null && p.rh !== null ? calcVPD(p.temp_c, p.rh) : null;
		});
		const domain = yDomain(values);
		const lamp = slots.map((p) => p?.lamp_on ?? null);
		return { values, lamp, slots, domain, path: domain ? linePath(values, domain, BOX) : '', dark: darkBands(lamp, BOX) };
	});

	function slotTime(i: number): number {
		return hist ? hist.fromS + i * hist.bucketS : 0;
	}

	function clock(s: number): string {
		return new Date(s * 1000).toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' });
	}

	function day(s: number): string {
		return new Date(s * 1000).toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit' });
	}

	function axisLabel(i: number): string {
		return range === '24h' ? clock(slotTime(i)) : day(slotTime(i));
	}

	function pick(e: PointerEvent) {
		if (!chart) return;
		const rect = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
		const x = ((e.clientX - rect.left) / rect.width) * BOX.width;
		hover = nearestIndex(chart.values, (x - BOX.padX) / (BOX.width - 2 * BOX.padX));
	}
</script>

<div class="space-y-3">
	<div class="flex items-center justify-between gap-2">
		<p class="text-xs text-gb-text-muted">
			{tr('devices.vpd_avg')}
			<span class="font-semibold" style="color: {CHART_COLORS.vpd}">{vpdAvg !== null ? vpdAvg.toFixed(2) + ' kPa' : '–'}</span>
		</p>
		<div class="flex gap-1">
			{#each RANGES as r}
				<button onclick={() => { range = r; hover = null; }}
					class="px-3 rounded-lg text-xs transition-colors {range === r ? 'bg-gb-green text-gb-bg font-semibold' : 'bg-gb-surface-2 text-gb-text-muted'}"
					style="min-height:32px">{tr(`devices.range_${r}`)}</button>
			{/each}
		</div>
	</div>
	<div class="grid grid-cols-3 gap-2">
		{#each Object.entries(METRICS) as [key, m]}
			<button onclick={() => { metric = key as Metric; hover = null; }}
				class="rounded-lg text-xs transition-colors {metric === key ? 'font-semibold text-gb-text' : 'text-gb-text-muted'} bg-gb-surface-2"
				style="min-height:36px; {metric === key ? `box-shadow: inset 0 -2px 0 ${m.color}` : ''}">{tr(m.label)}</button>
		{/each}
	</div>

	{#if chart?.domain}
		{@const m = METRICS[metric]}
		{@const n = chart.values.length}
		{@const hv = hover !== null ? chart.values[hover] : null}
		<div class="flex items-baseline justify-between text-xs text-gb-text-muted">
			<span>{chart.domain.max.toFixed(m.digits)}{m.unit}</span>
			{#if hover !== null && hv !== null}
				<span><span class="font-semibold" style="color: {m.color}">{hv.toFixed(m.digits)}{m.unit}</span> · {range === '24h' ? '' : day(slotTime(hover)) + ' '}{clock(slotTime(hover))}{#if chart.slots[hover]?.lamp_on === false} · 🌙{:else if chart.slots[hover]?.lamp_on} · 💡 {chart.slots[hover]?.lamp_pct ?? ''}{chart.slots[hover]?.lamp_pct != null ? ' %' : ''}{/if}</span>
			{/if}
		</div>
		<svg viewBox="0 0 {BOX.width} {BOX.height}" class="w-full select-none touch-none" style="height: {BOX.height}px"
			role="img" aria-label="{tr('devices.history')}: {tr(m.label)}"
			onpointerdown={pick} onpointermove={(e) => { if (e.pointerType !== 'mouse' || e.buttons) pick(e); }}
			onpointerleave={() => (hover = null)} onpointercancel={() => (hover = null)}>
			{#each chart.dark as b}
				<rect x={b.x} y={BOX.padTop} width={b.w} height={BOX.height - BOX.padTop - BOX.padBottom} fill={CHART_COLORS.night} opacity="0.13" />
			{/each}
			<line x1={BOX.padX} x2={BOX.width - BOX.padX} y1={BOX.height - BOX.padBottom} y2={BOX.height - BOX.padBottom}
				stroke="currentColor" class="text-gb-border" stroke-width="1" />
			<path d={chart.path} fill="none" stroke={m.color} stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
			{#if hover !== null && hv !== null}
				<line x1={xAt(hover, n, BOX)} x2={xAt(hover, n, BOX)} y1={BOX.padTop} y2={BOX.height - BOX.padBottom} stroke={m.color} stroke-width="1" opacity="0.4" />
				<circle cx={xAt(hover, n, BOX)} cy={yAt(hv, chart.domain, BOX)} r="4" fill={m.color} stroke={CHART_COLORS.bgStroke} stroke-width="2" />
			{/if}
			<text x={BOX.padX} y={BOX.height - 5} font-size="9" class="fill-gb-text-muted">{axisLabel(0)}</text>
			<text x={BOX.width / 2} y={BOX.height - 5} font-size="9" text-anchor="middle" class="fill-gb-text-muted">{axisLabel(Math.floor(n / 2))}</text>
			<text x={BOX.width - BOX.padX} y={BOX.height - 5} font-size="9" text-anchor="end" class="fill-gb-text-muted">{axisLabel(n - 1)}</text>
		</svg>
		<div class="flex items-center justify-between text-xs text-gb-text-muted">
			<span>{chart.domain.min.toFixed(m.digits)}{m.unit}</span>
			{#if chart.dark.length}
				<span class="flex items-center gap-1"><span class="inline-block w-3 h-3 rounded-sm" style="background: {CHART_COLORS.night}; opacity: 0.35"></span>{tr('devices.dark_phase')}</span>
			{/if}
		</div>
	{:else if hist}
		<p class="text-sm text-gb-text-muted py-6 text-center">{tr('devices.history_empty')}</p>
	{:else}
		<div class="h-24 rounded-lg bg-gb-surface-2 animate-pulse"></div>
	{/if}
</div>
