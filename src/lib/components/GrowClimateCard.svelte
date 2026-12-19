<script lang="ts">
	/**
	 * Zelt-Klima über die ganze Grow-Dauer (Pi-Sensor) – Verlauf mit Phasengrenzen + Auswertung je Phase
	 * (Ø Temp/RH/VPD, VPD im Optimalband, Lichtstunden). Auch als Ernte-Bericht für abgeschlossene Grows.
	 */
	import { onMount } from 'svelte';
	import { t } from '$lib/i18n';
	import { devicesStore, INITIAL_DEVICES_STATE, linkedGrowId } from '$lib/stores/devices';
	import type { DeviceHistory, DevicesState } from '$lib/stores/devices';
	import { activeGrows } from '$lib/stores/grow';
	import type { CheckIn, Grow } from '$lib/stores/grow';
	import { phaseBoundaries } from '$lib/utils/phase';
	import { growClimateStats } from '$lib/utils/grow-climate';
	import { calcVPD } from '$lib/data/science';
	import { CHART_COLORS } from '$lib/utils/chart-colors';
	import { bandArea, darkBands, fillGaps, linePath, stepPath, yDomain } from '$lib/utils/devices';
	import { bandAt } from '$lib/utils/climate-targets';

	type Tr = (key: string, params?: Record<string, string | number>) => string;
	type Metric = 'temp' | 'rh' | 'vpd';
	let { grow, checkins, showTable = true }: { grow: Grow; checkins: CheckIn[]; showTable?: boolean } = $props();

	let tr = $state<Tr>((k) => k);
	let dev = $state<DevicesState>(INITIAL_DEVICES_STATE);
	let active = $state<Grow[]>([]);
	let hist = $state<DeviceHistory | null>(null);
	let loaded = $state(false);
	let metric = $state<Metric>('vpd');

	onMount(() => {
		const subs = [
			t.subscribe((v) => (tr = v)),
			devicesStore.subscribe((v) => (dev = v)),
			activeGrows.subscribe((v) => (active = v)),
			devicesStore.start(),
		];
		return () => subs.forEach((u) => u());
	});

	let isTentGrow = $derived(linkedGrowId(dev, active.map((g) => g.id)) === grow.id);
	// Laufender Grow: nur wenn er im Zelt steht. Abgeschlossener Grow: zeigen, falls es Messwerte im Zeitraum gibt.
	let relevant = $derived(dev.gate === 'ok' && !!dev.bridge && (isTentGrow || grow.status !== 'active'));
	let fromS = $derived(Math.floor(new Date(grow.started_at).getTime() / 1000));
	let toS = $derived(Math.floor((grow.harvested_at ? new Date(grow.harvested_at).getTime() : Date.now()) / 1000));
	let req = 0;

	$effect(() => {
		if (!relevant) return;
		const f = fromS, to = toS;
		const my = ++req;
		devicesStore.historyBetween(f, to).then((h) => {
			if (my !== req) return;
			hist = h;
			loaded = true;
		});
	});

	let bounds = $derived(phaseBoundaries(grow, checkins));
	let stats = $derived(hist ? growClimateStats(hist.points, bounds) : []);
	const BOX = { width: 320, height: 130, padX: 10, padTop: 10, padBottom: 18 };
	const METRICS: Record<Metric, { color: string; label: string; digits: number; unit: string }> = {
		temp: { color: CHART_COLORS.temp, label: 'devices.metric_temp', digits: 1, unit: '°C' },
		rh: { color: CHART_COLORS.rh, label: 'devices.metric_rh', digits: 1, unit: '%' },
		vpd: { color: CHART_COLORS.vpd, label: 'devices.metric_vpd', digits: 2, unit: ' kPa' },
	};
	let chart = $derived.by(() => {
		if (!hist || !hist.points.length) return null;
		const slots = fillGaps(hist.points, hist.fromS, hist.toS, hist.bucketS);
		const values = slots.map((p) => {
			if (!p) return null;
			if (metric === 'temp') return p.temp_c;
			if (metric === 'rh') return p.rh;
			return p.temp_c !== null && p.rh !== null ? calcVPD(p.temp_c, p.rh) : null;
		});
		// Optimalband je Zeitpunkt (Phase des Grows; bei feinem Raster nur bei Licht) + VPD-Ziel, wie es galt
		const fine = hist.bucketS <= 7200;
		const va = dev.devices.find((x) => x.kind === 'fan')?.vpdAuto ?? null;
		const h = hist;
		const bands = slots.map((p, i) =>
			p && (!fine || p.lamp_on === true) ? bandAt(metric, bounds, (h.fromS + i * h.bucketS) * 1000, va?.ramp ?? null) : null,
		);
		const targets = metric === 'vpd' ? slots.map((p) => (typeof p?.vpd_target === 'number' ? p.vpd_target : null)) : [];
		const domain = yDomain([...values, ...bands.flatMap((b) => (b ? [b[0], b[1]] : [])), ...targets]);
		// Hell/Dunkel nur bei Raster ≤ 2 h sinnvoll (gröber verschmiert die 4–12-h-Dunkelphasen)
		const dark = hist.bucketS <= 7200 ? darkBands(slots.map((p) => p?.lamp_on ?? null), BOX) : [];
		return domain
			? { domain, path: linePath(values, domain, BOX), dark, band: bandArea(bands, domain, BOX), target: stepPath(targets, domain, BOX) }
			: null;
	});

	function xOf(ms: number): number {
		if (!hist) return 0;
		const f = (ms / 1000 - hist.fromS) / (hist.toS - hist.fromS);
		return BOX.padX + Math.min(1, Math.max(0, f)) * (BOX.width - 2 * BOX.padX);
	}

	function fmt(v: number | null, d: number): string {
		return v === null ? '–' : v.toFixed(d);
	}
</script>

{#if relevant && loaded && hist && hist.points.length > 0}
	<div class="space-y-2">
		<h2 class="t-section">📡 {tr('growclimate.title')}</h2>
		<div class="bg-gb-surface rounded-xl p-4 space-y-3">
			<div class="grid grid-cols-3 gap-2">
				{#each Object.entries(METRICS) as [key, m]}
					<button onclick={() => (metric = key as Metric)}
						class="rounded-lg text-xs bg-gb-surface-2 {metric === key ? 'font-semibold text-gb-text' : 'text-gb-text-muted'}"
						style="min-height:36px; {metric === key ? `box-shadow: inset 0 -2px 0 ${m.color}` : ''}">{tr(m.label)}</button>
				{/each}
			</div>
			{#if chart}
				{@const m = METRICS[metric]}
				<div class="flex justify-between text-xs text-gb-text-muted"><span>{chart.domain.max.toFixed(m.digits)}{m.unit}</span></div>
				<svg viewBox="0 0 {BOX.width} {BOX.height}" class="w-full" style="height:{BOX.height}px" role="img" aria-label={tr('growclimate.title')}>
					{#each chart.dark as d}
						<rect x={d.x} y={BOX.padTop} width={d.w} height={BOX.height - BOX.padTop - BOX.padBottom} fill={CHART_COLORS.night} opacity="0.13" />
					{/each}
					{#if chart.band}
						<path d={chart.band} fill={CHART_COLORS.vpd} opacity="0.14" />
					{/if}
					{#if chart.target}
						<path d={chart.target} fill="none" stroke={CHART_COLORS.textOnDark} stroke-width="1" stroke-dasharray="4 3" opacity="0.6" />
					{/if}
					{#each bounds as b}
						{#if b.start_ms / 1000 > hist.fromS && b.start_ms / 1000 < hist.toS}
							<line x1={xOf(b.start_ms)} x2={xOf(b.start_ms)} y1={BOX.padTop} y2={BOX.height - BOX.padBottom} stroke="currentColor" class="text-gb-border" stroke-dasharray="3 3" />
							<text x={xOf(b.start_ms) + 3} y={BOX.padTop + 8} font-size="8" class="fill-gb-text-muted">{b.phase}</text>
						{/if}
					{/each}
					<path d={chart.path} fill="none" stroke={m.color} stroke-width="1.6" stroke-linejoin="round" />
				</svg>
				<div class="flex items-center justify-between text-xs text-gb-text-muted">
					<span>{chart.domain.min.toFixed(m.digits)}{m.unit}</span>
					<span class="flex items-center gap-3">
						{#if chart.band}
							<span class="flex items-center gap-1"><span class="inline-block w-3 h-3 rounded-sm" style="background: {CHART_COLORS.vpd}; opacity: 0.35"></span>{tr('devices.optimal_band')}</span>
						{/if}
						{#if chart.dark.length}
							<span class="flex items-center gap-1"><span class="inline-block w-3 h-3 rounded-sm" style="background: {CHART_COLORS.night}; opacity: 0.35"></span>{tr('devices.dark_short')}</span>
						{/if}
					</span>
				</div>
			{/if}
			{#if showTable}
			<div class="overflow-x-auto">
				<table class="w-full text-xs tabular-nums">
					<thead class="text-gb-text-muted">
						<tr><th class="text-left font-medium py-1">{tr('growclimate.phase')}</th><th class="font-medium">°C</th><th class="font-medium">% rF</th><th class="font-medium">VPD</th><th class="font-medium">{tr('growclimate.in_range')}</th><th class="font-medium">{tr('growclimate.light')}</th></tr>
					</thead>
					<tbody>
						{#each stats as s}
							<tr class="border-t border-gb-border">
								<td class="py-1.5 font-medium">{s.phase}</td>
								<td class="text-center">{fmt(s.temp, 1)}</td>
								<td class="text-center">{fmt(s.rh, 1)}</td>
								<td class="text-center">{fmt(s.vpd, 2)}</td>
								<td class="text-center {s.vpdInRange === null ? '' : s.vpdInRange >= 0.7 ? 'text-gb-green' : s.vpdInRange >= 0.4 ? 'text-gb-warning' : 'text-gb-danger'}">{s.vpdInRange === null ? '–' : `${Math.round(s.vpdInRange * 100)} %`}</td>
								<td class="text-center">{s.lightHours === null ? '–' : `${s.lightHours.toFixed(1)} h`}</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
			<p class="text-[11px] text-gb-text-muted">{tr('growclimate.note')}</p>
			{/if}
		</div>
	</div>
{/if}
