<script lang="ts">
	import { xpStore, currentLevel, xpProgress, LEVELS } from '$lib/stores/xp';
	import { growStore, totalGrows, totalHarvests } from '$lib/stores/grow';
	import { proStore, isPro } from '$lib/stores/pro';
	import { reminderStore } from '$lib/stores/reminders';
	import { onMount } from 'svelte';
	import { t, locale } from '$lib/i18n';
	import type { Locale } from '$lib/i18n';
	import { ACHIEVEMENTS } from '$lib/data/achievements';
	import CountUp from '$lib/components/CountUp.svelte';
	import { downloadBackup, importBackup, readFileAsText } from '$lib/utils/backup';
	import { markBackupDone } from '$lib/utils/backup-reminder';
	import { toastStore } from '$lib/stores/toast';
	import type { AchievementStats, Achievement } from '$lib/data/achievements';
	import type { GrowState, Grow, CheckIn } from '$lib/stores/grow';

	let tr: (key: string, params?: Record<string, string | number>) => string = $state((k: string) => k);
	let xp: any = $state({});
	let level: any = $state(LEVELS[0]);
	let progress = $state({ current: 0, needed: 0, percent: 0 });
	let growState: GrowState = $state({ grows: [], checkins: [] });
	let grows = $state(0);
	let harvests = $state(0);
	onMount(() => {
		const unsubs = [
			t.subscribe(x => tr = x),
			xpStore.subscribe(x => xp = x),
			currentLevel.subscribe(x => level = x),
			xpProgress.subscribe(x => progress = x),
			growStore.subscribe(x => growState = x),
			totalGrows.subscribe(x => grows = x),
			totalHarvests.subscribe(x => harvests = x),
			isPro.subscribe(x => userIsPro = x),
			reminderStore.subscribe(x => reminder = x),
			locale.subscribe(x => currentLocale = x),
		];
		return () => unsubs.forEach(u => u());
	});

	let stats: AchievementStats = $derived({
		total_grows: grows,
		total_harvests: harvests,
		total_checkins: growState.checkins.length,
		total_photos: growState.checkins.filter((c: CheckIn) => c.photo_data).length,
		best_score: growState.grows.reduce((best: number | null, g: Grow) => {
			if (g.grow_score !== null && (best === null || g.grow_score > best)) return g.grow_score;
			return best;
		}, null as number | null),
		unique_strains: new Set(growState.grows.map((g: Grow) => g.strain.toLowerCase())).size,
		longest_streak: 0,
		total_xp: xp.total_xp ?? 0,
		calc_uses: Object.keys(xp.daily_checkins ?? {}).filter((k: string) => k.startsWith('calc_')).length,
		tool_uses: Object.keys(xp.daily_checkins ?? {}).filter((k: string) => k.startsWith('tool_')).length,
	});

	let unlockedIds = $derived(new Set(
		ACHIEVEMENTS.filter(a => a.check(stats)).map(a => a.id)
	));

	$effect(() => {
		for (const ach of ACHIEVEMENTS) {
			if (unlockedIds.has(ach.id)) {
				xpStore.awardAchievementOnce(ach.id, ach.name, ach.xp);
			}
		}
	});

	let showHistory = $state(false);
	let userIsPro = $state(false);
	let reminder: any = $state({ enabled: false, time: '19:00', permission: 'default' });
	let currentLocale: Locale = $state('de');

</script>

<div class="px-4 pt-6 max-w-lg mx-auto space-y-6 pb-24 stagger-children">
	<div>
		<h1 class="text-xl font-bold">{tr('profile.title')}</h1>
		<p class="text-gb-text-muted text-sm">{tr('profile.subtitle')}</p>
	</div>

	<!-- Level Card -->
	<div class="bg-gb-surface rounded-xl p-6 text-center">
		<div class="w-20 h-20 rounded-full bg-gb-green/10 border-2 border-gb-green mx-auto flex items-center justify-center mb-3">
			<span class="text-3xl">{level.icon}</span>
		</div>
		<p class="font-bold text-lg">{level.name}</p>
		<p class="text-sm text-gb-text-muted">{tr('profile.level', { level: level.level, xp: xp.total_xp ?? 0 })}</p>
		<div class="mt-3 bg-gb-bg rounded-full h-2 overflow-hidden">
			<div class="bg-gb-green h-full rounded-full transition-all duration-500 bar-grow" style="width: {progress.percent}%"></div>
		</div>
		{#if progress.needed > 0}
			<p class="text-xs text-gb-text-muted mt-1">{tr('profile.xp_to_next', { current: progress.current, needed: progress.needed })}</p>
		{:else}
			<p class="text-xs text-gb-green mt-1">{tr('profile.max_level')}</p>
		{/if}
	</div>

	<!-- Stats -->
	<div class="grid grid-cols-3 gap-3 stagger-children">
		<div class="bg-gb-surface rounded-xl p-3 text-center">
			<p class="text-2xl font-bold"><CountUp value={grows} /></p>
			<p class="text-xs text-gb-text-muted">{tr('profile.grows')}</p>
		</div>
		<div class="bg-gb-surface rounded-xl p-3 text-center">
			<p class="text-2xl font-bold"><CountUp value={harvests} /></p>
			<p class="text-xs text-gb-text-muted">{tr('profile.harvests')}</p>
		</div>
		<div class="bg-gb-surface rounded-xl p-3 text-center">
			<p class="text-2xl font-bold"><CountUp value={growState.checkins.length} /></p>
			<p class="text-xs text-gb-text-muted">{tr('grow.checkins')}</p>
		</div>
	</div>

	<!-- Achievements -->
	<div>
		<h2 class="text-sm font-semibold text-gb-text-muted uppercase tracking-wide mb-3">
			{tr('profile.achievements')} ({unlockedIds.size}/{ACHIEVEMENTS.length})
		</h2>
		<div class="grid grid-cols-3 gap-3 stagger-children">
			{#each ACHIEVEMENTS as ach}
				{@const unlocked = unlockedIds.has(ach.id)}
				<div class="bg-gb-surface rounded-xl p-3 text-center {unlocked ? '' : 'opacity-30'}" title={ach.description}>
					<p class="text-2xl mb-1">{ach.icon}</p>
					<p class="text-xs {unlocked ? 'text-gb-text' : 'text-gb-text-muted'}">{ach.name}</p>
					{#if unlocked}
						<p class="text-[10px] text-gb-green">+{ach.xp} XP</p>
					{/if}
				</div>
			{/each}
		</div>
	</div>

	<!-- XP History -->
	<div>
		<button onclick={() => showHistory = !showHistory}
			class="text-sm text-gb-text-muted hover:text-gb-text flex items-center gap-1">
			<span class="text-xs">{showHistory ? '▼' : '▶'}</span>
			{tr('profile.xp_history')} ({tr('profile.events', { count: (xp.events ?? []).length })})
		</button>
		{#if showHistory}
			<div class="mt-2 space-y-1 max-h-60 overflow-y-auto">
				{#each (xp.events ?? []).slice().reverse().slice(0, 30) as evt}
					<div class="flex justify-between text-xs bg-gb-surface rounded-lg px-3 py-2">
						<span class="text-gb-text-muted">{evt.description}</span>
						<span class="text-gb-green font-semibold">+{evt.amount} XP</span>
					</div>
				{/each}
			</div>
		{/if}
	</div>

	<!-- Einstellungen -->
	<a href="/settings" class="block bg-gb-surface rounded-xl p-4 hover:bg-gb-surface-2 transition-colors">
		<div class="flex items-center justify-between">
			<div>
				<p class="font-medium text-sm">⚙️ {tr('profile.settings')}</p>
				<p class="text-xs text-gb-text-muted">Reminder, Sprache, Pro, Backup</p>
			</div>
			<span class="text-gb-text-muted text-sm">&rarr;</span>
		</div>
	</a>

	<!-- About / Beta-Info / Feedback-Channel -->
	<a href="/about" class="block bg-gb-surface rounded-xl p-4 hover:bg-gb-surface-2 transition-colors">
		<div class="flex items-center justify-between">
			<div>
				<p class="font-medium text-sm">ℹ️ Über GrowBuddy</p>
				<p class="text-xs text-gb-text-muted">Version, Beta-Info, Feedback, Datenschutz</p>
			</div>
			<span class="text-gb-text-muted text-sm">&rarr;</span>
		</div>
	</a>

	<!-- Daten-Backup -->
	<div class="space-y-3">
		<h2 class="text-sm font-semibold text-gb-text-muted uppercase tracking-wide">Daten</h2>
		<div class="bg-gb-surface rounded-xl p-4 space-y-3">
			<!-- Backup Buttons (v1.3.81: 40→44px Touch-Target) -->
			<div class="flex gap-3">
				<button onclick={async () => {
						try {
							const path = await downloadBackup();
							markBackupDone();
							toastStore.success(`Backup gespeichert: ${path}`);
						} catch (e) {
							toastStore.error('Backup fehlgeschlagen: ' + ((e as any)?.message ?? 'unbekannt'));
						}
					}}
					class="flex-1 bg-gb-green/10 border border-gb-green/20 text-gb-green font-medium text-sm rounded-lg hover:bg-gb-green/20 transition-colors flex items-center justify-center"
					style="min-height:44px">
					📦 Export
				</button>
				<label class="flex-1 bg-gb-info/10 border border-gb-info/20 text-gb-info font-medium text-sm rounded-lg hover:bg-gb-info/20 transition-colors text-center cursor-pointer flex items-center justify-center"
					style="min-height:44px">
					📥 Import
					<input type="file" accept=".json" class="hidden" onchange={async (e) => {
						const input = e.target as HTMLInputElement;
						if (!input.files?.[0]) return;
						const text = await readFileAsText(input.files[0]);
						const result = await importBackup(text);
						if (result.success) {
							toastStore.success(`${result.keys} Datensätze importiert — App wird neu geladen`);
							setTimeout(() => window.location.reload(), 1500);
						} else {
							toastStore.warning(result.error ?? 'Import fehlgeschlagen');
						}
					}} />
				</label>
			</div>
			<p class="text-xs text-gb-text-muted text-center">Sichere deine Daten als JSON-Datei</p>
		</div>
	</div>


	<!-- Footer Links -->
	<div class="flex justify-center gap-4 text-xs text-gb-text-muted">
		<a href="/legal" class="hover:text-gb-text">{tr('profile.legal')}</a>
		<span>·</span>
		<span>v{__APP_VERSION__}</span>
	</div>
</div>
