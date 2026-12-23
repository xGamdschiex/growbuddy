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
	import { roomVPD } from '$lib/data/science';
	import { CHART_COLORS } from '$lib/utils/chart-colors';
	import { bestLevel, bandArea, darkBands, fillGaps, linePath, stepPath, yDomain } from '$lib/utils/devices';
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
	let growFromS = $derived(Math.floor(new Date(grow.started_at).getTime() / 1000));
	let growToS = $derived(Math.floor((grow.harvested_at ? new Date(grow.harvested_at).getTime() : Date.now()) / 1000));
	let bounds = $derived(phaseBoundaries(grow, checkins));

	// v1.7.9: Zeitraum wählbar. Kurze Zeiträume zählen ab Grow-Ende (laufend = jetzt), Phasen aus den Phasengrenzen.
	type Range = '6h' | '12h' | '24h' | '48h' | '7d' | '14d' | '30d' | 'veg' | 'bloom' | 'all';
	const RANGES: { k: Range; l: string; s?: number }[] = [
		{ k: '6h', l: '6 h', s: 6 * 3600 }, { k: '12h', l: '12 h', s: 12 * 3600 }, { k: '24h', l: '24 h', s: 86400 },
		{ k: '48h', l: '48 h', s: 2 * 86400 }, { k: '7d', l: '7 T', s: 7 * 86400 }, { k: '14d', l: '14 T', s: 14 * 86400 },
		{ k: '30d', l: '30 T', s: 30 * 86400 }, { k: 'veg', l: 'Veg' }, { k: 'bloom', l: 'Blüte' }, { k: 'all', l: 'Gesamt' },
	];
	let range = $state<Range>('7d');
	function windowFor(r: Range): { from: number; to: number } | null {
		const def = RANGES.find((x) => x.k === r);
		if (def?.s) return { from: Math.max(growFromS, growToS - def.s), to: growToS };
		if (r === 'all') return { from: growFromS, to: growToS };
		const sorted = [...bounds].sort((a, b) => a.start_ms - b.start_ms);
		const want = r === 'veg' ? ['Veg'] : ['Bloom', 'Flush'];
		const i = sorted.findIndex((b) => want.includes(b.phase));
		if (i < 0) return null;
		const from = Math.max(growFromS, Math.floor(sorted[i].start_ms / 1000));
		const next = r === 'veg' ? sorted.slice(i + 1).find((b) => b.phase !== 'Veg') : undefined;
		const to = Math.min(growToS, next ? Math.floor(next.start_ms / 1000) : growToS);
		return to > from ? { from, to } : null;
	}
	let req = 0;

	$effect(() => {
		if (!relevant) return;
		const w = windowFor(range);
		const my = ++req;
		if (!w) { hist = null; loaded = true; return; }
		devicesStore.historyBetween(w.from, w.to).then((h) => {
			if (my !== req) return;
			hist = h;
			loaded = true;
		});
	});

	// Ø im Zeitraum: Lichtphase (Temp/rF/VPD), Nacht-Temp, Anteil VPD im Sollband (Licht an)
	let summary = $derived.by(() => {
		if (!hist?.points.length) return null;
		const va = dev.devices.find((x) => x.kind === 'fan')?.vpdAuto ?? null;
		let t = 0, tn = 0, rh = 0, rhn = 0, v = 0, vn = 0, nt = 0, ntn = 0, ok = 0, rated = 0;
		for (const p of hist.points) {
			if (p.lamp_on === false) { if (p.temp_c !== null) { nt += p.temp_c; ntn++; } continue; }
			if (p.temp_c !== null) { t += p.temp_c; tn++; }
			if (p.rh !== null) { rh += p.rh; rhn++; }
			if (p.temp_c !== null && p.rh !== null) {
				const x = roomVPD(p.temp_c, p.rh, p.lamp_on);
				v += x; vn++;
				const b = bandAt('vpd', bounds, (p.t + hist.bucketS / 2) * 1000, va?.ramp ?? null);
				if (b) { rated++; if (x >= b[0] && x <= b[1]) ok++; }
			}
		}
		return { temp: tn ? t / tn : null, rh: rhn ? rh / rhn : null, vpd: vn ? v / vn : null, night: ntn ? nt / ntn : null, ok: rated ? Math.round((ok / rated) * 100) : null };
	});
	const short = (r: Range) => r === '6h' || r === '12h' || r === '24h' || r === '48h';
	function axisLabel(sec: number): string {
		const d = new Date(sec * 1000);
		return short(range)
			? d.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' })
			: d.toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit' });
	}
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
			return p.temp_c !== null && p.rh !== null ? roomVPD(p.temp_c, p.rh, p.lamp_on) : null;
		});
		// Optimalband je Zeitpunkt (Phase des Grows; bei feinem Raster nur bei Licht) + VPD-Ziel, wie es galt
		const fine = hist.bucketS <= 7200;
		const va = dev.devices.find((x) => x.kind === 'fan')?.vpdAuto ?? null;
		const h = hist;
		const bands = slots.map((p, i) =>
			p && (!fine || p.lamp_on === true) ? bandAt(metric, bounds, (h.fromS + i * h.bucketS) * 1000, va?.ramp ?? null) : null,
		);
		const targets = metric === 'vpd' ? slots.map((p) => (typeof p?.vpd_target === 'number' ? p.vpd_target : null)) : [];
		// Außenluft (nur °C / %rF) als zweite Linie
		const fanDev = dev.devices.find((x) => x.kind === 'fan');
		const minLevel = fanDev?.fanReg?.min ?? 25;
		const maxLevel = fanDev?.fanReg?.max ?? 60;
		const vpdGoal = fanDev?.vpdMin ?? null;
		const outKey = metric === 'temp' ? 'out_temp_c' : metric === 'rh' ? 'out_rh' : null;
		// VPD: bei der voraussichtlich besten Lüfterstufe erwartet (Abstand innen–außen ∝ 1/Luftmenge)
		const outside = slots.map((p) => {
			if (!p) return null;
			if (metric === 'vpd') return p.temp_c !== null && p.rh !== null && typeof p.out_temp_c === 'number' && typeof p.out_rh === 'number' && p.fan_pct ? (bestLevel(p.temp_c, p.rh, p.out_temp_c, p.out_rh, p.fan_pct, minLevel, maxLevel, p.vpd_target ?? vpdGoal, (t, rh) => roomVPD(t, rh, p.lamp_on))?.vpd ?? null) : null;
			return outKey && typeof p[outKey] === 'number' ? (p[outKey] as number) : null;
		});
		const hasOutside = outside.some((v) => v !== null);
		const domain = yDomain([...values, ...outside, ...bands.flatMap((b) => (b ? [b[0], b[1]] : [])), ...targets]);
		// Hell/Dunkel nur bei Raster ≤ 2 h sinnvoll (gröber verschmiert die 4–12-h-Dunkelphasen)
		const dark = hist.bucketS <= 7200 ? darkBands(slots.map((p) => p?.lamp_on ?? null), BOX) : [];
		return domain
			? { domain, path: linePath(values, domain, BOX), outPath: hasOutside ? linePath(outside, domain, BOX) : '', dark, band: bandArea(bands, domain, BOX), target: stepPath(targets, domain, BOX) }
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

{#if relevant && loaded}
	<div class="space-y-2">
		<h2 class="t-section">📡 {tr('growclimate.title')}</h2>
		<div class="bg-gb-surface rounded-xl p-4 space-y-3">
			<div class="flex flex-wrap gap-1.5">
				{#each RANGES as r}
					{@const off = !windowFor(r.k)}
					<button type="button" onclick={() => (range = r.k)} disabled={off}
						class="px-2.5 rounded-lg text-xs {range === r.k ? 'bg-gb-green text-gb-bg font-semibold' : 'bg-gb-surface-2 text-gb-text-muted'} {off ? 'opacity-40' : ''}"
						style="min-height:32px">{r.l}</button>
				{/each}
			</div>
			{#if summary}
				<div class="grid grid-cols-4 gap-2 text-center">
					<div><p class="text-[10px] text-gb-text-muted">Ø °C</p><p class="text-sm font-bold tabular-nums">{fmt(summary.temp, 1)}</p></div>
					<div><p class="text-[10px] text-gb-text-muted">Ø % rF</p><p class="text-sm font-bold tabular-nums">{fmt(summary.rh, 1)}</p></div>
					<div><p class="text-[10px] text-gb-text-muted">Ø VPD</p><p class="text-sm font-bold tabular-nums">{fmt(summary.vpd, 2)}</p></div>
					<div><p class="text-[10px] text-gb-text-muted">im Soll</p><p class="text-sm font-bold tabular-nums {summary.ok === null ? '' : summary.ok >= 70 ? 'text-gb-green' : summary.ok >= 40 ? 'text-gb-warning' : 'text-gb-danger'}">{summary.ok !== null ? `${summary.ok} %` : '–'}</p></div>
				</div>
				<p class="text-[10px] text-gb-text-muted -mt-1">Ø bei Licht an{summary.night !== null ? ` · Nacht Ø ${summary.night.toFixed(1)} °C` : ''}</p>
			{/if}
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
						{#if hist && b.start_ms / 1000 > hist.fromS && b.start_ms / 1000 < hist.toS}
							<line x1={xOf(b.start_ms)} x2={xOf(b.start_ms)} y1={BOX.padTop} y2={BOX.height - BOX.padBottom} stroke="currentColor" class="text-gb-border" stroke-dasharray="3 3" />
							<text x={xOf(b.start_ms) + 3} y={BOX.padTop + 8} font-size="8" class="fill-gb-text-muted">{b.phase}</text>
						{/if}
					{/each}
					{#if chart.outPath}
						<path d={chart.outPath} fill="none" stroke={CHART_COLORS.outdoor} stroke-width="1.3" stroke-linejoin="round" opacity="0.9" />
					{/if}
					<path d={chart.path} fill="none" stroke={m.color} stroke-width="1.6" stroke-linejoin="round" />
				</svg>
				{#if hist}<div class="flex justify-between text-[10px] text-gb-text-muted -mt-1"><span>{axisLabel(hist.fromS)}</span><span>{axisLabel(hist.toS)}</span></div>{/if}
				<div class="flex items-center justify-between text-xs text-gb-text-muted">
					<span>{chart.domain.min.toFixed(m.digits)}{m.unit}</span>
					<span class="flex items-center gap-3">
						{#if chart.outPath}
							<span class="flex items-center gap-1"><span class="inline-block w-3 h-0.5 rounded" style="background: {m.color}"></span>{tr('devices.tent_short')}</span>
							<span class="flex items-center gap-1"><span class="inline-block w-3 h-0.5 rounded" style="background: {CHART_COLORS.outdoor}"></span>{tr(metric === 'vpd' ? 'devices.vpd_max_short' : 'devices.outside_short')}</span>
						{/if}
						{#if chart.band}
							<span class="flex items-center gap-1"><span class="inline-block w-3 h-3 rounded-sm" style="background: {CHART_COLORS.vpd}; opacity: 0.35"></span>{tr('devices.optimal_band')}</span>
						{/if}
						{#if chart.dark.length}
							<span class="flex items-center gap-1"><span class="inline-block w-3 h-3 rounded-sm" style="background: {CHART_COLORS.night}; opacity: 0.35"></span>{tr('devices.dark_short')}</span>
						{/if}
					</span>
				</div>
			{:else}
				<p class="text-sm text-gb-text-muted text-center py-6">Keine Messwerte in diesem Zeitraum.</p>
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
