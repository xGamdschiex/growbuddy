<script lang="ts">
	/**
	 * Klima-Verlauf der Pi-Bridge (Temperatur / Luftfeuchte / VPD) mit Zeitraum-Wahl (6 h … 30 T, Veg, Blüte
	 * des Zelt-Grows), Ø-Werten je Zeitraum, Dunkelphasen, Optimalband (wie Pi, nur bei Licht) und Antippen-Wert. Startseite + Tools → Geräte.
	 */
	import { onMount, untrack } from 'svelte';
	import { devicesStore, linkedGrowId } from '$lib/stores/devices';
	import type { DeviceHistory, DevicesState } from '$lib/stores/devices';
	import { growStore } from '$lib/stores/grow';
	import type { GrowState } from '$lib/stores/grow';
	import { roomVPD } from '$lib/data/science';
	import { CHART_COLORS } from '$lib/utils/chart-colors';
	import { bestLevel, bandArea, climateAverages, darkBands, fillGaps, linePath, nearestIndex, stepPath, xAt, yAt, yDomain } from '$lib/utils/devices';
	import type { HistoryRange } from '$lib/utils/devices';
	import { phaseBoundaries, phaseWindow } from '$lib/utils/phase';
	import { bandAt } from '$lib/utils/climate-targets';

	type Metric = 'temp' | 'rh' | 'vpd';
	type Range = HistoryRange | 'veg' | 'bloom';
	type Tr = (key: string, params?: Record<string, string | number>) => string;

	let { dev, tr, compact = false }: { dev: DevicesState; tr: Tr; compact?: boolean } = $props();
	const isCompact = untrack(() => compact); // Größe/Startwert nur beim Anlegen

	const BOX = { width: 320, height: isCompact ? 110 : 150, padX: 10, padTop: 12, padBottom: 20 };
	const METRICS: Record<Metric, { color: string; unit: string; digits: number; label: string }> = {
		temp: { color: CHART_COLORS.temp, unit: '°C', digits: 1, label: 'devices.metric_temp' },
		rh: { color: CHART_COLORS.rh, unit: '%', digits: 1, label: 'devices.metric_rh' },
		vpd: { color: CHART_COLORS.vpd, unit: ' kPa', digits: 2, label: 'devices.metric_vpd' },
	};
	const RANGES: Range[] = ['6h', '12h', '24h', '7d', '30d', 'veg', 'bloom'];

	let range = $state<Range>('24h');
	let metric = $state<Metric>(isCompact ? 'vpd' : 'temp');
	let hist = $state<DeviceHistory | null>(null);
	let hover = $state<number | null>(null);
	let grows = $state<GrowState>({ grows: [], checkins: [] });
	let bridgeId = $derived(dev.bridge?.id ?? null);
	let slot = $derived(Math.floor(dev.now / 300)); // alle 5 min kommt eine neue Zeile
	let histReq = 0;

	onMount(() => growStore.subscribe((v) => (grows = v)));

	// Veg/Blüte: Phasen des Grows, der im Zelt steht
	let tentGrow = $derived.by(() => {
		const active = grows.grows.filter((g) => g.status === 'active');
		const id = linkedGrowId(dev, active.map((g) => g.id));
		return active.find((g) => g.id === id) ?? null;
	});
	let windows = $derived.by(() => {
		if (!tentGrow) return { veg: null, bloom: null };
		const b = phaseBoundaries(tentGrow, grows.checkins);
		const now = slot > 0 ? slot * 300 * 1000 : Date.now(); // auf 5 min gerundet
		return { veg: phaseWindow(b, 'veg', now), bloom: phaseWindow(b, 'bloom', now) };
	});
	// Fenster nur in 5-min-Schritten neu berechnen (sonst lädt jeder 3-s-Poll den Verlauf neu)
	let windowKey = $derived(JSON.stringify(windows));
	// Gewählte Phase nicht (mehr) verfügbar → zurück auf 24 h
	$effect(() => {
		if ((range === 'veg' || range === 'bloom') && !windows[range]) range = '24h';
	});

	$effect(() => {
		const id = bridgeId;
		const r = range;
		void slot;
		void windowKey;
		const w = r === 'veg' || r === 'bloom' ? untrack(() => windows[r]) : null;
		if (!id) {
			hist = null;
			return;
		}
		const my = ++histReq;
		const req = w ? devicesStore.historyBetween(w.fromMs / 1000, w.toMs / 1000) : devicesStore.history(r as HistoryRange);
		req.then((h) => {
			if (my === histReq) hist = h;
		});
	});

	let avg = $derived(climateAverages(hist?.points ?? [], roomVPD));

	let chart = $derived.by(() => {
		if (!hist) return null;
		const slots = fillGaps(hist.points, hist.fromS, hist.toS, hist.bucketS);
		const values = slots.map((p) => {
			if (!p) return null;
			if (metric === 'temp') return p.temp_c;
			if (metric === 'rh') return p.rh;
			return p.temp_c !== null && p.rh !== null ? roomVPD(p.temp_c, p.rh, p.lamp_on) : null;
		});
		// Außenluft (nur °C / %rF): zweite Linie in eigener Farbe, gleiche Achse – Überschneidungen sieht man direkt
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
		const lamp = slots.map((p) => p?.lamp_on ?? null);
		// Optimalband je Zeitpunkt aus der Phase des Zelt-Grows – nur bei Licht (die Zielwerte gelten für die Lichtphase)
		const bounds = tentGrow ? phaseBoundaries(tentGrow, grows.checkins) : [];
		const va = dev.devices.find((x) => x.kind === 'fan')?.vpdAuto ?? null;
		const ramp = va?.ramp ?? null;
		const floor = va?.on ? va.floor : null;
		const h = hist;
		const bands = slots.map((p, i) =>
			p?.lamp_on === true && bounds.length ? bandAt(metric, bounds, (h.fromS + i * h.bucketS) * 1000, ramp, floor) : null,
		);
		// VPD-Ziel (danach regelt der Pi rF-Max): aus dem Verlauf, was wann galt; der letzte Slot bekommt das aktuelle Ziel
		const target = metric === 'vpd' ? (dev.devices.find((x) => x.kind === 'fan')?.vpdMin ?? null) : null;
		const targets = metric === 'vpd' ? slots.map((p) => (typeof p?.vpd_target === 'number' ? p.vpd_target : null)) : [];
		const hasHistory = targets.some((v) => v !== null);
		if (metric === 'vpd' && targets.length && target !== null) {
			// ohne gespeicherten Verlauf (vor SQL v1.7.8) nur kurz am rechten Rand, statt das heutige Ziel über alles zu ziehen
			const tail = hasHistory ? 1 : Math.max(1, Math.round(targets.length * 0.08));
			for (let i = targets.length - tail; i < targets.length; i++) targets[i] = target;
		}
		const domain = yDomain([...values, ...outside, ...bands.flatMap((b) => (b ? [b[0], b[1]] : [])), ...targets]);
		// Hell/Dunkel nur bei Raster ≤ 2 h sinnvoll (gröber verschmiert die Dunkelphasen)
		const dark = hist.bucketS <= 7200 ? darkBands(lamp, BOX) : [];
		return { values, outside, lamp, slots, domain, path: domain ? linePath(values, domain, BOX) : '', outPath: domain && hasOutside ? linePath(outside, domain, BOX) : '', dark, band: domain ? bandArea(bands, domain, BOX) : '', target, targetPath: domain && targets.length ? stepPath(targets, domain, BOX) : '' };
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

	let shortRange = $derived(range === '6h' || range === '12h' || range === '24h');

	function axisLabel(i: number): string {
		return shortRange ? clock(slotTime(i)) : day(slotTime(i));
	}

	function avgOf(k: Metric): string {
		const v = avg[k];
		return v === null ? '–' : v.toFixed(METRICS[k].digits) + METRICS[k].unit;
	}

	function pick(e: PointerEvent) {
		if (!chart) return;
		const rect = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
		const x = ((e.clientX - rect.left) / rect.width) * BOX.width;
		hover = nearestIndex(chart.values, (x - BOX.padX) / (BOX.width - 2 * BOX.padX));
	}
</script>

<div class="space-y-3">
	<div class="grid grid-cols-7 gap-1">
		{#each RANGES as r}
			{@const off = (r === 'veg' || r === 'bloom') && !windows[r]}
			<button onclick={() => { range = r; hover = null; }} disabled={off}
				class="rounded-lg text-xs transition-colors {range === r ? 'bg-gb-green text-gb-bg font-semibold' : 'bg-gb-surface-2 text-gb-text-muted'} {off ? 'opacity-40' : ''}"
				style="min-height:32px">{tr(`devices.range_${r}`)}</button>
		{/each}
	</div>
	<div class="grid grid-cols-3 gap-2">
		{#each Object.entries(METRICS) as [key, m]}
			<button onclick={() => { metric = key as Metric; hover = null; }}
				class="rounded-lg text-xs transition-colors py-1.5 {metric === key ? 'font-semibold text-gb-text' : 'text-gb-text-muted'} bg-gb-surface-2"
				style="min-height:44px; {metric === key ? `box-shadow: inset 0 -2px 0 ${m.color}` : ''}">
				<span class="block">{tr(m.label)}</span>
				<span class="block text-[11px] font-normal tabular-nums" style="color: {m.color}">Ø {avgOf(key as Metric)}</span>
			</button>
		{/each}
	</div>

	{#if chart?.domain}
		{@const m = METRICS[metric]}
		{@const n = chart.values.length}
		{@const hv = hover !== null ? chart.values[hover] : null}
		{@const ho = hover !== null ? chart.outside[hover] : null}
		<div class="flex items-baseline justify-between text-xs text-gb-text-muted">
			<span>{chart.domain.max.toFixed(m.digits)}{m.unit}</span>
			{#if chart.target !== null && (hover === null || hv === null)}
				<span>{tr('devices.vpd_target_now', { target: chart.target.toFixed(2) })}</span>
			{/if}
			{#if hover !== null && hv !== null}
				<span><span class="font-semibold" style="color: {m.color}">{hv.toFixed(m.digits)}{m.unit}</span>{#if ho !== null} · <span style="color: {CHART_COLORS.outdoor}">{tr(metric === 'vpd' ? 'devices.vpd_max_short' : 'devices.outside_short')} {ho.toFixed(m.digits)}{m.unit}</span>{/if} · {shortRange ? '' : day(slotTime(hover)) + ' '}{clock(slotTime(hover))}{#if chart.slots[hover]?.lamp_on === false} · 🌙{:else if chart.slots[hover]?.lamp_on} · 💡 {chart.slots[hover]?.lamp_pct ?? ''}{chart.slots[hover]?.lamp_pct != null ? ' %' : ''}{/if}</span>
			{/if}
		</div>
		<svg viewBox="0 0 {BOX.width} {BOX.height}" class="w-full select-none touch-none" style="height: {BOX.height}px"
			role="img" aria-label="{tr('devices.history')}: {tr(m.label)}"
			onpointerdown={pick} onpointermove={(e) => { if (e.pointerType !== 'mouse' || e.buttons) pick(e); }}
			onpointerleave={() => (hover = null)} onpointercancel={() => (hover = null)}>
			{#each chart.dark as b}
				<rect x={b.x} y={BOX.padTop} width={b.w} height={BOX.height - BOX.padTop - BOX.padBottom} fill={CHART_COLORS.night} opacity="0.13" />
			{/each}
			{#if chart.band}
				<path d={chart.band} fill={CHART_COLORS.vpd} opacity="0.14" />
			{/if}
			{#if chart.targetPath}
				<path d={chart.targetPath} fill="none" stroke={CHART_COLORS.textOnDark} stroke-width="1" stroke-dasharray="4 3" opacity="0.6" />
			{/if}
			<line x1={BOX.padX} x2={BOX.width - BOX.padX} y1={BOX.height - BOX.padBottom} y2={BOX.height - BOX.padBottom}
				stroke="currentColor" class="text-gb-border" stroke-width="1" />
			{#if chart.outPath}
				<path d={chart.outPath} fill="none" stroke={CHART_COLORS.outdoor} stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" opacity="0.9" />
			{/if}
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
	{:else if hist}
		<p class="text-sm text-gb-text-muted py-6 text-center">{tr('devices.history_empty')}</p>
	{:else}
		<div class="h-24 rounded-lg bg-gb-surface-2 animate-pulse"></div>
	{/if}
</div>
