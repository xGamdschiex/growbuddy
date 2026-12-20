<script lang="ts">
	import { growStore, activeGrows, harvestedGrows, totalHarvests } from '$lib/stores/grow';
	import { complianceStatus } from '$lib/stores/household';
	import { currentStreak, hasCheckinToday, streakMultiplier, streakInDanger, streakStore } from '$lib/stores/streak';
	import DailyCheckin from '$lib/components/DailyCheckin.svelte';
	import Card from '$lib/components/ui/Card.svelte';
	import StatTile from '$lib/components/ui/StatTile.svelte';
	import { t } from '$lib/i18n';
	import { onMount } from 'svelte';
	import type { Grow, CheckIn } from '$lib/stores/grow';
	import { totalGrowDays, currentPhasePosition } from '$lib/utils/phase';
	import { phaseStyle } from '$lib/utils/phase-colors';
	import { summarizeStrains } from '$lib/utils/grow-strains';
	import { phaseHex, growProgressPct } from '$lib/utils/grow-progress';
	import { devicesStore, INITIAL_DEVICES_STATE, linkedGrowId } from '$lib/stores/devices';
	import type { DevicesState } from '$lib/stores/devices';
	import { calcVPD } from '$lib/data/science';
	import ClimateChart from '$lib/components/ClimateChart.svelte';
	import { vpdReachable } from '$lib/utils/devices';
	import { CHART_COLORS } from '$lib/utils/chart-colors';

	let tr = $state<(key: string, params?: Record<string, string | number>) => string>((k) => k);
	let storeVal: any = $state({ grows: [] });
	let active = $state<Grow[]>([]);
	let harvested = $state<Grow[]>([]);
	let harvestCount = $state(0);
	let streakInfo = $state({ current: 0, graceActive: false, lastCheckinDate: null as string | null });
	let doneToday = $state(false);
	let multiplier = $state(1);
	let danger = $state(false);
	let longestStreak = $state(0);
	let dev = $state<DevicesState>(INITIAL_DEVICES_STATE);
	let compliance = $state<{ adults: number; limit: number; current: number; over: boolean; remaining: number }>({ adults: 1, limit: 3, current: 0, over: false, remaining: 3 });

	onMount(() => {
		const subs = [
			t.subscribe(v => tr = v),
			growStore.subscribe(v => storeVal = v),
			activeGrows.subscribe(v => active = v),
			harvestedGrows.subscribe(v => harvested = v),
			totalHarvests.subscribe(v => harvestCount = v),
			complianceStatus.subscribe(v => compliance = v),
			currentStreak.subscribe(v => streakInfo = v),
			hasCheckinToday.subscribe(v => doneToday = v),
			streakMultiplier.subscribe(v => multiplier = v),
			streakInDanger.subscribe(v => danger = v),
			streakStore.subscribe(v => longestStreak = v.longest_streak),
			devicesStore.subscribe(v => dev = v),
			devicesStore.start(),
		];
		return () => subs.forEach(u => u());
	});

	let bestYield = $derived(
		harvested
			.map(g => g.yield_g ?? 0)
			.reduce((max, y) => y > max ? y : max, 0)
	);

	let showCheckin = $state(false);

	function clockOf(s: number): string {
		return new Date(s * 1000).toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' });
	}
	function openCheckin() { showCheckin = true; }
	function closeCheckin() { showCheckin = false; }
</script>

<div class="px-4 pt-6 max-w-lg mx-auto space-y-5 pb-6">
	<!-- Header -->
	<div class="flex items-center justify-between">
		<div>
			<h1 class="text-2xl font-bold tracking-tight">{tr('home.title')}</h1>
			<p class="text-gb-text-muted text-sm">{tr('home.subtitle')}</p>
		</div>
		<a href="/profile" aria-label="Profil"
			class="relative w-10 h-10 rounded-full bg-gb-surface-2 flex items-center justify-center hover:bg-gb-surface transition-colors shrink-0 ring-1 ring-gb-green/20">
			<svg class="w-5 h-5 text-gb-green" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
				<path d="M12 22V16m0 0c-2-4-6-6-10-6 4 0 8-2 10-6 2 4 6 6 10 6-4 0-8 2-10 6z" />
			</svg>
		</a>
	</div>

	<!-- ═══ HERO: Daily Check-in ═══ -->
	{#if active.length > 0}
		{#if showCheckin}
			<DailyCheckin onDone={closeCheckin} onCancel={closeCheckin} compact={false} />
		{:else if doneToday}
			<!-- Done Today: Streak-Feier -->
			<Card tone="green" glow pad="lg">
				<div class="flex items-center gap-3">
					<div class="w-12 h-12 rounded-full bg-gb-green/20 flex items-center justify-center text-2xl shrink-0">
						✅
					</div>
					<div class="flex-1 min-w-0">
						<p class="font-bold">Check-in erledigt</p>
						<p class="text-xs text-gb-text-muted">
							{#if streakInfo.current > 0}
								🔥 {streakInfo.current}-Tage-Streak · {multiplier}x XP-Bonus aktiv
							{:else}
								Heute weiter so!
							{/if}
						</p>
					</div>
					<button onclick={openCheckin}
						class="bg-gb-surface-2 text-gb-text-muted text-xs px-3 py-1.5 rounded-lg hover:text-gb-text shrink-0">
						+ Weiterer
					</button>
				</div>
			</Card>
		{:else}
			<!-- Check-in Call-to-Action -->
			<button onclick={openCheckin} class="w-full text-left block">
				<Card tone={danger ? 'warn' : 'green'} glow interactive={false} pad="lg">
					<div class="flex items-center gap-3">
						<div class="w-12 h-12 rounded-full {danger ? 'bg-gb-warning/20' : 'bg-gb-green/20'} flex items-center justify-center text-2xl shrink-0">
							{danger ? '⏰' : '📸'}
						</div>
						<div class="flex-1 min-w-0">
							<p class="font-bold">
								{danger ? 'Streak in Gefahr!' : 'Heutiger Check-in'}
							</p>
							<p class="text-xs text-gb-text-muted">
								{#if streakInfo.current > 0}
									🔥 {streakInfo.current} Tage · {multiplier}x XP wenn du heute checkst
								{:else}
									Starte deinen ersten Streak — Foto + Werte eingeben
								{/if}
							</p>
						</div>
						<span class="text-gb-text-muted shrink-0">→</span>
					</div>
				</Card>
			</button>
		{/if}
	{/if}

	<!-- Zelt live (nur mit gekoppelter Bridge) -->
	{#if dev.gate === 'ok' && dev.bridge}
		{@const fan = dev.devices.find((d) => d.kind === 'fan')}
		{@const lamp = dev.devices.find((d) => d.kind === 'lamp')}
		{@const tc = fan?.online ? fan.tempC : null}
		{@const rh = fan?.online ? fan.rh : null}
		{@const vpd = tc !== null && rh !== null ? calcVPD(tc, rh) : null}
		<Card pad="md">
			<div class="flex items-center justify-between mb-2">
				<a href="/tools/devices" class="text-sm font-semibold hover:text-gb-green">{tr('home.tent_live')} →</a>
				<span class="flex items-center gap-1.5 text-[11px] text-gb-text-muted">
					<span class="w-2 h-2 rounded-full {dev.bridge.online && !dev.error ? 'bg-gb-green' : 'bg-gb-danger'}"></span>
					{dev.bridge.online && !dev.error ? tr('home.tent_online') : tr('home.tent_offline')}
				</span>
			</div>
			{@const o = dev.bridge.outdoor}
			{@const oT = o && o.temp !== null ? o.temp : null}
			{@const oRh = o && o.rh !== null ? o.rh : null}
			{@const vMax = fan?.fanReg?.vpdMax ?? (tc !== null && oT !== null && oRh !== null ? vpdReachable(tc, oT, oRh, calcVPD) : null)}
			<div class="grid grid-cols-3 gap-2 text-center">
				<div>
					<p class="text-xl font-bold tabular-nums text-gb-warning">{tc !== null ? tc.toFixed(1) : '–'}<span class="text-xs font-medium">°C</span></p>
					<p class="text-[11px] text-gb-text-muted">{tr('devices.metric_temp')}</p>
					{#if oT !== null}<p class="text-[11px] tabular-nums" style="color: {CHART_COLORS.outdoor}">{tr('devices.outside_short')} {oT.toFixed(1)} °C</p>{/if}
				</div>
				<div>
					<p class="text-xl font-bold tabular-nums text-gb-info">{rh !== null ? rh.toFixed(1) : '–'}<span class="text-xs font-medium">%</span></p>
					<p class="text-[11px] text-gb-text-muted">{tr('devices.metric_rh')}</p>
					{#if oRh !== null}<p class="text-[11px] tabular-nums" style="color: {CHART_COLORS.outdoor}">{tr('devices.outside_short')} {oRh.toFixed(0)} %</p>{/if}
				</div>
				<div>
					<p class="text-xl font-bold tabular-nums">{vpd !== null ? vpd.toFixed(2) : '–'}<span class="text-xs font-medium"> kPa</span></p>
					<p class="text-[11px] text-gb-text-muted">VPD{fan?.vpdMin != null ? ` · ${tr('devices.fanreg_target', { t: fan.vpdMin.toFixed(2) })}` : ''}</p>
					{#if vMax !== null}<p class="text-[11px] tabular-nums" style="color: {CHART_COLORS.outdoor}">{tr('devices.vpd_max_short')} {vMax.toFixed(2)}</p>{/if}
				</div>
			</div>
			{#if o?.bat != null && o.bat < 15}
				<p class="text-[11px] text-gb-warning mt-1">🔋 {tr('devices.outside_short')}: {o.bat} %</p>
			{/if}
			{#if fan?.fanReg?.on}
				{@const fr = fan.fanReg}
				<div class="mt-2 rounded-lg bg-gb-surface-2 px-2.5 py-1.5 text-[11px] text-gb-text-muted space-y-0.5">
					<p><span class="text-gb-text font-medium">🌀 {tr('devices.fanreg_title', { min: fr.min, max: fr.max })}</span> · {tr(`devices.fanreg_phase_${fr.phase ?? 'start'}`)}</p>
					{#if fr.last}
						<p>{tr('devices.fanreg_last', { time: clockOf(fr.last.t), from: fr.last.from, to: fr.last.to, why: fr.last.why })}</p>
					{:else if fr.checkedT !== null}
						<p>{tr('devices.fanreg_checked', { time: clockOf(fr.checkedT) })}</p>
					{/if}
					{#if fr.nextS !== null && fr.nextS > 0}
						<p>{tr('devices.fanreg_next_at', { time: clockOf(Math.floor(Date.now() / 1000) + fr.nextS), min: Math.max(1, Math.round(fr.nextS / 60)) })}</p>
					{:else if fr.reason}
						<p>{fr.reason}</p>
					{/if}
				</div>
			{/if}
			<p class="text-[11px] text-gb-text-muted mt-2 truncate">
				{#if lamp?.online}💡 {lamp.on ? `${tr('devices.on')} ${lamp.level ?? '–'} %` : tr('devices.off')}{/if}
				{#if fan?.online} · 🌀 {fan.level ?? '–'} % · {fan.on ? `${fan.rpm ?? '–'} U/min` : tr('devices.fan_idle')}{#if fan.fanReg?.on}{` · ${tr('devices.fanreg_short')}`}{/if}{/if}
			</p>
			{@const tentGrow = active.find((g) => g.id === linkedGrowId(dev, active.map((x) => x.id)))}
			{#if tentGrow}
				<a href="/grow/{tentGrow.id}" class="block text-[11px] text-gb-text-muted mt-1 truncate hover:text-gb-green">🌱 {tentGrow.name}</a>
			{/if}
			{#if fan?.vpdIssue}
				<p class="text-xs bg-gb-warning/10 border border-gb-warning/30 text-gb-warning rounded-lg p-2 mt-2">
					⚠️ {tr(fan.vpdIssue.kind === 'humid' ? 'tent.vpd_humid' : 'tent.vpd_dry', { since: `${Math.max(1, Math.round((dev.now - fan.vpdIssue.since) / 60))} min` })}
				</p>
			{/if}
			<div class="mt-3 pt-3 border-t border-gb-border">
				<ClimateChart {dev} {tr} compact />
			</div>
		</Card>
	{/if}

	<!-- Quick Stats -->
	<div class="grid grid-cols-3 gap-3 stagger-children">
		<StatTile
			emoji="🌱"
			value={active.length}
			label={tr('home.active_grows')}
			tone="green"
			sub={active.length > 0 ? `${compliance.current} ${compliance.current === 1 ? 'Pflanze' : 'Pflanzen'}` : ''}
		/>
		<StatTile
			emoji="✂️"
			value={harvestCount}
			label={tr('home.harvests')}
			tone="purple"
			sub={bestYield > 0 ? `🏆 ${bestYield}g` : ''}
		/>
		<StatTile
			emoji="🔥"
			value={streakInfo.current}
			label={tr('home.streak')}
			tone="warn"
			emojiClass={streakInfo.current >= 14 ? 'flame-high' : streakInfo.current >= 4 ? 'flame-med' : streakInfo.current > 0 ? 'flame-low' : ''}
			sub={longestStreak > streakInfo.current && longestStreak > 0 ? `best ${longestStreak}` : ''}
		/>
	</div>

	<!-- Compliance: Pflanzen-Limit (DE KCanG, je Erwachsener 3 Pflanzen) -->
	{#if active.length > 0}
		<Card href="/settings" tone={compliance.over ? 'warn' : ''} pad="sm">
			<div class="flex items-center justify-between gap-3">
				<div class="flex items-center gap-2 min-w-0">
					<span class="text-lg shrink-0">{compliance.over ? '⚠️' : '🌿'}</span>
					<div class="min-w-0">
						<p class="text-sm font-medium truncate">
							{compliance.over ? 'Über dem Pflanzen-Limit' : 'Pflanzen im erlaubten Rahmen'}
						</p>
						<p class="text-[11px] text-gb-text-muted truncate">
							{compliance.over ? '§9 KCanG — Anzahl anpassen' : `${compliance.adults} Erwachsene${compliance.adults === 1 ? 'r' : ''} · je 3 Pflanzen`}
						</p>
					</div>
				</div>
				<span class="text-lg font-bold tabular-nums shrink-0 {compliance.over ? 'text-gb-warning' : 'text-gb-green'}">
					{compliance.current}/{compliance.limit}
				</span>
			</div>
		</Card>
	{/if}

	<!-- Aktive Grows -->
	{#if active.length > 0}
		<div class="space-y-2">
			<h2 class="t-section">{tr('home.active_grows_title')}</h2>
			{#each active as grow}
				{@const growCheckins = storeVal.grows.find((g: any) => g.id === grow.id) ? (storeVal as any).checkins?.filter((c: CheckIn) => c.grow_id === grow.id) ?? [] : []}
				{@const days = totalGrowDays(grow, growCheckins)}
				{@const lastCheckin = growCheckins.length > 0 ? growCheckins[growCheckins.length - 1] : null}
				{@const phase = currentPhasePosition(grow, growCheckins).phase}
				{@const ps = phaseStyle(phase)}
				{@const prog = growProgressPct(grow, days)}
				<Card href="/grow/{grow.id}" pad="md">
					<div class="flex items-center justify-between mb-2 gap-2">
						<div class="min-w-0">
							<p class="font-semibold truncate">{grow.name}</p>
							<p class="text-xs text-gb-text-muted truncate">{grow.strain} · {grow.strain_type === 'auto' ? 'Auto' : 'Photo'}</p>
						</div>
						<div class="flex items-center gap-1.5 shrink-0">
							<span class="text-[11px] {ps.text} {ps.bgSoft} px-2 py-0.5 rounded-full font-medium">{ps.emoji} {phase}</span>
							<span class="text-xs bg-gb-green/10 text-gb-green px-2 py-1 rounded-full font-semibold">Tag {days}</span>
						</div>
					</div>
					<div class="flex items-center gap-2 mb-2">
						<div class="flex-1 h-1.5 rounded-full bg-gb-bg overflow-hidden">
							<div class="h-full rounded-full bar-grow" style="width:{prog}%;background:{phaseHex(phase)}"></div>
						</div>
						<span class="text-[10px] text-gb-text-muted tabular-nums shrink-0">{prog}%</span>
					</div>
					{#if lastCheckin}
						<div class="flex gap-3 text-xs text-gb-text-muted">
							{#if lastCheckin.temp}
								<span>🌡️ {lastCheckin.temp}°C</span>
							{/if}
							{#if lastCheckin.rh}
								<span>💧 {lastCheckin.rh}%</span>
							{/if}
							{#if lastCheckin.vpd}
								<span>VPD {lastCheckin.vpd.toFixed(2)}</span>
							{/if}
							{#if !lastCheckin.temp && !lastCheckin.rh && !lastCheckin.vpd}
								<span>✓ Letzter Check-in (W{lastCheckin.week}T{lastCheckin.day}) ohne Klima-Werte</span>
							{/if}
						</div>
					{:else}
						<p class="text-xs text-gb-text-muted">{tr('home.no_checkin')}</p>
					{/if}
				</Card>
			{/each}
		</div>
	{:else}
		<!-- Empty-State: noch keine Grows -->
		<Card href="/grow/new" tone="green" glow pad="lg">
			<div class="text-center">
				<div class="text-4xl mb-2 idle-sway">🌱</div>
				<p class="font-bold text-base">Starte deinen ersten Grow</p>
				<p class="text-xs text-gb-text-muted mt-1">Lege Strain, Medium und Phase fest — dann täglich Check-in machen.</p>
				<span class="inline-block mt-3 text-gb-bg font-semibold text-sm px-4 py-2 rounded-lg" style="background:var(--grad-green)">+ Neuer Grow</span>
			</div>
		</Card>
	{/if}

	<!-- Last Harvests -->
	{#if harvested.length > 0}
		<div class="space-y-2">
			<h2 class="t-section">{tr('home.last_harvests')}</h2>
			{#each harvested.slice(0, 3) as grow}
				<Card href="/grow/{grow.id}" pad="md">
					<div class="flex items-center justify-between">
						<div>
							<p class="font-semibold">{grow.name}</p>
							<p class="text-xs text-gb-text-muted truncate">{summarizeStrains(grow, { maxLength: 40 })}</p>
						</div>
						<div class="text-right">
							{#if grow.yield_g}
								<p class="font-bold text-gb-green">{grow.yield_g}g</p>
							{/if}
							{#if grow.grow_score}
								<p class="text-xs text-gb-text-muted">Score: {grow.grow_score}/100</p>
							{/if}
						</div>
					</div>
				</Card>
			{/each}
		</div>
	{/if}

</div>
