<script lang="ts">
	/**
	 * RangeMeter — horizontaler Balken mit markierter Optimal-Zone + gleitendem Marker.
	 * Für Live-Werte (VPD/DLI): der Marker gleitet beim Ziehen (transition), kein Count-up.
	 * Marker-Farbe: in der Zone grün, darunter blau (zu niedrig), darüber rot (zu hoch).
	 */
	interface Props {
		value: number;
		min: number;
		max: number;
		zoneMin: number;
		zoneMax: number;
		unit?: string;
		decimals?: number;
	}
	let { value, min, max, zoneMin, zoneMax, unit = '', decimals = 1 }: Props = $props();

	const clampPct = (v: number) => Math.max(0, Math.min(100, ((v - min) / (max - min)) * 100));
	let markerPct = $derived(clampPct(value));
	let zoneLeft = $derived(clampPct(zoneMin));
	let zoneWidth = $derived(Math.max(0, clampPct(zoneMax) - clampPct(zoneMin)));
	let markerColor = $derived(value < zoneMin ? '#3b82f6' : value > zoneMax ? '#ef4444' : '#22c55e');

	const fmt = (v: number) => (Number.isInteger(v) ? String(v) : v.toFixed(decimals));
</script>

<div class="pt-3 pb-0.5">
	<div class="relative h-2.5 rounded-full bg-gb-bg">
		<!-- Optimal-Zone -->
		<div
			class="absolute inset-y-0 rounded-full transition-all duration-300"
			style="left:{zoneLeft}%;width:{zoneWidth}%;background:rgba(34,197,94,0.3)"
		></div>
		<!-- Marker (gleitet beim Ziehen) -->
		<div
			class="absolute w-1.5 rounded-full transition-all duration-300"
			style="top:-3px;height:16px;left:calc({markerPct}% - 3px);background:{markerColor};box-shadow:0 0 0 2px var(--color-gb-surface)"
		></div>
	</div>
	<div class="flex justify-between text-[10px] text-gb-text-muted mt-2">
		<span>{fmt(min)}{unit}</span>
		<span class="text-gb-green font-medium">{fmt(zoneMin)}–{fmt(zoneMax)}{unit}</span>
		<span>{fmt(max)}{unit}</span>
	</div>
</div>
