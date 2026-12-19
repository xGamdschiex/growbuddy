<script lang="ts">
	/**
	 * „Blüte starten“ (v1.7.9): ein Knopf statt Check-in mit Phase von Hand.
	 * - legt einen Check-in „Bloom W1 T1“ an → ab dann rechnen Phase, Rechner (Blüte-Dünger ab Tag 1),
	 *   Statistik und die VPD-Automatik am Pi (über die Grow-Info) mit Blüte
	 * - Photo-Sorte im Zelt: Lampe optional gleich auf 12 h stellen (Startzeit bleibt, nur nach Bestätigung hier)
	 */
	import { onMount } from 'svelte';
	import { growStore } from '$lib/stores/grow';
	import type { Grow } from '$lib/stores/grow';
	import { devicesStore, INITIAL_DEVICES_STATE, linkedGrowId, timerEnd, type DevicesState } from '$lib/stores/devices';
	import { activeGrows } from '$lib/stores/grow';
	import { toastStore } from '$lib/stores/toast';
	import { hapticSuccess, hapticError, hapticMedium } from '$lib/utils/haptic';

	let { grow, phase }: { grow: Grow; phase: string } = $props();

	let dev = $state<DevicesState>(INITIAL_DEVICES_STATE);
	let active = $state<Grow[]>([]);
	onMount(() => {
		const subs = [devicesStore.subscribe((v) => (dev = v)), activeGrows.subscribe((v) => (active = v)), devicesStore.start()];
		return () => subs.forEach((u) => u());
	});

	let open = $state(false);
	let busy = $state(false);
	let setLamp = $state(true);
	let isPhoto = $derived(grow.strain_type !== 'auto');
	let inTent = $derived(dev.gate === 'ok' && linkedGrowId(dev, active.map((g) => g.id)) === grow.id);
	let lamp = $derived(dev.devices.find((d) => d.kind === 'lamp' && d.online) ?? null);
	let timer = $derived(lamp?.timerCfg ?? null);
	let canSetLamp = $derived(isPhoto && inTent && !!lamp?.caps.timer && !!timer && timer.minutes !== 720);
	let newEnd = $derived(timer ? timerEnd({ start: timer.start, minutes: 720 }) : '');
	// Liegt „jetzt“ nach dem neuen Licht-Ende? Dann geht die Lampe mit der Umstellung sofort aus.
	let offNow = $derived.by(() => {
		if (!timer) return false;
		const [h, m] = timer.start.split(':').map(Number);
		const d = new Date();
		const since = ((d.getHours() * 60 + d.getMinutes()) - (h * 60 + m) + 1440) % 1440;
		return since >= 720 && since < timer.minutes;
	});

	async function start() {
		if (busy) return;
		busy = true;
		hapticMedium();
		await growStore.addCheckIn({
			grow_id: grow.id,
			phase: 'Bloom',
			week: 1,
			day: 1,
			photo_data: null,
			photos_data: [],
			temp: null,
			rh: null,
			vpd: null,
			ec_measured: null,
			ph_measured: null,
			watered: false,
			nutrients_given: false,
			water_ml: null,
			nutrient_ml: null,
			training: null,
			notes: '🌸 Blüte gestartet',
		});
		let lampMsg = '';
		if (canSetLamp && setLamp && lamp && timer) {
			const res = await devicesStore.sendTimer(lamp.key, { start: timer.start, minutes: 720 });
			lampMsg = res.ok ? ` · Lampe 12/12 (${timer.start}–${newEnd})` : ' · Lampe NICHT umgestellt – bitte unter Geräte prüfen';
			if (!res.ok) hapticError();
		}
		busy = false;
		open = false;
		hapticSuccess();
		toastStore.success(`Blüte ab heute${lampMsg}`);
	}
</script>

{#if ['Seedling', 'Clone', 'Veg'].includes(phase)}
	<button type="button" onclick={() => (open = true)}
		class="w-full bg-gb-accent/10 border border-gb-accent/30 text-gb-text rounded-lg py-3 text-sm font-semibold hover:bg-gb-accent/20">
		🌸 Blüte starten
	</button>
{/if}

{#if open}
	<!-- svelte-ignore a11y_click_events_have_key_events -->
	<div class="fixed inset-0 z-[200] bg-black/60 flex items-end sm:items-center justify-center p-4 pb-24" role="presentation" onclick={() => (open = false)}>
		<!-- svelte-ignore a11y_click_events_have_key_events -->
		<div class="bg-gb-surface rounded-2xl p-5 w-full max-w-sm space-y-3 border border-gb-border" role="dialog" aria-modal="true" tabindex="-1" onclick={(e) => e.stopPropagation()}>
			<h3 class="font-bold text-lg">🌸 Blüte ab heute starten?</h3>
			<ul class="text-sm text-gb-text-muted space-y-1.5 leading-relaxed">
				<li>• Heute zählt als <span class="text-gb-text">Blüte Woche 1, Tag 1</span>.</li>
				<li>• Der Rechner nimmt ab der nächsten Gabe das <span class="text-gb-text">Blüte-Schema</span> und zählt die Tage mit.</li>
				<li>• Statistik, Klima-Ziele und die VPD-Automatik am Pi folgen der Blüte (VPD-Kurve 1,2 → 1,5 kPa).</li>
				{#if !isPhoto}<li>• Autoflower: Licht bleibt, wie es ist (Autos blühen unabhängig von der Lichtdauer).</li>{/if}
			</ul>

			{#if isPhoto && inTent && timer}
				{#if timer.minutes === 720}
					<p class="text-sm text-gb-green">✓ Lampe läuft schon 12/12 ({timer.start}–{timerEnd(timer)}).</p>
				{:else if canSetLamp}
					<label class="flex items-start gap-3 bg-gb-bg/60 rounded-lg p-3 text-sm">
						<input type="checkbox" bind:checked={setLamp} class="mt-1" />
						<span>
							Lampe auf <b>12 h Licht / 12 h dunkel</b> stellen: {timer.start}–{newEnd} (bisher {(timer.minutes / 60).toFixed(0)} h bis {timerEnd(timer)}).
							<span class="block text-[11px] text-gb-text-muted mt-1">Startzeit, Sonnenauf-/-untergang und Helligkeit bleiben. Die Dunkelphase muss wirklich dunkel sein (keine Lichtlecks).</span>
							{#if offNow}<span class="block text-[11px] text-gb-warning mt-1">Es ist schon nach {newEnd} – die Lampe geht mit der Umstellung sofort aus.</span>{/if}
						</span>
					</label>
				{/if}
			{:else if isPhoto}
				<p class="text-sm text-gb-warning">Photo-Sorte: Licht selbst auf 12 h / 12 h stellen – sonst blüht sie nicht.</p>
			{/if}

			{#if isPhoto}
				<p class="text-[11px] text-gb-text-muted leading-relaxed">12/12 bis zur Ernte. Später auf 11/13 zu kürzen bringt laut Studien nichts – weniger Licht heißt eher weniger Ertrag. Untersucht wurde eher das Gegenteil (13 h Licht bei manchen Sorten mehr Ertrag, sortenabhängig).</p>
			{/if}

			<div class="flex gap-2 pt-1">
				<button type="button" onclick={() => (open = false)} class="flex-1 bg-gb-surface-2 rounded-lg text-sm font-medium" style="min-height:44px">Abbrechen</button>
				<button type="button" onclick={start} disabled={busy} class="flex-1 bg-gb-accent text-white rounded-lg text-sm font-semibold disabled:opacity-50" style="min-height:44px">
					{busy ? '…' : 'Blüte starten'}
				</button>
			</div>
		</div>
	</div>
{/if}
