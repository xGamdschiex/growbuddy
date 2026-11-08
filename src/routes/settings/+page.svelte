<script lang="ts">
	import { reminderStore } from '$lib/stores/reminders';
	import { t, locale } from '$lib/i18n';
	import type { Locale } from '$lib/i18n';
	import { displayPrefs, SYSTEM_FAKTOR_DEFAULTS, type SystemTyp } from '$lib/stores/display-prefs';
	import { EC_EINHEITEN, type ECEinheit } from '$lib/calc/units';
	import { downloadBackup, importBackup, readFileAsText } from '$lib/utils/backup';
	import { toastStore } from '$lib/stores/toast';
	import { xpStore } from '$lib/stores/xp';
	import { streakStore } from '$lib/stores/streak';
	import { growStore } from '$lib/stores/grow';
	import { householdStore, complianceStatus } from '$lib/stores/household';
	import { estimateStorageQuota } from '$lib/utils/storage-safe';
	import { onboardingStore } from '$lib/stores/onboarding';
	import { goto } from '$app/navigation';
	import { onMount } from 'svelte';

	let tr = $state<(key: string, params?: Record<string, string | number>) => string>((k) => k);
	let reminder = $state<any>({ enabled: false, time: '19:00', permission: 'default', streak_alerts: true });
	let currentLocale = $state<Locale>('de');
	let household = $state<{ adults: number }>({ adults: 1 });
	let compliance = $state<{ adults: number; limit: number; current: number; over: boolean; remaining: number }>({ adults: 1, limit: 3, current: 0, over: false, remaining: 3 });
	let storage = $state<{ used: number; quota: number; percent: number } | null>(null);
	let prefs = $state<{ ec_einheit: ECEinheit; system_faktor: Partial<Record<SystemTyp, number>> }>({ ec_einheit: 'mS/cm', system_faktor: {} });
	const SYSTEMS: { key: SystemTyp; label: string }[] = [
		{ key: 'topf', label: 'Topf' },
		{ key: 'autopot', label: 'AutoPot' },
		{ key: 'dwc', label: 'DWC' },
		{ key: 'rdwc', label: 'RDWC' },
	];
	function sysVal(s: SystemTyp): number {
		return prefs.system_faktor[s] ?? SYSTEM_FAKTOR_DEFAULTS[s];
	}
	function setSysVal(s: SystemTyp, raw: string) {
		const n = Number(raw);
		displayPrefs.setSystemFaktor(s, isNaN(n) ? null : n);
	}

	function fmtMB(bytes: number): string {
		return (bytes / 1048576).toFixed(bytes < 10485760 ? 1 : 0);
	}

	onMount(() => {
		const subs = [
			t.subscribe(v => tr = v),
			reminderStore.subscribe(v => reminder = v),
			locale.subscribe(v => currentLocale = v),
			householdStore.subscribe(v => household = v),
			complianceStatus.subscribe(v => compliance = v),
			displayPrefs.subscribe(v => prefs = v),
		];
		estimateStorageQuota().then(s => storage = s);
		return () => subs.forEach(u => u());
	});

	let showDangerZone = $state(false);

	// v1.4.0: Custom-Confirm-Sheet statt nativer confirm() — dark-themed, konsistent zum Rest der App
	type Confirm = {
		title: string;
		message: string;
		confirmLabel: string;
		danger?: boolean;
		typeToConfirm?: string;  // wenn gesetzt: User muss diesen String tippen (z.B. "LÖSCHEN")
		onConfirm: () => void | Promise<void>;
	};
	let pendingConfirm: Confirm | null = $state(null);
	let confirmTypeText = $state('');
	function closeConfirm() {
		pendingConfirm = null;
		confirmTypeText = '';
	}
	async function runConfirm() {
		if (!pendingConfirm) return;
		const fn = pendingConfirm.onConfirm;
		closeConfirm();
		await fn();
	}

	function resetXP() {
		pendingConfirm = {
			title: 'XP & Achievements zurücksetzen?',
			message: 'Alle gesammelten XP, Level und Streak-Milestones werden gelöscht. Deine Grows und Check-ins bleiben erhalten.',
			confirmLabel: 'Zurücksetzen',
			danger: true,
			onConfirm: () => {
				xpStore.reset();
				streakStore.reset();
				toastStore.success('XP zurückgesetzt');
			},
		};
	}

	function resetOnboarding() {
		pendingConfirm = {
			title: 'Onboarding erneut anzeigen?',
			message: 'Du wirst zum Willkommens-Bildschirm geleitet. Deine Daten bleiben erhalten.',
			confirmLabel: 'Anzeigen',
			onConfirm: () => {
				onboardingStore.reset();
				toastStore.success('Onboarding zurückgesetzt');
				setTimeout(() => goto('/onboarding', { replaceState: true }), 300);
			},
		};
	}

	function resetAll() {
		pendingConfirm = {
			title: 'Wirklich alle Daten löschen?',
			message: 'Alle Grows, Check-ins, Fotos und Fortschritt werden unwiderruflich gelöscht. Tippe LÖSCHEN zur Bestätigung.',
			confirmLabel: 'Alles löschen',
			danger: true,
			typeToConfirm: 'LÖSCHEN',
			onConfirm: () => {
				xpStore.reset();
				streakStore.reset();
				growStore.replaceState({ grows: [], checkins: [] });
				localStorage.removeItem('growbuddy_reminders');
				localStorage.removeItem('growbuddy_sync');
				toastStore.success('Alles zurückgesetzt — App wird neu geladen');
				setTimeout(() => window.location.reload(), 1500);
			},
		};
	}

</script>

<div class="px-4 pt-6 max-w-lg mx-auto space-y-5 pb-24 stagger-children">
	<div>
		<a href="/profile" class="text-gb-text-muted text-sm hover:text-gb-text">&larr; Profil</a>
		<h1 class="text-xl font-bold mt-2">Einstellungen</h1>
	</div>


	<!-- Erinnerungen -->
	<div class="space-y-3">
		<h2 class="text-sm font-semibold text-gb-text-muted uppercase tracking-wide">Erinnerungen</h2>
		<div class="bg-gb-surface rounded-xl p-4 space-y-3">
			<div class="flex items-center justify-between">
				<div>
					<p class="font-medium text-sm">Täglicher Check-in-Reminder</p>
					<p class="text-xs text-gb-text-muted">Push-Benachrichtigung zur gewählten Zeit</p>
				</div>
				<button
					onclick={() => reminder.enabled ? reminderStore.disable() : reminderStore.enable()}
					aria-label="Reminder umschalten"
					class="w-12 h-7 rounded-full transition-colors relative
						{reminder.enabled ? 'bg-gb-green' : 'bg-gb-border'}">
					<div class="absolute top-0.5 w-6 h-6 rounded-full bg-white shadow transition-transform
						{reminder.enabled ? 'translate-x-5' : 'translate-x-0.5'}"></div>
				</button>
			</div>
			{#if reminder.enabled}
				<div class="flex items-center gap-2 pt-2 border-t border-gb-border">
					<span class="text-xs text-gb-text-muted">Zeit:</span>
					<input type="time" value={reminder.time}
						onchange={(e) => reminderStore.setTime((e.target as HTMLInputElement).value)}
						class="bg-gb-bg border border-gb-border rounded-lg px-2 py-1 text-sm" />
				</div>
				<div class="flex items-center justify-between pt-2 border-t border-gb-border">
					<div>
						<p class="text-sm">🔥 Streak-Warnung</p>
						<p class="text-xs text-gb-text-muted">Extra-Reminder 22:00 wenn Streak läuft</p>
					</div>
					<button
						onclick={() => reminderStore.setStreakAlerts(!reminder.streak_alerts)}
						aria-label="Streak-Alerts umschalten"
						class="w-10 h-6 rounded-full transition-colors relative
							{reminder.streak_alerts ? 'bg-gb-warning' : 'bg-gb-border'}">
						<div class="absolute top-0.5 w-5 h-5 rounded-full bg-white shadow transition-transform
							{reminder.streak_alerts ? 'translate-x-4' : 'translate-x-0.5'}"></div>
					</button>
				</div>
			{/if}
			{#if reminder.permission === 'denied'}
				<div class="bg-gb-danger/10 border border-gb-danger/30 rounded-lg p-3 space-y-2">
					<p class="text-xs text-gb-danger font-medium">⚠️ Benachrichtigungen blockiert</p>
					<p class="text-xs text-gb-text-muted">Aktiviere sie in den App-Einstellungen deines Geräts unter „GrowBuddy → Benachrichtigungen", damit Reminder funktionieren.</p>
					<button onclick={() => reminderStore.requestPermission()}
						class="w-full bg-gb-danger/20 text-gb-danger text-xs font-medium py-2 rounded-lg"
						style="min-height:44px">
						Erneut anfragen
					</button>
				</div>
			{:else if reminder.enabled && reminder.permission !== 'granted'}
				<p class="text-xs text-gb-warning">⚠️ Permission noch nicht erteilt — Reminder wird nicht erscheinen</p>
			{/if}
		</div>
	</div>

	<!-- Sprache -->
	<div class="space-y-3">
		<h2 class="text-sm font-semibold text-gb-text-muted uppercase tracking-wide">Sprache</h2>
		<div class="bg-gb-surface rounded-xl p-4">
			<div class="flex items-center justify-between">
				<div>
					<p class="font-medium text-sm">App-Sprache</p>
					<p class="text-xs text-gb-text-muted">{currentLocale === 'de' ? 'Deutsch' : 'English'}</p>
				</div>
				<div class="flex gap-1">
					<button onclick={() => locale.set('de')}
						class="px-3 py-1.5 rounded-lg text-xs font-medium transition-colors
							{currentLocale === 'de' ? 'bg-gb-green text-gb-bg' : 'bg-gb-bg text-gb-text-muted'}">
						DE
					</button>
					<button onclick={() => locale.set('en')}
						class="px-3 py-1.5 rounded-lg text-xs font-medium transition-colors
							{currentLocale === 'en' ? 'bg-gb-green text-gb-bg' : 'bg-gb-bg text-gb-text-muted'}">
						EN
					</button>
				</div>
			</div>
		</div>
	</div>

	<!-- Einheiten -->
	<div class="space-y-3">
		<h2 class="text-sm font-semibold text-gb-text-muted uppercase tracking-wide">Einheiten</h2>
		<div class="bg-gb-surface rounded-xl p-4 space-y-3">
			<div>
				<p class="font-medium text-sm mb-2">EC-Anzeige</p>
				<p class="text-xs text-gb-text-muted mb-3">Gilt für Check-in, Feed, Stats und Düngerrechner.</p>
				<div class="grid grid-cols-2 gap-1.5">
					{#each EC_EINHEITEN as u}
						<button onclick={() => displayPrefs.setEcEinheit(u)}
							class="px-3 py-2 rounded-lg text-xs font-medium transition-colors
								{prefs.ec_einheit === u ? 'bg-gb-green text-gb-bg' : 'bg-gb-bg text-gb-text-muted border border-gb-border'}">
							{u}
						</button>
					{/each}
				</div>
			</div>
		</div>
	</div>

	<!-- System-Faktor -->
	<div class="space-y-3">
		<h2 class="text-sm font-semibold text-gb-text-muted uppercase tracking-wide">System-Faktor</h2>
		<div class="bg-gb-surface rounded-xl p-4 space-y-3">
			<p class="text-xs text-gb-text-muted">
				Multiplikator auf die Dünger-Dosierung pro Anbausystem. Wissenschaftliche Defaults — nur ändern,
				wenn dein Setup nachweislich abweicht.
			</p>
			{#each SYSTEMS as sys}
				{@const isOverride = prefs.system_faktor[sys.key] !== undefined}
				<div class="flex items-center justify-between gap-3 border-t border-gb-border pt-3 first:border-t-0 first:pt-0">
					<div class="min-w-0">
						<p class="font-medium text-sm">{sys.label}</p>
						<p class="text-xs text-gb-text-muted">
							Default {SYSTEM_FAKTOR_DEFAULTS[sys.key].toFixed(2)}{isOverride ? ' · überschrieben' : ''}
						</p>
					</div>
					<div class="flex items-center gap-2 shrink-0">
						<input type="number" step="0.01" min="0.3" max="1.2"
							value={sysVal(sys.key).toFixed(2)}
							onchange={(e) => setSysVal(sys.key, (e.target as HTMLInputElement).value)}
							class="w-20 bg-gb-bg border border-gb-border rounded-lg px-2 py-1.5 text-sm text-right" />
						{#if isOverride}
							<button onclick={() => displayPrefs.resetSystemFaktor(sys.key)}
								class="text-xs text-gb-text-muted underline">Reset</button>
						{/if}
					</div>
				</div>
			{/each}
		</div>
	</div>

	<!-- Anbau & Recht -->
	<div class="space-y-3">
		<h2 class="text-sm font-semibold text-gb-text-muted uppercase tracking-wide">Anbau &amp; Recht</h2>
		<div class="bg-gb-surface rounded-xl p-4 space-y-3">
			<div class="flex items-center justify-between gap-3">
				<div class="min-w-0">
					<p class="font-medium text-sm">Erwachsene im Haushalt</p>
					<p class="text-xs text-gb-text-muted">Volljährige (18+) — je Person 3 Pflanzen erlaubt</p>
				</div>
				<div class="flex items-center gap-2 shrink-0">
					<button onclick={() => householdStore.decrement()} aria-label="Weniger Erwachsene"
						disabled={household.adults <= 1}
						class="w-11 h-11 rounded-lg bg-gb-bg border border-gb-border text-xl font-bold leading-none disabled:opacity-40 hover:bg-gb-surface-2 transition-colors">
						−
					</button>
					<span class="w-8 text-center font-bold text-lg tabular-nums">{household.adults}</span>
					<button onclick={() => householdStore.increment()} aria-label="Mehr Erwachsene"
						disabled={household.adults >= 20}
						class="w-11 h-11 rounded-lg bg-gb-bg border border-gb-border text-xl font-bold leading-none disabled:opacity-40 hover:bg-gb-surface-2 transition-colors">
						+
					</button>
				</div>
			</div>

			<div class="flex items-center justify-between pt-3 border-t border-gb-border text-sm">
				<span class="text-gb-text-muted">Erlaubtes Pflanzen-Limit</span>
				<span class="font-bold">{compliance.limit} Pflanzen</span>
			</div>

			{#if compliance.over}
				<div class="bg-gb-warning/10 border border-gb-warning/30 rounded-lg p-3">
					<p class="text-xs text-gb-warning font-medium leading-relaxed">
						⚠️ {compliance.current} Pflanzen in aktiven Grows — über dem Limit von {compliance.limit}.
						Erhöhe die Personenzahl oder reduziere Pflanzen.
					</p>
				</div>
			{:else}
				<p class="text-xs text-gb-text-muted">
					Aktuell {compliance.current} Pflanze{compliance.current === 1 ? '' : 'n'} in aktiven Grows.
				</p>
			{/if}

			<p class="text-[11px] text-gb-text-muted leading-relaxed border-t border-gb-border pt-3">
				Deutschland (KCanG): max. 3 lebende Pflanzen <strong>pro volljähriger Person</strong> im Haushalt
				gleichzeitig. <span class="text-gb-text-dim">Keine Rechtsberatung.</span>
			</p>
			<a href="/legal?tab=cannabis" class="block text-xs text-gb-green font-medium">Mehr zum Cannabis-Recht →</a>
		</div>
	</div>

	<!-- Speicher -->
	<div class="space-y-3">
		<h2 class="text-sm font-semibold text-gb-text-muted uppercase tracking-wide">Speicher</h2>
		<div class="bg-gb-surface rounded-xl p-4 space-y-3">
			{#if storage}
				<div class="space-y-1.5">
					<div class="flex items-center justify-between text-xs">
						<span class="text-gb-text-muted">Lokaler Speicher</span>
						<span class="font-medium">{fmtMB(storage.used)} MB{storage.quota ? ` / ${fmtMB(storage.quota)} MB` : ''}</span>
					</div>
					{#if storage.quota}
						<div class="h-1.5 bg-gb-bg rounded-full overflow-hidden">
							<div class="h-full rounded-full {storage.percent > 85 ? 'bg-gb-danger' : 'bg-gb-green'}"
								style="width: {Math.max(2, Math.min(100, storage.percent))}%"></div>
						</div>
					{/if}
				</div>
			{/if}

			<p class="text-[11px] text-gb-text-muted leading-relaxed">
				Fotos &amp; Check-ins werden lokal auf dem Gerät gespeichert. Sichere sie regelmäßig per Export (unten).
			</p>
		</div>
	</div>

	<!-- Daten -->
	<div class="space-y-3">
		<h2 class="text-sm font-semibold text-gb-text-muted uppercase tracking-wide">Daten</h2>
		<div class="bg-gb-surface rounded-xl p-4 space-y-3">
			<div class="flex gap-3">
				<button onclick={async () => {
						try {
							const path = await downloadBackup();
							toastStore.success(`Backup gespeichert: ${path}`);
						} catch (e) {
							toastStore.error('Backup fehlgeschlagen: ' + ((e as any)?.message ?? 'unbekannt'));
						}
					}}
					class="flex-1 bg-gb-green/10 border border-gb-green/20 text-gb-green font-medium text-sm py-2.5 rounded-lg hover:bg-gb-green/20 transition-colors">
					📦 Export
				</button>
				<label class="flex-1 bg-gb-info/10 border border-gb-info/20 text-gb-info font-medium text-sm py-2.5 rounded-lg hover:bg-gb-info/20 transition-colors text-center cursor-pointer">
					📥 Import
					<input type="file" accept=".json" class="hidden" onchange={async (e) => {
						const input = e.target as HTMLInputElement;
						if (!input.files?.[0]) return;
						const text = await readFileAsText(input.files[0]);
						const result = await importBackup(text);
						if (result.success) {
							toastStore.success(`${result.keys} Datensätze importiert`);
							setTimeout(() => window.location.reload(), 1500);
						} else {
							toastStore.add({ message: result.error ?? 'Import fehlgeschlagen', type: 'warning', icon: '⚠️' });
						}
					}} />
				</label>
			</div>
			<p class="text-xs text-gb-text-muted text-center">Sichere deine Daten als JSON-Datei</p>
		</div>
	</div>

	<!-- Danger Zone -->
	<div class="space-y-3">
		<button onclick={() => showDangerZone = !showDangerZone}
			class="text-xs text-gb-danger flex items-center gap-1">
			<span>{showDangerZone ? '▼' : '▶'}</span>
			Danger Zone
		</button>
		{#if showDangerZone}
			<div class="bg-gb-danger/5 border border-gb-danger/20 rounded-xl p-4 space-y-3">
				<button onclick={resetOnboarding}
					class="w-full bg-gb-warning/10 text-gb-warning font-medium text-sm py-2 rounded-lg hover:bg-gb-warning/20 transition-colors"
					style="min-height:44px">
					🔄 Onboarding erneut anzeigen
				</button>
				<button onclick={resetXP}
					class="w-full bg-gb-danger/10 text-gb-danger font-medium text-sm py-2 rounded-lg hover:bg-gb-danger/20 transition-colors"
					style="min-height:44px">
					XP + Streak zurücksetzen
				</button>
				<button onclick={resetAll}
					class="w-full bg-gb-danger text-white font-medium text-sm py-2 rounded-lg hover:bg-gb-danger/80 transition-colors"
					style="min-height:44px">
					🗑️ Alles löschen (lokal)
				</button>
			</div>
		{/if}
	</div>

	<!-- v1.4.0: Generischer Confirm-Sheet (ersetzt natives confirm()) -->
	{#if pendingConfirm}
		<div class="fixed inset-0 bg-black/60 z-50 flex items-end sm:items-center justify-center p-4"
			onclick={closeConfirm}
			onkeydown={(e) => { if (e.key === 'Escape') closeConfirm(); }}
			role="presentation">
			<div class="bg-gb-surface w-full max-w-sm rounded-2xl p-5 space-y-4"
				onclick={(e) => e.stopPropagation()}
				onkeydown={(e) => e.stopPropagation()}
				role="dialog" aria-modal="true" tabindex="-1">
				<div>
					<p class="font-semibold text-base">{pendingConfirm.title}</p>
					<p class="text-sm text-gb-text-muted mt-2">{pendingConfirm.message}</p>
				</div>
				{#if pendingConfirm.typeToConfirm}
					<div>
						<label for="confirm-type" class="text-xs text-gb-text-muted">Tippe <span class="font-mono text-gb-danger">{pendingConfirm.typeToConfirm}</span></label>
						<input id="confirm-type" type="text" bind:value={confirmTypeText}
							class="w-full bg-gb-bg border border-gb-border rounded-lg px-3 mt-1 text-sm"
							style="min-height:44px"
							placeholder={pendingConfirm.typeToConfirm} autocapitalize="characters" />
					</div>
				{/if}
				<div class="flex gap-3 pt-1">
					<button onclick={closeConfirm}
						class="flex-1 bg-gb-bg border border-gb-border text-gb-text font-medium rounded-xl"
						style="min-height:48px">
						Abbrechen
					</button>
					<button onclick={runConfirm}
						disabled={!!pendingConfirm.typeToConfirm && confirmTypeText !== pendingConfirm.typeToConfirm}
						class="flex-1 {pendingConfirm.danger ? 'bg-gb-danger text-white' : 'bg-gb-green text-gb-bg'} font-medium rounded-xl disabled:opacity-50"
						style="min-height:48px">
						{pendingConfirm.confirmLabel}
					</button>
				</div>
			</div>
		</div>
	{/if}


	<!-- Footer -->
	<div class="flex justify-center gap-4 text-xs text-gb-text-muted pt-4">
		<a href="/legal" class="hover:text-gb-text">Rechtliches</a>
		<span>·</span>
		<span>v{__APP_VERSION__}</span>
	</div>
</div>
