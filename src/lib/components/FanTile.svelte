<script lang="ts">
	/**
	 * Abluft auf der Startseite: animierter Ventilator (dreht mit der gemessenen Drehzahl), Stufe groß,
	 * U/min, geschätzter Luftdurchsatz und – wenn an – Stand der Lüfterregelung (letzte/nächste Prüfung).
	 */
	import type { DeviceInfo } from '$lib/stores/devices';
	import { CHART_COLORS } from '$lib/utils/chart-colors';

	type Tr = (key: string, params?: Record<string, string | number>) => string;
	let { fan, tr }: { fan: DeviceInfo; tr: Tr } = $props();

	// iFresh 4": max. 205 CFM ≈ 348 m³/h bei ~3000 U/min (Herstellerangabe, frei blasend). Durchsatz ∝ Drehzahl.
	const MAX_M3H = 348;
	const MAX_RPM = 3000;

	let running = $derived(fan.online && fan.on === true && (fan.rpm ?? 0) > 0);
	let flow = $derived(running && fan.rpm ? Math.round((MAX_M3H * Math.min(fan.rpm, MAX_RPM)) / MAX_RPM) : 0);
	// Sichtbare Drehung: schneller bei mehr U/min (echte Drehzahl wäre zu schnell fürs Auge)
	let spinS = $derived(running && fan.rpm ? Math.max(0.25, Math.min(3, 900 / fan.rpm)) : 0);
	let fr = $derived(fan.fanReg?.on ? fan.fanReg : null);

	const R = 34;
	const C = 2 * Math.PI * R;
	let pct = $derived(Math.max(0, Math.min(100, fan.level ?? 0)));

	function clock(s: number): string {
		return new Date(s * 1000).toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' });
	}
</script>

<div class="mt-2 rounded-xl bg-gb-surface-2 p-3 flex items-center gap-3">
	<div class="relative w-20 h-20 shrink-0">
		<svg viewBox="0 0 80 80" class="w-20 h-20" aria-hidden="true">
			<circle cx="40" cy="40" r={R} fill="none" stroke="currentColor" class="text-gb-border" stroke-width="5" />
			{#if fr}
				<!-- Regelbereich der Lüfterregelung -->
				<circle cx="40" cy="40" r={R} fill="none" stroke={CHART_COLORS.outdoor} stroke-opacity="0.35" stroke-width="5"
					stroke-dasharray="{(C * (fr.max - fr.min)) / 100} {C}" stroke-dashoffset={-(C * fr.min) / 100}
					transform="rotate(-90 40 40)" />
			{/if}
			<circle cx="40" cy="40" r={R} fill="none" stroke={CHART_COLORS.vpd} stroke-width="5" stroke-linecap="round"
				stroke-dasharray="{(C * pct) / 100} {C}" transform="rotate(-90 40 40)" opacity={fan.on ? 1 : 0.3} />
			<g class="fan-blades" class:spin={running} style="--spin: {spinS}s" fill="currentColor">
				{#each [0, 72, 144, 216, 288] as a}
					<path d="M40 40 C 36 30, 37 22, 43 18 C 47 24, 46 32, 40 40 Z" transform="rotate({a} 40 40)" class="text-gb-text-muted" opacity="0.85" />
				{/each}
				<circle cx="40" cy="40" r="4" class="text-gb-text" />
			</g>
		</svg>
	</div>
	<div class="flex-1 min-w-0">
		<div class="flex items-baseline gap-2">
			<p class="text-2xl font-bold tabular-nums">{fan.level ?? '–'}<span class="text-sm font-medium"> %</span></p>
			<p class="text-xs text-gb-text-muted">{tr('devices.fan_tile_title')}{fr ? ` · ${tr('devices.fanreg_short')}` : ''}</p>
		</div>
		<p class="text-xs text-gb-text-muted tabular-nums">
			{#if running}{fan.rpm} U/min · ≈ {flow} m³/h{:else}{tr('devices.fan_idle')}{/if}
		</p>
		{#if fr}
			<p class="text-[11px] text-gb-text-muted truncate">
				{tr(`devices.fanreg_phase_${fr.phase ?? 'start'}`)}{#if fr.nextS !== null && fr.nextS > 0}{` · ${tr('devices.fanreg_next_short', { time: clock(Math.floor(Date.now() / 1000) + fr.nextS) })}`}{/if}
			</p>
			{#if fr.last}
				<p class="text-[11px] text-gb-text-muted truncate">{tr('devices.fanreg_last', { time: clock(fr.last.t), from: fr.last.from, to: fr.last.to, why: fr.last.why })}</p>
			{:else if fr.checkedT !== null}
				<p class="text-[11px] text-gb-text-muted truncate">{tr('devices.fanreg_checked', { time: clock(fr.checkedT) })}</p>
			{/if}
		{/if}
		<p class="text-[10px] text-gb-text-muted/70">{tr('devices.fan_flow_note')}</p>
	</div>
</div>

<style>
	.fan-blades {
		transform-origin: 40px 40px;
		transform-box: view-box;
	}
	.spin {
		animation: fan-spin var(--spin) linear infinite;
	}
	@keyframes fan-spin {
		to {
			transform: rotate(360deg);
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.spin {
			animation: none;
		}
	}
</style>
