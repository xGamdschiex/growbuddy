<script lang="ts">
	import '../app.css';
	import { page } from '$app/stores';
	import { goto } from '$app/navigation';
	import { onboardingStore } from '$lib/stores/onboarding';
	import { reminderStore } from '$lib/stores/reminders';
	import { toastStore } from '$lib/stores/toast';
	import { hasCheckinToday, currentStreak } from '$lib/stores/streak';
	import { growStore } from '$lib/stores/grow';
	import type { GrowState, Grow, CheckIn } from '$lib/stores/grow';
	import { t } from '$lib/i18n';
	import { hapticLight } from '$lib/utils/haptic';
	import InstallPrompt from '$lib/components/InstallPrompt.svelte';
	import type { Toast } from '$lib/stores/toast';
	import type { Snippet } from 'svelte';
	import { onMount } from 'svelte';
	import { logger } from '$lib/utils/logger';
	import { startVpdFollow } from '$lib/utils/vpd-follow';
	import { startGrowCardSync } from '$lib/utils/grow-card';
	import { shouldShowBackupReminder, markReminderShown } from '$lib/utils/backup-reminder';

	let { children }: { children: Snippet } = $props();
	let toasts = $state<Toast[]>([]);
	let onboarding = $state<any>({ completed: false });
	let tr = $state<any>((k: string) => k);
	// Reaktive Subscriptions (Tab-Wechsel-Bug: $derived.by sah Store-Updates nicht)
	let growState = $state<GrowState>({ grows: [], checkins: [] });
	onMount(() => {
		// Persistenten Speicher anfragen → OS verdrängt lokale Daten/Fotos nicht (Durability)
		try { navigator.storage?.persist?.(); } catch { /* nicht unterstützt */ }
		startVpdFollow(); // VPD-Ziel der Bridge folgt der Grow-Phase (nur wenn Geräte-Daten abgerufen werden)
		startGrowCardSync(); // Grow-Kurzinfo (letztes Gießen, EC) fürs Pi-Display
		const subs = [
			onboardingStore.subscribe(v => onboarding = v),
			growStore.subscribe(v => growState = v),
			toastStore.subscribe(v => toasts = v),
			t.subscribe(v => tr = v),
		];
		return () => subs.forEach(u => u());
	});

	let showUpdateBanner = $state(false);
	let waitingSW: ServiceWorker | null = null;

	let currentPath = $derived($page.url.pathname);
	let isOnboardingPage = $derived(currentPath === '/onboarding');
	let hydrated = $state(false);
	let onboardingDone = $derived.by(() => {
		if (!hydrated) return false;
		return onboarding.completed;
	});
	let showNav = $derived(onboardingDone && !isOnboardingPage);

	// Offline Status
	let isOffline = $state(false);

	// Hydration einmalig setzen
	$effect(() => {
		if (!hydrated) hydrated = true;
	});

	// Onboarding-Redirect nur bei tatsächlichem Bedarf — re-runs minimieren
	let lastRedirectFor = $state<string | null>(null);
	$effect(() => {
		if (!hydrated) return;
		if (isOnboardingPage) return;
		if (onboarding.completed) return;
		const key = currentPath;
		if (lastRedirectFor === key) return; // bereits in dieser Session umgeleitet
		lastRedirectFor = key;
		logger.info('[onboarding] redirect', { from: currentPath, to: '/onboarding' });
		goto('/onboarding', { replaceState: true });
	});

	// Reminder-Timer beim App-Start wiederherstellen + Missed-Check-in prüfen
	$effect(() => {
		if (typeof window === 'undefined') return;
		reminderStore.init();

		// Nach Hydration: heute noch kein Check-in?
		setTimeout(() => {
			let hasToday = false;
			hasCheckinToday.subscribe(v => hasToday = v)();
			let streak: any;
			currentStreak.subscribe(v => streak = v)();
			reminderStore.checkMissedToday(hasToday, streak?.current ?? 0);
		}, 2000);

		// Backup-Reminder (Tester-Schutz): nach 5s checken ob Toast nötig
		setTimeout(() => {
			let count = 0;
			growStore.subscribe(s => count = s.checkins.length)();
			if (shouldShowBackupReminder(count)) {
				markReminderShown();
				toastStore.info('💾 Backup empfohlen — Profil → Daten → Export');
			}
		}, 5000);
	});

	// Service Worker Update-Flow
	$effect(() => {
		if (typeof window === 'undefined' || !('serviceWorker' in navigator)) return;

		navigator.serviceWorker.ready.then(reg => {
			if (reg.waiting) {
				waitingSW = reg.waiting;
				showUpdateBanner = true;
			}
			reg.addEventListener('updatefound', () => {
				const newWorker = reg.installing;
				if (!newWorker) return;
				newWorker.addEventListener('statechange', () => {
					if (newWorker.state === 'installed' && navigator.serviceWorker.controller) {
						waitingSW = newWorker;
						showUpdateBanner = true;
					}
				});
			});
		});

		// Reload wenn neuer SW übernommen hat
		let refreshing = false;
		navigator.serviceWorker.addEventListener('controllerchange', () => {
			if (refreshing) return;
			refreshing = true;
			window.location.reload();
		});

		// SW → Client Messages (z.B. NAVIGATE aus notificationclick)
		navigator.serviceWorker.addEventListener('message', (event) => {
			if (event.data?.type === 'NAVIGATE' && event.data.url) {
				goto(event.data.url);
			}
		});
	});

	function applyUpdate() {
		if (waitingSW) waitingSW.postMessage({ type: 'SKIP_WAITING' });
		showUpdateBanner = false;
	}
	function dismissUpdate() {
		showUpdateBanner = false;
	}

	// Offline listener
	$effect(() => {
		if (typeof window === 'undefined') return;

		const goOffline = () => isOffline = true;
		const goOnline = () => isOffline = false;
		isOffline = !navigator.onLine;
		window.addEventListener('offline', goOffline);
		window.addEventListener('online', goOnline);

		return () => {
			window.removeEventListener('offline', goOffline);
			window.removeEventListener('online', goOnline);
		};
	});

	const navItems = [
		{ href: '/', icon: 'home', key: 'nav.home' },
		{ href: '/grow', icon: 'sprout', key: 'nav.grow' },
		// v1.7.9: Düngerrechner als eigener Reiter (wichtigstes Werkzeug, vorher nur unter Tools)
		{ href: '/calc', icon: 'flask', key: 'nav.calc' },
		{ href: '/tools', icon: 'wrench', key: 'nav.tools' },
		{ href: '/profile', icon: 'user', key: 'nav.profile' },
	] as const;

	function isActive(href: string): boolean {
		if (href === '/') return currentPath === '/';
		return currentPath.startsWith(href);
	}
</script>

<!-- Offline Banner -->
{#if isOffline}
	<div class="fixed top-0 inset-x-0 z-[110] bg-gb-warning text-gb-bg text-center py-1.5 text-xs font-medium animate-[slideDown_0.3s_ease-out]">
		📡 Offline — Daten werden lokal gespeichert
	</div>
{/if}

<!-- Update Banner -->
{#if showUpdateBanner}
	<div class="fixed top-{isOffline ? '8' : '0'} inset-x-0 z-[108] px-4 pt-3 pb-2 animate-[slideDown_0.3s_ease-out]">
		<div class="max-w-lg mx-auto bg-gb-surface border border-gb-info/30 rounded-xl p-4 flex items-center gap-3 shadow-lg">
			<span class="text-2xl">✨</span>
			<div class="flex-1 min-w-0">
				<p class="font-medium text-sm">Update verfügbar</p>
				<p class="text-xs text-gb-text-muted">Neue Version bereit — App wird neu geladen</p>
			</div>
			<button onclick={applyUpdate}
				class="bg-gb-info text-white font-semibold text-xs px-3 py-1.5 rounded-lg shrink-0">
				Aktualisieren
			</button>
			<button onclick={dismissUpdate} aria-label="Später"
				class="text-gb-text-muted text-xs shrink-0">
				✕
			</button>
		</div>
	</div>
{/if}

<!-- PWA Install Banner (iOS + Chrome/Android) -->
{#if showNav}
	<InstallPrompt />
{/if}

<!-- Toast Notifications -->
{#if toasts.length > 0}
	<div class="fixed top-4 inset-x-0 z-[100] flex flex-col items-center gap-2 pointer-events-none px-4">
		{#each toasts as toast (toast.id)}
			<div class="pointer-events-auto max-w-sm w-full px-4 py-2.5 rounded-xl shadow-lg text-sm font-medium
				animate-[slideDown_0.3s_ease-out]
				{toast.type === 'xp' ? 'bg-gb-green/90 text-gb-bg' :
				 toast.type === 'achievement' ? 'bg-gb-accent/90 text-white' :
				 toast.type === 'success' ? 'bg-gb-green/90 text-gb-bg' :
				 toast.type === 'warning' ? 'bg-gb-warning/90 text-gb-bg' :
				 'bg-gb-surface-2 text-gb-text'}">
				{#if toast.icon}<span class="mr-1">{toast.icon}</span>{/if}
				{toast.message}
			</div>
		{/each}
	</div>
{/if}

<!-- Main Content -->
<main class="{showNav ? 'pb-20' : ''} min-h-screen" style="padding-top: env(safe-area-inset-top, 0px)">
	{@render children()}
</main>

<!-- Bottom Navigation (nur wenn Onboarding fertig) -->
{#if showNav}
<nav class="fixed bottom-0 inset-x-0 bg-gb-surface border-t border-gb-border safe-bottom z-50">
	<div class="flex justify-around items-center h-16 max-w-lg mx-auto">
		{#each navItems as item}
			{@const active = isActive(item.href)}
			<a
				href={item.href}
				onclick={() => hapticLight()}
				class="flex flex-col items-center gap-0.5 px-1 py-2 text-xs nav-link min-w-0 flex-1
					{active ? 'text-gb-green' : 'text-gb-text-muted hover:text-gb-text'}"
			>
				<!-- v1.4.8: Icon-Container mit smooth scale bei active -->
				<span class="flex items-center justify-center h-7 w-12 rounded-full nav-icon-bg {active ? 'bg-gb-green/15 nav-icon-active' : ''}">
					<svg class="w-6 h-6" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
						{#if item.icon === 'home'}
							<path d="M3 12l2-2m0 0l7-7 7 7M5 10v10a1 1 0 001 1h3m10-11l2 2m-2-2v10a1 1 0 01-1 1h-3m-4 0a1 1 0 01-1-1v-4a1 1 0 011-1h2a1 1 0 011 1v4a1 1 0 01-1 1" />
						{:else if item.icon === 'sprout'}
							<path d="M12 22V16m0 0c-2-4-6-6-10-6 4 0 8-2 10-6 2 4 6 6 10 6-4 0-8 2-10 6z" />
						{:else if item.icon === 'flask'}
							<path d="M9 3h6M10 3v6.5L4.6 18.4A1.75 1.75 0 006.1 21h11.8a1.75 1.75 0 001.5-2.6L14 9.5V3M7.5 15h9" />
						{:else if item.icon === 'wrench'}
							<path d="M14.7 6.3a1 1 0 000 1.4l1.6 1.6a1 1 0 001.4 0l3.77-3.77a6 6 0 01-7.94 7.94l-6.91 6.91a2.12 2.12 0 01-3-3l6.91-6.91a6 6 0 017.94-7.94l-3.76 3.76z" />
						{:else if item.icon === 'user'}
							<path d="M20 21v-2a4 4 0 00-4-4H8a4 4 0 00-4 4v2m8-10a4 4 0 100-8 4 4 0 000 8z" />
						{/if}
					</svg>
				</span>
				<span class="{active ? 'font-semibold' : ''}">{tr(item.key)}</span>
				<!-- v1.4.8: Active-Dot-Indicator -->
				<span class="nav-dot {active ? 'nav-dot-active' : ''}"></span>
			</a>
		{/each}
	</div>
</nav>

<style>
	.nav-link { position: relative; transition: color var(--anim-fast, 150ms) ease; }
	.nav-icon-bg {
		transition: background-color var(--anim-fast, 150ms) ease, transform var(--anim-medium, 250ms) var(--ease-spring, cubic-bezier(0.34, 1.56, 0.64, 1));
	}
	.nav-icon-active { transform: scale(1.08); }
	.nav-dot {
		display: block;
		width: 4px; height: 4px;
		border-radius: 50%;
		background: var(--color-gb-green);
		opacity: 0;
		transform: translateY(-2px) scale(0.5);
		transition: opacity var(--anim-medium, 250ms) ease, transform var(--anim-medium, 250ms) var(--ease-spring);
		margin-top: 1px;
	}
	.nav-dot-active { opacity: 1; transform: translateY(0) scale(1); }
</style>
{/if}
