<script lang="ts">
	/**
	 * FeedCurve — EC-Verlauf über die Wochen der aktuellen Phase.
	 *
	 * Zeigt dem User auf einen Blick die Aufbau→Peak→Flush-Kurve des gewählten
	 * Schemas statt Woche-für-Woche durchzuklicken ("Überblick beim Wochen-Durchgehen").
	 * Jeder Punkt ist nach Intensität eingefärbt (Aufbau/Wachstum/Klon = blau,
	 * Peak = grün, Flush = amber). Die aktuelle Woche ist hervorgehoben; Tippen
	 * auf eine Woche springt direkt dorthin.
	 *
	 * Rein präsentational — Datenpunkte liefert die Calc-Page (ein calculate()-Call
	 * pro Woche mit identischem Tag + total_weeks, daher deckungsgleich mit dem
	 * großen EC-Soll-Wert oben).
	 */
	interface TrendPoint {
		week: number;
		ec: number;
		factor: number;
		label: string;
	}
	interface Props {
		points: TrendPoint[];
		currentWeek: number;
		unit?: string;
		/** Welche Kennzahl plotten: 'ec' (EC-Soll) oder 'factor' (Dünge-Faktor %). */
		metric?: 'ec' | 'factor';
		onSelect?: (week: number) => void;
	}
	let { points, currentWeek, unit = '', metric = 'ec', onSelect }: Props = $props();

	const val = (p: TrendPoint) => (metric === 'factor' ? p.factor : p.ec);

	const W = 320;
	const H = 110;
	const PADDING = 14;
	const PADDING_TOP = 22;
	const PADDING_BOTTOM = 20;

	// Intensitäts-Farben — Hex (CSS-vars sind in SVG-Attributen unhandlich),
	// spiegeln die @theme-Tokens aus app.css.
	const LABEL_COLOR: Record<string, string> = {
		Flush: '#f59e0b', // gb-warning
		Peak: '#22c55e', // gb-green
		Aufbau: '#3b82f6', // gb-info
		Wachstum: '#3b82f6', // gb-info
		Klon: '#84cc16', // gb-nutrient
	};
	const DEFAULT_COLOR = '#a855f7'; // gb-accent
	function colorFor(label: string): string {
		return LABEL_COLOR[label] ?? DEFAULT_COLOR;
	}

	let bounds = $derived.by(() => {
		if (points.length === 0) return { min: 0, max: 1, range: 1 };
		const vals = points.map(val);
		let min = Math.min(...vals);
		let max = Math.max(...vals);
		const pad = (max - min) * 0.15 || max * 0.1 || 1;
		min = Math.max(0, min - pad);
		max = max + pad;
		return { min, max, range: max - min || 1 };
	});

	let pts = $derived.by(() => {
		const n = points.length;
		if (n < 2) return [];
		const w = W - PADDING * 2;
		const h = H - PADDING_TOP - PADDING_BOTTOM;
		return points.map((p, i) => {
			const v = val(p);
			return {
				...p,
				v,
				x: PADDING + (i / (n - 1)) * w,
				y: PADDING_TOP + h - ((v - bounds.min) / bounds.range) * h,
			};
		});
	});

	let areaPath = $derived.by(() => {
		if (pts.length < 2) return '';
		const baseY = H - PADDING_BOTTOM;
		let d = `M ${pts[0].x},${pts[0].y}`;
		for (let i = 1; i < pts.length; i++) d += ` L ${pts[i].x},${pts[i].y}`;
		d += ` L ${pts[pts.length - 1].x},${baseY} L ${pts[0].x},${baseY} Z`;
		return d;
	});

	// Liniensegmente nach Intensität des Zielpunkts einfärben (zeigt wo Peak/Flush liegt).
	let segments = $derived.by(() => {
		const out: { x1: number; y1: number; x2: number; y2: number; color: string }[] = [];
		for (let i = 1; i < pts.length; i++) {
			out.push({ x1: pts[i - 1].x, y1: pts[i - 1].y, x2: pts[i].x, y2: pts[i].y, color: colorFor(pts[i].label) });
		}
		return out;
	});

	let bandW = $derived(pts.length >= 2 ? pts[1].x - pts[0].x : W - PADDING * 2);
	let current = $derived(pts.find((p) => p.week === currentWeek) ?? null);

	function fmt(v: number): string {
		if (metric === 'factor') return Math.round(v).toString();
		if (v >= 100) return Math.round(v).toString();
		if (v >= 10) return v.toFixed(1);
		return v.toFixed(2);
	}
</script>

{#if pts.length >= 2}
	<svg viewBox="0 0 {W} {H}" class="w-full select-none" style="height:{H}px" role="img" aria-label="EC-Verlauf über die Wochen">
		<defs>
			<linearGradient id="fc-area" x1="0" x2="0" y1="0" y2="1">
				<stop offset="0%" stop-color={DEFAULT_COLOR} stop-opacity="0.2" />
				<stop offset="100%" stop-color={DEFAULT_COLOR} stop-opacity="0" />
			</linearGradient>
		</defs>

		<!-- Aktuelle Woche: Band-Highlight + Führungslinie -->
		{#if current}
			<rect
				x={Math.max(0, current.x - bandW / 2)}
				y={PADDING_TOP - 8}
				width={bandW}
				height={H - PADDING_TOP - PADDING_BOTTOM + 8}
				fill="#ffffff"
				opacity="0.05"
				rx="3"
			/>
			<line
				x1={current.x}
				x2={current.x}
				y1={PADDING_TOP - 8}
				y2={H - PADDING_BOTTOM}
				stroke={colorFor(current.label)}
				stroke-width="1"
				stroke-dasharray="3 3"
				opacity="0.6"
			/>
		{/if}

		<path d={areaPath} fill="url(#fc-area)" />

		{#each segments as s}
			<line x1={s.x1} y1={s.y1} x2={s.x2} y2={s.y2} stroke={s.color} stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" />
		{/each}

		{#each pts as p, i}
			{#if p.week === currentWeek}
				{@const anchor = i === 0 ? 'start' : i === pts.length - 1 ? 'end' : 'middle'}
				{@const lx = i === 0 ? Math.max(2, p.x - 4) : i === pts.length - 1 ? Math.min(W - 2, p.x + 4) : p.x}
				<text x={lx} y={PADDING_TOP - 10} text-anchor={anchor} font-size="10" font-weight="700" fill={colorFor(p.label)}>
					{fmt(p.v)}{unit ? ' ' + unit : ''}
				</text>
				<circle cx={p.x} cy={p.y} r="5.5" fill={colorFor(p.label)} stroke="#0a0a0a" stroke-width="2" />
			{:else}
				<circle cx={p.x} cy={p.y} r="3" fill={colorFor(p.label)} opacity="0.85" />
			{/if}
		{/each}

		<!-- Wochen-Labels -->
		{#each pts as p}
			<text
				x={p.x}
				y={H - 5}
				text-anchor="middle"
				font-size="9"
				fill={p.week === currentWeek ? colorFor(p.label) : '#a3a3a3'}
				font-weight={p.week === currentWeek ? '700' : '400'}>W{p.week}</text
			>
		{/each}

		<!-- Tap-Targets pro Woche (springt zur Woche) -->
		{#if onSelect}
			<!-- svelte-ignore a11y_click_events_have_key_events -->
			<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
			{#each pts as p}
				<rect
					x={Math.max(0, p.x - bandW / 2)}
					y="0"
					width={bandW}
					height={H}
					fill="transparent"
					style="cursor:pointer"
					role="button"
					tabindex="-1"
					aria-label={`Zu Woche ${p.week} springen`}
					onclick={() => onSelect?.(p.week)}
				/>
			{/each}
		{/if}
	</svg>
{/if}
