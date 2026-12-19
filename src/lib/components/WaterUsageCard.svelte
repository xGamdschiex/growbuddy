<script lang="ts">
	/**
	 * Wasser-Verlauf (v1.7.9): Balken = Liter je Gabe/Tankfüllung (zeitlich richtig verteilt),
	 * Linie = Verbrauch L/Tag seit der vorigen Gabe. Darunter Ø je Phase und die Gaben als Liste.
	 */
	import type { CheckIn } from '$lib/stores/grow';
	import { waterEntries, perDayByPhase } from '$lib/utils/water-usage';
	import { CHART_COLORS } from '$lib/utils/chart-colors';

	let { checkins, plants = 0 }: { checkins: CheckIn[]; plants?: number } = $props();

	let entries = $derived(waterEntries(checkins));
	let phases = $derived(perDayByPhase(entries));
	let total = $derived(entries.reduce((s, e) => s + e.liters, 0));
	let showAll = $state(false);
	let list = $derived([...entries].reverse().slice(0, showAll ? entries.length : 6));
	let recentRate = $derived.by(() => {
		const r = entries.filter((e) => e.perDay !== null).slice(-3);
		const d = r.reduce((s, e) => s + (e.gapDays ?? 0), 0);
		return d > 0 ? r.reduce((s, e) => s + e.liters, 0) / d : null;
	});

	const W = 320, H = 120, PX = 8, PT = 14, PB = 16;
	let chart = $derived.by(() => {
		if (entries.length < 2) return null;
		const t0 = entries[0].t, t1 = Math.max(entries[entries.length - 1].t, t0 + 1);
		const maxL = Math.max(...entries.map((e) => e.liters));
		const rates = entries.map((e) => e.perDay).filter((x): x is number => x !== null);
		const maxR = rates.length ? Math.max(...rates) : 1;
		const x = (t: number) => PX + ((t - t0) / (t1 - t0)) * (W - 2 * PX);
		const yL = (l: number) => H - PB - (l / maxL) * (H - PT - PB);
		const yR = (r: number) => H - PB - (r / (maxR * 1.15)) * (H - PT - PB);
		const bw = Math.max(3, Math.min(14, (W - 2 * PX) / entries.length - 2));
		const bars = entries.map((e) => ({ x: x(e.t) - bw / 2, y: yL(e.liters), w: bw, h: H - PB - yL(e.liters), nut: e.nutrients }));
		const line = entries.filter((e) => e.perDay !== null).map((e) => `${x(e.t).toFixed(1)},${yR(e.perDay as number).toFixed(1)}`).join(' ');
		return { bars, line, maxL, maxR, from: t0, to: t1 };
	});

	const fmtDate = (t: number) => new Date(t).toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit' });
</script>

{#if entries.length > 0}
	<div class="bg-gb-surface rounded-xl p-3 space-y-3">
		<div class="grid grid-cols-3 gap-2 text-center">
			<div>
				<p class="text-[10px] text-gb-text-muted uppercase tracking-wide">Gesamt</p>
				<p class="text-base font-bold text-gb-info tabular-nums">{total.toFixed(0)} L</p>
			</div>
			<div>
				<p class="text-[10px] text-gb-text-muted uppercase tracking-wide">Verbrauch zuletzt</p>
				<p class="text-base font-bold tabular-nums">{recentRate !== null ? `${recentRate.toFixed(1)} L/T` : '–'}</p>
			</div>
			<div>
				<p class="text-[10px] text-gb-text-muted uppercase tracking-wide">je Pflanze</p>
				<p class="text-base font-bold tabular-nums">{recentRate !== null && plants > 0 ? `${(recentRate / plants).toFixed(2)} L/T` : '–'}</p>
			</div>
		</div>

		{#if chart}
			<svg viewBox="0 0 {W} {H}" class="w-full" style="height:{H}px" role="img" aria-label="Wasser-Verlauf">
				{#each chart.bars as b}
					<rect x={b.x} y={b.y} width={b.w} height={b.h} rx="1.5" fill={CHART_COLORS.water} opacity={b.nut ? 0.85 : 0.45} />
				{/each}
				{#if chart.line}
					<polyline points={chart.line} fill="none" stroke={CHART_COLORS.textOnDark} stroke-width="1.5" stroke-linejoin="round" opacity="0.8" />
				{/if}
				<text x={PX} y="9" font-size="9" class="fill-gb-text-muted">{chart.maxL.toFixed(0)} L</text>
				<text x={W - PX} y="9" font-size="9" text-anchor="end" class="fill-gb-text-muted">{chart.maxR.toFixed(1)} L/T</text>
				<text x={PX} y={H - 3} font-size="9" class="fill-gb-text-muted">{fmtDate(chart.from)}</text>
				<text x={W - PX} y={H - 3} font-size="9" text-anchor="end" class="fill-gb-text-muted">{fmtDate(chart.to)}</text>
			</svg>
			<div class="flex flex-wrap gap-x-3 gap-y-1 text-[10px] text-gb-text-muted">
				<span class="flex items-center gap-1"><span class="inline-block w-2.5 h-2.5 rounded-sm" style="background:{CHART_COLORS.water};opacity:.85"></span>mit Dünger</span>
				<span class="flex items-center gap-1"><span class="inline-block w-2.5 h-2.5 rounded-sm" style="background:{CHART_COLORS.water};opacity:.45"></span>nur Wasser</span>
				<span class="flex items-center gap-1"><span class="inline-block w-3 h-0.5" style="background:{CHART_COLORS.textOnDark}"></span>Verbrauch L/Tag</span>
			</div>
		{/if}

		{#if phases.length > 0}
			<div class="flex flex-wrap gap-2 text-xs">
				{#each phases as p}
					<span class="bg-gb-bg/60 rounded-lg px-2 py-1 tabular-nums"><span class="text-gb-text-muted">{p.phase}</span> Ø {p.perDay.toFixed(1)} L/T · {p.liters.toFixed(0)} L</span>
				{/each}
			</div>
		{/if}

		<div class="space-y-1">
			{#each list as e}
				<div class="flex items-baseline gap-2 text-xs tabular-nums border-t border-gb-border/40 pt-1">
					<span class="text-gb-text-muted w-12 shrink-0">{fmtDate(e.t)}</span>
					<span class="w-10 shrink-0 whitespace-nowrap">{e.mode === 'reservoir' ? '🪣' : '💧'}{e.nutrients ? '🧪' : ''}</span>
					<span class="font-semibold w-14 shrink-0">{e.liters.toFixed(1)} L</span>
					<span class="text-gb-text-muted flex-1">{e.gapDays === null ? 'erste Gabe' : e.perDay === null && e.mode === 'reservoir' ? 'Tank gestartet' : `nach ${e.gapDays.toFixed(1)} T`}</span>
					<span class="font-medium">{e.perDay !== null ? `${e.perDay.toFixed(1)} L/T` : ''}</span>
				</div>
			{/each}
			{#if entries.length > 6}
				<button type="button" class="w-full text-[11px] text-gb-text-muted py-1" onclick={() => (showAll = !showAll)}>
					{showAll ? 'weniger' : `alle ${entries.length} Gaben`}
				</button>
			{/if}
		</div>
		<p class="text-[10px] text-gb-text-muted leading-relaxed">Verbrauch = Menge einer Gabe bzw. Tankfüllung geteilt durch die Tage seit der vorigen (das wurde in der Zeit aufgenommen bzw. verdunstet).</p>
	</div>
{/if}
