<script lang="ts">
	import { xpStore } from '$lib/stores/xp';
	import { t } from '$lib/i18n';
	import { getAllFeedLines, getFeedLine } from '$lib/calc/feedlines/registry';
	import { WASSER_PROFILE } from '$lib/calc/schema';
	import type { FeedLine } from '$lib/calc/feedlines/types';
	import { getWochenForPhase } from '$lib/calc/feedlines/types';
	import { calculate, clampKorrektur, formatECValue, KORREKTUR_MIN, KORREKTUR_MAX } from '$lib/calc/nutrients';
	import type { CalcResult, CalcInput } from '$lib/calc/nutrients';
	import { growStore } from '$lib/stores/grow';
	import { toastStore } from '$lib/stores/toast';
	import { calcStore, type CalcState } from '$lib/stores/calc';
	import { hapticSuccess } from '$lib/utils/haptic';
	import { toMsPerCm, fromMsPerCm, EC_EINHEITEN, ecStep } from '$lib/calc/units';
	import { displayPrefs } from '$lib/stores/display-prefs';
	import { currentPhasePosition, dayKey, dayKeyMinusDays, daysBetween } from '$lib/utils/phase';
	import { getActiveStrainEntries } from '$lib/utils/grow-strains';
	import { waterEntries } from '$lib/utils/water-usage';
	import FeedCurve from '$lib/components/FeedCurve.svelte';
	import CountUp from '$lib/components/CountUp.svelte';
	import Card from '$lib/components/ui/Card.svelte';
	import Chip from '$lib/components/ui/Chip.svelte';
	import Banner from '$lib/components/ui/Banner.svelte';
	import { goto } from '$app/navigation';
	import { onMount } from 'svelte';
	import { devicesStore, INITIAL_DEVICES_STATE, linkedGrowId } from '$lib/stores/devices';
	import type { DevicesState } from '$lib/stores/devices';

	let tr = $state<(k: string, params?: Record<string, string | number>) => string>((k) => k);

	onMount(() => {
		const subs = [
			t.subscribe(v => tr = v),
			displayPrefs.subscribe(p => {
				if (calcState && calcState.ec_einheit !== p.ec_einheit) {
					updateState({ ec_einheit: p.ec_einheit });
				}
			}),
		];
		return () => subs.forEach(u => u());
	});
	const feedlines = getAllFeedLines();

	// Calc-State aus Store laden & mit Store synchronisieren
	let calcState = $state<CalcState>({
		feedline_id: 'athena-pro', phase: 'Veg', woche: 1, tag: 1, reservoir: 10,
		medium: 'coco', system: 'topf', hat_ro: false, ec_einheit: 'mS/cm',
		wasserprofil: 'Mainz Petersaue',
		custom_ca: 50, custom_mg: 10, custom_ec: 0.3, custom_ph: 7.0,
		calmag_typ: 'A', faktor_modus: 'Auto', faktor_manuell: 100,
		einfach_modus: true, ever_used: false,
	});
	// Initial load
	$effect(() => {
		const unsub = calcStore.subscribe(s => { calcState = s; });
		return unsub;
	});

	function updateState(patch: Partial<CalcState>) {
		calcStore.patch(patch);
	}

	let isCustomWater = $derived(calcState.wasserprofil === 'Benutzerdefiniert');

	let feedline = $derived(getFeedLine(calcState.feedline_id));
	let phasen = $derived(feedline ? feedline.phasen.map(p => p.name) : []);
	let wochen = $derived(feedline ? getWochenForPhase(feedline, calcState.phase) : []);

	function switchFeedline(id: string) {
		autoFillFromGrow = false;
		const line = getFeedLine(id);
		if (line) {
			updateState({
				feedline_id: id,
				phase: line.phasen[0]?.name ?? 'Veg',
				woche: 1,
				tag: 1,
			});
		}
	}

	let result = $state<CalcResult | null>(null);
	let error: string | null = $state(null);
	let xpAwarded = false;

	// Apply-Dialog State
	let growState = $state<any>({ grows: [], checkins: [] });
	$effect(() => growStore.subscribe(v => { growState = v; }));
	let activeGrows = $derived((growState?.grows ?? []).filter((g: any) => g.status === 'active'));
	// v1.7.0: Quell-Grow = gewählter Grow > Zelt-Grow (Pi-Bridge) > erster aktiver
	let devState = $state<DevicesState>(INITIAL_DEVICES_STATE);
	$effect(() => devicesStore.subscribe((v) => { devState = v; }));
	let tentGrowId = $derived(linkedGrowId(devState, activeGrows.map((g: any) => g.id)));
	let sourceGrow = $derived(activeGrows.find((g: any) => g.id === calcState.grow_id) ?? activeGrows.find((g: any) => g.id === tentGrowId) ?? activeGrows[0]);

	// Auto-Fill: heutige Position im aktiven Grow (v1.3.34 — Lauri-Logik).
	// Berechnet aus phaseBoundaries: aktuelle Phase + heutiger W/T basierend auf Phase-Start.
	// Bei manuellem Override (User ändert phase/woche/tag selbst) → autoFill aus.
	let autoFillFromGrow = $state(true);
	// Vorphase (z.B. „Keimung" bei Seedlings) — keine Feedline-Phase → kein Dünger/Schema.
	let prePhase = $state<{ phase: string; day: number } | null>(null);
	$effect(() => {
		if (!autoFillFromGrow) { prePhase = null; return; }
		const grow = sourceGrow;
		if (!grow?.started_at) { prePhase = null; return; }
		// Wasserprofil vom aktiven Grow übernehmen (Standort Mainz/Freisen etc.), solange Auto-Fill an ist
		if (grow.wasserprofil && calcState.wasserprofil !== grow.wasserprofil) {
			updateState({ wasserprofil: grow.wasserprofil });
		}
		// Düngerlinie, Medium und System aus dem Grow übernehmen (vorher nur Phase/Woche/Tag + Wasser)
		const linePatch: Partial<CalcState> = {};
		if (grow.feedline_id && getFeedLine(grow.feedline_id) && calcState.feedline_id !== grow.feedline_id) linePatch.feedline_id = grow.feedline_id;
		const wantMedium = grow.medium === 'soil' ? 'erde' : grow.medium === 'hydro' ? 'hydro' : grow.medium === 'coco' ? 'coco' : null;
		if (wantMedium && calcState.medium !== wantMedium) linePatch.medium = wantMedium;
		if (grow.system && calcState.system !== grow.system) linePatch.system = grow.system;
		if (Object.keys(linePatch).length) updateState(linePatch);
		const checkins = (growState?.checkins ?? []) as any[];
		const pos = currentPhasePosition(grow, checkins);
		const line = getFeedLine(grow.feedline_id ?? calcState.feedline_id);
		const isRealPhase = !!line?.phasen.some((p) => p.name === pos.phase);
		if (!isRealPhase) {
			// Vorphase ohne Feedline-Schema → nur Hinweis zeigen, Rechner-Phase nicht erzwingen.
			prePhase = { phase: pos.phase, day: pos.daysIn };
			return;
		}
		prePhase = null;
		if (
			calcState.phase !== pos.phase ||
			calcState.woche !== pos.week ||
			calcState.tag !== pos.day
		) {
			updateState({ phase: pos.phase, woche: pos.week, tag: pos.day });
		}
	});

	// AutoPot-Fahrplan: Tankbetrieb startet Eintopf + 8 Tage. Vorher Handgießen-Hinweis.
	// Nur Reservoir-Systeme mit gesetztem Eintopf-Datum; kein Output-Gating.
	// v1.7.9: nächste Füllung – letzte Gabe/Tankfüllung + Verbrauch der letzten Gaben → voraussichtlich leer
	let nextFill = $derived.by(() => {
		const grow = sourceGrow;
		if (!grow) return null;
		const entries = waterEntries(((growState?.checkins ?? []) as any[]).filter((c) => c.grow_id === grow.id));
		const last = entries[entries.length - 1];
		if (!last) return null;
		const r = entries.filter((e) => e.perDay !== null).slice(-3);
		const d = r.reduce((x, e) => x + (e.gapDays ?? 0), 0);
		const rate = d > 0 ? r.reduce((x, e) => x + e.liters, 0) / d : null;
		if (!rate || rate <= 0) return null;
		const emptyAt = last.t + (last.liters / rate) * 86_400_000;
		const daysLeft = Math.round((emptyAt - Date.now()) / 86_400_000 * 10) / 10;
		const fmt = (t: number) => new Date(t).toLocaleDateString('de-DE', { weekday: 'short', day: '2-digit', month: '2-digit' });
		return { tank: last.mode === 'reservoir' || ['autopot', 'dwc', 'rdwc'].includes(grow.system ?? ''), last: fmt(last.t), liters: last.liters, rate, empty: fmt(emptyAt), daysLeft };
	});

	let tankHint = $derived.by(() => {
		const grow = sourceGrow;
		if (!grow?.potted_at) return null;
		if (!['autopot', 'dwc', 'rdwc'].includes(grow.system ?? '')) return null;
		const tankStart = dayKeyMinusDays(dayKey(new Date(grow.potted_at).getTime()), -8);
		const today = dayKey(Date.now());
		if (today >= tankStart) return null;
		return {
			daysLeft: daysBetween(today, tankStart),
			date: new Date(tankStart).toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit' }),
		};
	});

	// Klon-Info: bewurzelter Steckling → kurze Eingewöhnung (Tage) ab Eintopfen, dann Veg.
	let cloneInfo = $derived.by(() => {
		if (calcState.phase !== 'Clone') return null;
		const clone = getFeedLine(calcState.feedline_id)?.phasen.find((p) => p.name === 'Clone');
		if (!clone) return null;
		const grow = sourceGrow;
		const isSteckling = grow?.propagation === 'steckling';
		const days = isSteckling ? Math.max(0, Math.min(grow.acclimation_days ?? 4, 4)) : 4;
		let daysLeft: number | null = null;
		if (isSteckling && grow.started_at && days > 0) {
			const vegStart = dayKeyMinusDays(dayKey(new Date(grow.started_at).getTime()), -days);
			const today = dayKey(Date.now());
			if (today < vegStart) daysLeft = daysBetween(today, vegStart);
		}
		return { days, daysLeft };
	});

	let showApply = $state(false);
	let applyGrowId = $state<string>('');
	// v1.7.9: nach dem Anmischen gemessen (optional) – in der gewählten EC-Einheit
	let applyEc = $state<number | null>(null);
	let applyPh = $state<number | null>(null);
	let applyEcDev = $derived(
		applyEc !== null && applyEc > 0 && result?.ec_soll ? Math.round(((applyEc - result.ec_soll) / result.ec_soll) * 100) : null
	);

	function openApply() {
		if (activeGrows.length === 0) {
			toastStore.error('Kein aktiver Grow — erstelle zuerst einen Grow');
			return;
		}
		applyGrowId = (sourceGrow ?? activeGrows[0]).id;
		applyEc = null;
		applyPh = null;
		showApply = true;
	}

	function applyAsCheckin() {
		if (!result || !applyGrowId) return;
		const grow = activeGrows.find((g: any) => g.id === applyGrowId);
		if (!grow) return;

		const nutrient_ml = result.dosierungen
			.filter(d => d.product.einheit === 'mL')
			.reduce((sum, d) => sum + d.menge_tank, 0)
			+ (result.calmag.calmag_mL_total ?? 0)
			+ (result.calmag.mono_mg_mL_total ?? 0)
			+ (result.cleanse_mL_tank ?? 0);

		const gramProducts = result.dosierungen
			.filter(d => d.product.einheit === 'g')
			.map(d => `${d.product.name}: ${d.menge_tank}g`)
			.join(', ');
		const notes = [
			`🧪 ${result.feedline.name} ${calcState.phase} W${calcState.woche}T${calcState.tag}`,
			`EC-Soll: ${formatECValue(result.ec_soll, calcState.ec_einheit)} ${calcState.ec_einheit}, pH: ${result.ph_ziel}`,
			result.korrektur_pct ? `Korrektur ${result.korrektur_pct > 0 ? '+' : ''}${result.korrektur_pct} %` : '',
			gramProducts ? `Pulver: ${gramProducts}` : '',
		].filter(Boolean).join(' · ');

		growStore.addCheckIn({
			grow_id: grow.id,
			phase: calcState.phase,
			week: calcState.woche,
			day: calcState.tag,
			photo_data: null,
			photos_data: [],
			temp: null,
			rh: null,
			vpd: null,
			// v1.7.9: Sollwert ≠ Messwert – gemessen nur, was im Dialog eingetragen wurde
			ec_measured: applyEc !== null && applyEc > 0 ? toMsPerCm(applyEc, calcState.ec_einheit) : null,
			ec_target: result.ec_soll ? toMsPerCm(result.ec_soll, calcState.ec_einheit) : null,
			ph_measured: applyPh !== null && applyPh > 0 ? applyPh : null,
			watered: true,
			nutrients_given: true,
			water_ml: Math.round(calcState.reservoir * 1000),
			// Reservoir-Systeme: Tank angesetzt (nicht von Hand gegossen)
			water_mode: ['autopot', 'dwc', 'rdwc'].includes(grow.system ?? '') ? 'reservoir' : 'hand',
			nutrient_ml: Math.round(nutrient_ml * 10) / 10,
			training: null,
			notes,
		});

		hapticSuccess();
		toastStore.success('Check-in angelegt — Nährlösung dokumentiert');

		showApply = false;
		setTimeout(() => goto(`/grow/${grow.id}`), 400);
	}

	// Effective total_weeks: User-Override > aktiver Grow Strain (flowering_weeks) > Schema-Default.
	// v1.4.24: robuster — Grow-Bloom-Dauer auch OHNE autoFill nutzen (User wählt Woche oft manuell),
	// und das Ergebnis nie kleiner als die aktuell angefragte Bloom-Woche machen. Sonst landet der
	// User in den echten letzten Wochen nicht im Flush (Bug-Report Lauri 2026-06-18).
	let effectiveTotalWeeks = $derived.by(() => {
		// 1. Explizite User-Bloom-Dauer
		let base: number | undefined =
			calcState.bloom_weeks && calcState.bloom_weeks > 0 ? calcState.bloom_weeks : undefined;

		// 2. Sonst: flowering_weeks aus aktivem Grow (gewichteter Multi-Strain-Durchschnitt) — auch ohne autoFill
		//    v1.4.29: nur AKTIVE (nicht geerntete) Strains → nach Teilernte rechnet der Rechner
		//    mit der Restdauer der verbleibenden Sorten.
		if (base === undefined) {
			const grow = sourceGrow;
			const entries = (grow ? getActiveStrainEntries(grow) : []) as Array<{ flowering_weeks?: number; plant_count?: number }>;
			if (entries.length > 0) {
				const total = entries.reduce((s, e) => s + (e.plant_count || 0), 0);
				if (total > 0) {
					const wAvg = entries.reduce((s, e) => s + (e.flowering_weeks ?? 0) * (e.plant_count || 0), 0) / total;
					if (wAvg > 0) base = Math.round(wAvg);
				}
			}
		}

		// 3. In Bloom: nie kleiner als die aktuell gewählte Woche (User kann über die Plan-Dauer hinaus
		//    sein) → Flush wandert verlässlich an die echten letzten Wochen. WICHTIG (Fix): Fallback ist
		//    der Schema-Default (Athena 9W), NICHT 0 — sonst kollabiert total_weeks ohne aktiven Grow
		//    und ohne gesetzte Bloom-Dauer auf die aktuelle Woche, und JEDE Bloom-Woche würde als
		//    finaler Flush gerechnet (z.B. W5 → EC 0.69 „Flush" statt Peak).
		if (calcState.phase === 'Bloom' && calcState.woche > 0) {
			const bloomSchemaWochen = feedline?.phasen.find((p) => p.name === 'Bloom')?.schema_wochen ?? 9;
			base = Math.max(base ?? bloomSchemaWochen, calcState.woche);
		}

		return base && base > 0 ? base : undefined;
	});

	// Baut den Calc-Input für eine beliebige Woche (gleicher Tag + total_weeks wie der
	// Haupt-Call). Wiederverwendet vom Haupt-Effekt UND der Verlaufskurve, damit der
	// aktuelle Kurvenpunkt deckungsgleich mit dem großen EC-Soll-Wert oben ist.
	function calcInputFor(woche: number): CalcInput {
		return {
			feedline_id: calcState.feedline_id,
			wasserprofil: calcState.wasserprofil,
			phase: calcState.phase,
			woche,
			tag: calcState.tag,
			strain: '',
			reservoir_L: calcState.reservoir,
			faktor_modus: calcState.eintopf_modus ? 'Manuell' : calcState.faktor_modus,
			faktor_manuell: calcState.eintopf_modus ? 50 : calcState.faktor_manuell,
			calmag_typ: calcState.calmag_typ,
			ec_einheit: calcState.ec_einheit,
			medium: calcState.medium,
			system: calcState.system,
			hat_ro: calcState.hat_ro,
			total_weeks: effectiveTotalWeeks,
			// Korrektur nicht im Anfeucht-Modus (fix 50 %) und nicht bei organischen Lines (EC nur Richtwert)
			korrektur_pct: calcState.eintopf_modus || getFeedLine(calcState.feedline_id)?.typ === 'organisch' ? 0 : (calcState.korrektur_pct ?? 0),
			custom_wasser: isCustomWater
				? { ca: calcState.custom_ca, mg: calcState.custom_mg, ec: calcState.custom_ec, ph: calcState.custom_ph }
				: undefined,
		};
	}

	$effect(() => {
		try {
			result = calculate(calcInputFor(calcState.woche));
			error = null;
			if (!xpAwarded) { xpAwarded = true; xpStore.awardCalcUse(); }
			if (!calcState.ever_used) calcStore.markUsed();
		} catch (e) {
			result = null;
			error = e instanceof Error ? e.message : String(e);
		}
	});

	// Kurven-Metrik: EC-Soll oder Dünge-Faktor %.
	let curveMetric = $state<'ec' | 'factor'>('ec');

	// EC-Verlauf über alle Wochen der aktuellen Phase — für die Überblick-Kurve.
	// Ein calculate()-Call pro Woche (gleicher Tag + total_weeks). In Bloom bis zur
	// effektiven Gesamtdauer (Flush wandert korrekt ans Ende), sonst bis schema_wochen;
	// nie kürzer als die aktuell gewählte Woche, nie länger als max_wochen.
	let weekTrend = $derived.by(() => {
		if (!feedline) return [] as { week: number; ec: number; factor: number; label: string }[];
		const phaseConfig = feedline.phasen.find((p) => p.name === calcState.phase);
		if (!phaseConfig) return [];
		const schemaW = phaseConfig.schema_wochen;
		let n = calcState.phase === 'Bloom' ? (effectiveTotalWeeks ?? schemaW) : schemaW;
		n = Math.max(n, calcState.woche);
		n = Math.min(n, phaseConfig.max_wochen);
		if (n < 2) return [];
		const out: { week: number; ec: number; factor: number; label: string }[] = [];
		for (let w = 1; w <= n; w++) {
			try {
				const r = calculate(calcInputFor(w));
				out.push({ week: w, ec: r.ec_soll, factor: r.faktor_aktiv, label: r.intensitaet_label });
			} catch {
				/* Woche überspringen wenn kein Schema */
			}
		}
		return out;
	});

	// Helper: Stretch-Strategie übersetzen
	function stretchLabel(strategy: string): string {
		if (strategy === 'repeat_last') return tr('calc.stretch_repeat_last');
		if (strategy === 'repeat_peak') return tr('calc.stretch_repeat_peak');
		// Legacy 'hold_ec' wurde in v1.4.22 entfernt — Fallback fängt es trotzdem ab
		if (strategy === 'hold_ec') return tr('calc.stretch_repeat_last');
		if (strategy === 'peak_held') return tr('calc.stretch_peak_held');
		if (strategy === 'fade_shifted') return tr('calc.stretch_fade_shifted');
		return strategy;
	}
</script>

<div class="px-4 pt-6 max-w-lg mx-auto space-y-5 pb-8 stagger-children">
	<div class="flex items-start justify-between">
		<div>
			<h1 class="text-xl font-bold">{tr('calc.title')}</h1>
			<p class="text-gb-text-muted text-sm">{tr('calc.subtitle')}</p>
		</div>
		<!-- Modus-Toggle: Einfach / Voll (v1.3.80: 24→44px Touch-Target — primärer State-Switcher) -->
		<button
			onclick={() => calcStore.toggleEinfach()}
			class="text-xs px-4 rounded-full border shrink-0 ml-3 flex items-center justify-center font-medium
				{calcState.einfach_modus ? 'bg-gb-green/20 border-gb-green text-gb-green' : 'bg-gb-surface border-gb-border text-gb-text-muted'}"
			style="min-height:44px"
			aria-label="Modus wechseln"
		>
			{calcState.einfach_modus ? '⚡ ' + tr('calc.einfach_modus') : '⚙️ ' + tr('calc.voll_modus')}
		</button>
	</div>

	{#if calcState.einfach_modus && !calcState.ever_used}
		<Banner tone="green">
			<p class="font-medium mb-1">👋 {tr('calc.quickstart_title')}</p>
			<p class="text-gb-text-muted">{tr('calc.quickstart_desc')}</p>
		</Banner>
	{/if}

	<!-- Vorphase-Hinweis (Keimung o.ä. aus aktivem Grow) — kein Feedline-Schema -->
	{#if prePhase}
		<Banner tone="info">
			🌱 {prePhase.phase} · Tag {prePhase.day} — jetzt nur Wasser & Luftfeuchte, noch kein Dünger/Tank. Unten siehst du die Veg-Vorschau.
		</Banner>
	{/if}

	<!-- AutoPot: Tankbetrieb-Hinweis (vor dem Tank-Start von Hand gießen) -->
	{#if tankHint}
		<Banner tone="water">
			🚰 Tankbetrieb ab {tankHint.date} (in {tankHint.daysLeft} T) — bis dahin von Hand gießen.
		</Banner>
	{/if}

	<!-- Klon-Info: Dauer Klon-Schema + Resttage bis Veg -->
	{#if cloneInfo}
		<Banner tone="purple">
			✂️ Bewurzelter Steckling: {cloneInfo.days} Tage Eingewöhnung (Klon-Schema) ab dem Eintopfen, danach automatisch Veg.{#if cloneInfo.daysLeft != null} Noch {cloneInfo.daysLeft} T bis Veg.{/if}
		</Banner>
	{/if}

	{#if nextFill}
		<div class="bg-gb-surface rounded-xl p-3 text-sm flex items-start gap-3">
			<span class="text-xl leading-none">{nextFill.tank ? '🪣' : '💧'}</span>
			<div class="min-w-0">
				<p class="font-semibold">
					{#if nextFill.daysLeft <= 0}{nextFill.tank ? 'Tank vermutlich leer' : 'Gießen fällig'} (seit {nextFill.empty})
					{:else}{nextFill.tank ? 'Nächste Füllung' : 'Nächste Gabe'} etwa {nextFill.empty} · in {nextFill.daysLeft < 1.5 ? '~1 Tag' : `${Math.round(nextFill.daysLeft)} Tagen`}{/if}
				</p>
				<p class="text-[11px] text-gb-text-muted">Zuletzt {nextFill.last}: {nextFill.liters.toFixed(0)} L · Verbrauch zuletzt Ø {nextFill.rate.toFixed(1)} L/Tag (Schätzung aus den letzten Gaben)</p>
			</div>
		</div>
	{/if}

	<!-- Quell-Grow (v1.7.0) -->
	{#if activeGrows.length > 1}
		<div>
			<label for="calc-grow" class="block text-xs text-gb-text-muted mb-1">{tr('calc.source_grow')}</label>
			<select id="calc-grow" value={sourceGrow?.id ?? ''} onchange={(e) => { autoFillFromGrow = true; updateState({ grow_id: e.currentTarget.value }); }} class="w-full bg-gb-surface border border-gb-border rounded-lg px-3 py-3 text-sm">
				{#each activeGrows as g}<option value={g.id}>{g.name}{g.id === tentGrowId ? ' · 📡 Zelt' : ''}</option>{/each}
			</select>
		</div>
	{:else if sourceGrow && autoFillFromGrow}
		<p class="text-[11px] text-gb-text-muted">🌱 {tr('calc.source_grow_one', { name: sourceGrow.name })}</p>
	{/if}

	<!-- Feedline -->
	<div>
		<div class="flex items-baseline justify-between mb-1">
			<label for="calc-feedline" class="text-xs text-gb-text-muted">{tr('calc.feedline')}</label>
			<a href="/calc/schema?line={calcState.feedline_id}" class="text-[11px] text-gb-info hover:underline">📋 Schema-Tabelle</a>
		</div>
		<select id="calc-feedline" value={calcState.feedline_id} onchange={(e) => switchFeedline(e.currentTarget.value)} class="w-full bg-gb-surface border border-gb-border rounded-lg px-3 py-3 text-sm">
			{#each feedlines as fl}
				<option value={fl.id}>{fl.name} ({fl.hersteller})</option>
			{/each}
		</select>
	</div>

	<!-- Phase / Woche / Tag (auto aus aktivem Grow, manuell überschreibbar) -->
	<div class="grid grid-cols-3 gap-3">
		<div>
			<label for="calc-phase" class="block text-xs text-gb-text-muted mb-1">{tr('calc.phase')}</label>
			<select id="calc-phase" value={calcState.phase} onchange={(e) => { autoFillFromGrow = false; updateState({ phase: e.currentTarget.value, woche: 1 }); }} class="w-full bg-gb-surface border border-gb-border rounded-lg px-2 py-3 text-sm">
				{#each phasen as p}
					<option value={p}>{p}</option>
				{/each}
			</select>
		</div>
		<div>
			<label for="calc-week" class="block text-xs text-gb-text-muted mb-1">{tr('calc.week')}</label>
			<select id="calc-week" value={calcState.woche} onchange={(e) => { autoFillFromGrow = false; updateState({ woche: Number(e.currentTarget.value) }); }} class="w-full bg-gb-surface border border-gb-border rounded-lg px-2 py-3 text-sm">
				{#each wochen as w}
					<option value={w}>{w}</option>
				{/each}
			</select>
		</div>
		<div>
			<label for="calc-day" class="block text-xs text-gb-text-muted mb-1">{tr('calc.day')}</label>
			<select id="calc-day" value={calcState.tag} onchange={(e) => { autoFillFromGrow = false; updateState({ tag: Number(e.currentTarget.value) }); }} class="w-full bg-gb-surface border border-gb-border rounded-lg px-2 py-3 text-sm">
				{#each [1,2,3,4,5,6,7] as d}
					<option value={d}>{d}</option>
				{/each}
			</select>
		</div>
	</div>
	{#if !autoFillFromGrow && activeGrows.length > 0}
		<button onclick={() => { autoFillFromGrow = true; }} class="text-[11px] text-gb-info hover:underline -mt-2 mb-1">
			↻ Wieder mit Grow synchronisieren
		</button>
	{/if}

	<!-- Bloom-Dauer (für Sativas/Hazes mit 10–13W Blüte) — nur in Bloom-Phase relevant -->
	{#if calcState.phase === 'Bloom' && feedline}
		{@const schemaWochen = feedline.phasen.find(p => p.name === 'Bloom')?.schema_wochen ?? 9}
		{@const maxWochen = feedline.phasen.find(p => p.name === 'Bloom')?.max_wochen ?? 12}
		{@const minWochen = feedline.phasen.find(p => p.name === 'Bloom')?.min_wochen ?? schemaWochen}
		<div class="bg-gb-surface rounded-lg p-3">
			<div class="flex items-baseline justify-between mb-1">
				<label for="calc-bloom-weeks" class="text-xs text-gb-text-muted">{tr('calc.total_weeks_label')}</label>
				<span class="text-[11px] text-gb-text-muted">{minWochen}–{maxWochen}W · Schema {schemaWochen}W</span>
			</div>
			<div class="flex items-center gap-2">
				<input
					id="calc-bloom-weeks"
					type="range"
					min={minWochen}
					max={maxWochen}
					step="1"
					value={calcState.bloom_weeks || effectiveTotalWeeks || schemaWochen}
					oninput={(e) => updateState({ bloom_weeks: Number(e.currentTarget.value) })}
					class="flex-1 accent-gb-accent"
				/>
				<span class="text-sm font-semibold w-12 text-right">{calcState.bloom_weeks || effectiveTotalWeeks || schemaWochen}W</span>
			</div>
			<p class="text-[11px] text-gb-text-muted mt-1 leading-snug">{tr('calc.total_weeks_hint')}</p>
			{#if calcState.bloom_weeks && calcState.bloom_weeks > 0}
				<button onclick={() => updateState({ bloom_weeks: 0 })} class="text-[11px] text-gb-info hover:underline mt-1">
					↻ Auto (aus Grow/Schema)
				</button>
			{/if}
		</div>
	{/if}

	<!-- Reservoir + Medium -->
	<div class="grid grid-cols-2 gap-3">
		<div>
			<label for="calc-reservoir" class="block text-xs text-gb-text-muted mb-1">{tr('calc.reservoir')}</label>
			<input id="calc-reservoir" type="number" value={calcState.reservoir} oninput={(e) => updateState({ reservoir: Number(e.currentTarget.value) })} min="1" max="1000" step="1"
				class="w-full bg-gb-surface border border-gb-border rounded-lg px-3 py-3 text-sm" />
		</div>
		<div>
			<label for="calc-medium" class="block text-xs text-gb-text-muted mb-1">{tr('calc.medium')}</label>
			<select id="calc-medium" value={calcState.medium} onchange={(e) => { autoFillFromGrow = false; updateState({ medium: e.currentTarget.value as any }); }} class="w-full bg-gb-surface border border-gb-border rounded-lg px-2 py-3 text-sm">
				<option value="coco">{tr('grow.medium_coco')}</option>
				<option value="hydro">{tr('grow.medium_hydro')}</option>
				<option value="erde">{tr('grow.medium_soil')}</option>
			</select>
		</div>
	</div>

	<!-- Eintopf-/Anfeucht-Modus: Kokos-Block + Perlit anfeuchten & puffern (50% Faktor, volle CalMag) -->
	<button
		onclick={() => updateState({ eintopf_modus: !calcState.eintopf_modus })}
		class="w-full flex items-center justify-between gap-2 rounded-xl p-3 border transition-colors {calcState.eintopf_modus ? 'bg-gb-accent/15 border-gb-accent/40' : 'bg-gb-surface border-gb-border'}">
		<span class="text-sm {calcState.eintopf_modus ? 'text-gb-accent font-semibold' : ''}">🪴 Eintopfen / Kokos anfeuchten</span>
		<span class="text-[11px] px-2 py-0.5 rounded-full {calcState.eintopf_modus ? 'bg-gb-accent/25 text-gb-accent' : 'bg-gb-surface-2 text-gb-text-muted'}">{calcState.eintopf_modus ? 'AN' : 'AUS'}</span>
	</button>
	{#if calcState.eintopf_modus}
		<Banner tone="purple">
			<p class="font-medium mb-1">🧱 Kokos-Block + Perlit anfeuchten & puffern</p>
			<p class="text-gb-text-muted leading-relaxed">Dünger auf <b class="text-gb-text">50 % Faktor</b>, CalMag bleibt voll — Kokos bindet Ca/Mg, darum voll puffern. Block mit dieser Lösung durchtränken (grobes Ziel <b class="text-gb-text">EC ~1,2–1,5</b>, <b class="text-gb-text">pH 5,8–6,2</b>), 15–30 min ziehen lassen, Überschuss ablaufen lassen, dann eintopfen. Basis: Phase <b class="text-gb-text">Clone/Veg W1</b>.</p>
		</Banner>
	{/if}

	<!-- Anbausystem (nur im Voll-Modus ODER wenn nicht topf) -->
	{#if !calcState.einfach_modus || calcState.system !== 'topf'}
	<div>
		<span class="block text-xs text-gb-text-muted mb-1">{tr('calc.system_label')}</span>
		<div class="grid grid-cols-4 gap-2">
			{#each [
				{ val: 'topf', label: '🪴 Topf' },
				{ val: 'autopot', label: '💧 AutoPot' },
				{ val: 'dwc', label: '🫧 DWC' },
				{ val: 'rdwc', label: '♻️ RDWC' }
			] as opt}
				<button
					onclick={() => {
						autoFillFromGrow = false;
						updateState({ system: opt.val as any });
					}}
					class="px-2 py-2 rounded-lg text-xs font-medium border
						{calcState.system === opt.val ? 'bg-gb-green/20 border-gb-green text-gb-green' : 'bg-gb-surface border-gb-border text-gb-text-muted'}"
				>
					{opt.label}
				</button>
			{/each}
		</div>
		{#if calcState.system !== 'topf'}
			<p class="text-xs text-gb-text-muted mt-1">
				{#if calcState.system === 'autopot'}{tr('calc.system_hint_autopot')}
				{:else if calcState.system === 'dwc'}{tr('calc.system_hint_dwc')}
				{:else if calcState.system === 'rdwc'}{tr('calc.system_hint_rdwc')}
				{/if}
			</p>
		{/if}
	</div>
	{/if}

	<!-- ═════ VOLL-MODUS ═════ -->
	<!-- v1.3.80: Custom Chevron-Marker statt Text-Hinweis; rotiert via CSS bei [open] -->
	{#if !calcState.einfach_modus}
		<details class="calc-advanced bg-gb-surface/50 rounded-xl border border-gb-border">
			<summary class="px-4 py-3 text-sm font-medium cursor-pointer select-none flex items-center justify-between gap-2"
				style="min-height:48px">
				<span>⚙️ {tr('calc.advanced_options')}</span>
				<span class="calc-chevron text-gb-text-muted text-base leading-none" aria-hidden="true">›</span>
			</summary>
			<div class="p-4 pt-0 space-y-5">

				<!-- RO Toggle -->
				<label class="flex items-center gap-3 bg-gb-bg rounded-lg px-3 py-3">
					<input type="checkbox" checked={calcState.hat_ro} onchange={(e) => updateState({ hat_ro: e.currentTarget.checked })} class="accent-gb-green w-4 h-4" />
					<span class="text-sm">{tr('calc.ro_water')}</span>
				</label>

				<!-- Wasserprofil / Standort -->
				<div class="space-y-3">
					<div>
						<label for="calc-waterprofile" class="block text-xs text-gb-text-muted mb-1">{tr('calc.water_profile')}</label>
						<select id="calc-waterprofile" value={calcState.wasserprofil} onchange={(e) => { autoFillFromGrow = false; updateState({ wasserprofil: e.currentTarget.value }); }} class="w-full bg-gb-bg border border-gb-border rounded-lg px-3 py-3 text-sm">
							{#each WASSER_PROFILE as p}
								<option value={p.name}>{p.name}</option>
							{/each}
							<option value="Benutzerdefiniert">{tr('calc.custom_water')}</option>
						</select>
					</div>
				</div>
				{#if isCustomWater}
					<div class="grid grid-cols-2 gap-3">
						<div>
							<label for="calc-ca" class="block text-xs text-gb-text-muted mb-1">Ca (mg/L)</label>
							<input id="calc-ca" type="number" value={calcState.custom_ca} oninput={(e) => updateState({ custom_ca: Number(e.currentTarget.value) })} min="0" max="300" step="1"
								class="w-full bg-gb-bg border border-gb-border rounded-lg px-3 py-3 text-sm" />
						</div>
						<div>
							<label for="calc-mg" class="block text-xs text-gb-text-muted mb-1">Mg (mg/L)</label>
							<input id="calc-mg" type="number" value={calcState.custom_mg} oninput={(e) => updateState({ custom_mg: Number(e.currentTarget.value) })} min="0" max="100" step="1"
								class="w-full bg-gb-bg border border-gb-border rounded-lg px-3 py-3 text-sm" />
						</div>
						<div>
							<label for="calc-customec" class="block text-xs text-gb-text-muted mb-1">EC ({calcState.ec_einheit})</label>
							<input id="calc-customec" type="number"
								value={fromMsPerCm(calcState.custom_ec, calcState.ec_einheit).toFixed(calcState.ec_einheit === 'mS/cm' ? 2 : 0)}
								oninput={(e) => updateState({ custom_ec: toMsPerCm(Number(e.currentTarget.value), calcState.ec_einheit) })}
								min="0" step={ecStep(calcState.ec_einheit)}
								class="w-full bg-gb-bg border border-gb-border rounded-lg px-3 py-3 text-sm" />
						</div>
						<div>
							<label for="calc-ph" class="block text-xs text-gb-text-muted mb-1">pH</label>
							<input id="calc-ph" type="number" value={calcState.custom_ph} oninput={(e) => updateState({ custom_ph: Number(e.currentTarget.value) })} min="4" max="9" step="0.1"
								class="w-full bg-gb-bg border border-gb-border rounded-lg px-3 py-3 text-sm" />
						</div>
					</div>
					<p class="text-xs text-gb-text-muted -mt-2">{tr('calc.custom_water_hint')}</p>
				{/if}

				<!-- EC-Einheit Selector — wirkt global (via displayPrefs) -->
				<div>
					<span class="block text-xs text-gb-text-muted mb-1">EC-Einheit (App-weit)</span>
					<div class="grid grid-cols-2 gap-2">
						{#each EC_EINHEITEN as u}
							<button
								onclick={() => { displayPrefs.setEcEinheit(u); updateState({ ec_einheit: u }); }}
								class="px-3 py-2 rounded-lg text-xs font-medium border {calcState.ec_einheit === u ? 'bg-gb-green/20 border-gb-green text-gb-green' : 'bg-gb-bg border-gb-border text-gb-text-muted'}"
							>{u}</button>
						{/each}
					</div>
				</div>

				<!-- Faktor -->
				<div>
					<div class="flex items-center gap-3 mb-2">
						<span class="text-xs text-gb-text-muted">{tr('calc.factor_label')}</span>
						{#if calcState.eintopf_modus}
							<span class="text-xs px-2 py-0.5 rounded bg-gb-accent/20 text-gb-accent">🪴 Fix 50 % (Anfeuchten)</span>
						{:else}
							<button
								onclick={() => updateState({ faktor_modus: calcState.faktor_modus === 'Auto' ? 'Manuell' : 'Auto' })}
								class="text-xs px-2 py-0.5 rounded {calcState.faktor_modus === 'Auto' ? 'bg-gb-green/20 text-gb-green' : 'bg-gb-surface-2 text-gb-text-muted'}"
							>
								{calcState.faktor_modus === 'Auto' ? tr('calc.auto') : tr('calc.manual')}
							</button>
						{/if}
					</div>
					{#if calcState.faktor_modus === 'Manuell'}
						<input type="range" min="20" max="100" step="1" value={calcState.faktor_manuell} oninput={(e) => updateState({ faktor_manuell: Number(e.currentTarget.value) })}
							class="w-full accent-gb-green" />
						<p class="text-xs text-gb-text-muted text-right">{calcState.faktor_manuell}%</p>
					{/if}
				</div>
			</div>
		</details>
	{/if}

	<!-- Error -->
	{#if error}
		<Banner tone="danger">
			{error}
		</Banner>
	{/if}

	<!-- Ergebnis -->
	{#if result}
		<!-- Stretch-Hinweis -->
		{#if result.stretch_info}
			<Banner tone="purple">
				ℹ️ {tr('calc.stretch_hint').replace('{requested}', String(result.stretch_info.requested_woche)).replace('{used}', String(result.stretch_info.used_woche)).replace('{strategy}', stretchLabel(result.stretch_info.strategy))}
			</Banner>
		{/if}

		<!-- EC / pH Header -->
		<div class="grid grid-cols-2 gap-3">
			<Card tone="green" glow pad="md">
				<div class="text-center">
					<p class="text-xs text-gb-text-muted">{tr('calc.ec_target')}</p>
					<p class="text-2xl font-bold text-gb-green"><CountUp value={result.ec_soll} decimals={calcState.ec_einheit === 'mS/cm' ? 2 : 0} /></p>
					<p class="text-xs text-gb-text-muted">{calcState.ec_einheit}</p>
				</div>
			</Card>
			<Card tone="purple" glow pad="md">
				<div class="text-center">
					<p class="text-xs text-gb-text-muted">{tr('calc.ph_target')}</p>
					<p class="text-2xl font-bold text-gb-accent">{result.ph_ziel}</p>
				</div>
			</Card>
		</div>

		<!-- Dünge-Korrektur ± (v1.7.0): bei Über-/Unterversorgung in kleinen Schritten nachsteuern -->
		{#if !calcState.eintopf_modus && !result.ec_ist_richtwert}
			{@const k = calcState.korrektur_pct ?? 0}
			<div class="rounded-xl p-3 border {k < 0 ? 'bg-gb-info/10 border-gb-info/30' : k > 0 ? 'bg-gb-warning/10 border-gb-warning/30' : 'bg-gb-surface border-gb-border'}">
				<div class="flex items-center justify-between gap-2">
					<div class="min-w-0">
						<p class="text-sm font-medium">{tr('calc.korr_title')}</p>
						<p class="text-[11px] text-gb-text-muted">
							{k === 0 ? tr('calc.korr_none') : tr('calc.korr_active', { pct: (k > 0 ? '+' : '') + k })}
						</p>
					</div>
					<div class="flex items-center gap-2 shrink-0">
						<button type="button" aria-label="−" disabled={k <= KORREKTUR_MIN}
							onclick={() => updateState({ korrektur_pct: clampKorrektur(k - 5) })}
							class="w-11 h-11 rounded-lg bg-gb-surface-2 text-lg font-semibold disabled:opacity-40">−</button>
						<span class="w-14 text-center font-semibold tabular-nums">{k > 0 ? '+' : ''}{k} %</span>
						<button type="button" aria-label="+" disabled={k >= KORREKTUR_MAX}
							onclick={() => updateState({ korrektur_pct: clampKorrektur(k + 5) })}
							class="w-11 h-11 rounded-lg bg-gb-surface-2 text-lg font-semibold disabled:opacity-40">+</button>
					</div>
				</div>
				{#if k !== 0}
					<div class="flex items-center justify-between gap-2 mt-2">
						<p class="text-[11px] text-gb-text-muted">{tr('calc.korr_hint')}</p>
						<button type="button" onclick={() => updateState({ korrektur_pct: 0 })} class="text-xs text-gb-text-muted underline shrink-0">{tr('calc.korr_reset')}</button>
					</div>
				{:else}
					<p class="text-[11px] text-gb-text-dim mt-2">{tr('calc.korr_help')}</p>
				{/if}
			</div>
		{/if}

		<!-- EC-Verlauf über die Wochen — Überblick Aufbau → Peak → Flush, aktuelle Woche markiert -->
		{#if weekTrend.length >= 2}
			<div class="bg-gb-surface rounded-xl p-3 pt-2">
				<div class="flex items-center justify-between mb-1">
					<span class="text-xs font-semibold text-gb-text-muted uppercase tracking-wide">{curveMetric === 'factor' ? tr('calc.curve_title_factor') : tr('calc.curve_title')} · {calcState.phase}</span>
					<div class="flex items-center gap-1">
						<button onclick={() => curveMetric = 'ec'} class="text-[10px] px-2 py-0.5 rounded-full font-medium {curveMetric === 'ec' ? 'bg-gb-green/20 text-gb-green' : 'bg-gb-surface-2 text-gb-text-muted'}">EC</button>
						<button onclick={() => curveMetric = 'factor'} class="text-[10px] px-2 py-0.5 rounded-full font-medium {curveMetric === 'factor' ? 'bg-gb-green/20 text-gb-green' : 'bg-gb-surface-2 text-gb-text-muted'}">{tr('calc.factor_label')}</button>
					</div>
				</div>
				<FeedCurve
					points={weekTrend}
					currentWeek={calcState.woche}
					metric={curveMetric}
					unit={curveMetric === 'factor' ? '%' : calcState.ec_einheit}
					onSelect={(w) => { autoFillFromGrow = false; updateState({ woche: w }); }}
				/>
				<div class="flex items-center justify-center gap-3 mt-1 text-[10px] text-gb-text-muted">
					<span class="flex items-center gap-1"><span class="w-2 h-2 rounded-full" style="background:#3b82f6"></span>{tr('calc.curve_build')}</span>
					<span class="flex items-center gap-1"><span class="w-2 h-2 rounded-full" style="background:#22c55e"></span>Peak</span>
					<span class="flex items-center gap-1"><span class="w-2 h-2 rounded-full" style="background:#f59e0b"></span>Flush</span>
				</div>
				<p class="text-[10px] text-gb-text-dim text-center mt-0.5">{tr('calc.curve_hint')}</p>
			</div>
		{/if}

		<!-- EC-Richtwert bei organischen Lines -->
		{#if result.ec_ist_richtwert}
			<Banner tone="warn">
				⚠️ {tr('calc.ec_richtwert')}
			</Banner>
		{/if}

		<!-- Faktor Info -->
		<div class="bg-gb-surface rounded-xl p-3 flex justify-between items-center text-sm">
			<span class="text-gb-text-muted">{tr('calc.factor_label')}</span>
			<span class="flex items-center gap-2">
				<Chip tone={result.intensitaet_label === 'Flush' ? 'warn' : result.intensitaet_label === 'Peak' ? 'green' : 'info'}>{result.intensitaet_label}</Chip>
				<span class="font-semibold tabular-nums"><CountUp value={result.faktor_aktiv} />%</span>
			</span>
		</div>

		<!-- Wassermischung — RO/Leitung-Split sichtbar (nur wenn RO aktiv ist) -->
		{#if calcState.hat_ro}
			{@const roPct = Math.max(0, Math.min(100, Math.round(100 - result.hahn_pct)))}
			{@const tapPct = 100 - roPct}
			<div class="bg-gb-surface rounded-xl p-3 space-y-2">
				<div class="flex items-center justify-between">
					<span class="text-sm font-medium">💧 {tr('calc.water_mix_title')}</span>
					<span class="text-xs text-gb-text-muted">{calcState.reservoir} L {tr('calc.water_mix_tank')}</span>
				</div>
				<div class="flex h-3 rounded-full overflow-hidden bg-gb-bg">
					{#if roPct > 0}<div class="bar-grow" style="width:{roPct}%;background:#0ea5e9"></div>{/if}
					{#if tapPct > 0}<div class="bar-grow" style="width:{tapPct}%;background:#a3a3a3"></div>{/if}
				</div>
				<div class="flex items-center justify-between text-xs">
					<span class="flex items-center gap-1.5">
						<span class="w-2 h-2 rounded-full shrink-0" style="background:#0ea5e9"></span>
						<span class="font-semibold tabular-nums">{result.ro_L} L</span>
						<span class="text-gb-text-muted">{tr('calc.water_mix_ro')} · {roPct}%</span>
					</span>
					<span class="flex items-center gap-1.5">
						<span class="text-gb-text-muted">{tapPct}% · {tr('calc.water_mix_tap')}</span>
						<span class="font-semibold tabular-nums">{result.lw_L} L</span>
						<span class="w-2 h-2 rounded-full shrink-0" style="background:#a3a3a3"></span>
					</span>
				</div>
				{#if result.lw_L > 0 && result.lw_ec > 0}
					<p class="text-[11px] text-gb-text-dim">{tr('calc.water_mix_basis')}: {formatECValue(result.lw_ec, calcState.ec_einheit)} {calcState.ec_einheit} · {calcState.wasserprofil}</p>
				{/if}
			</div>
		{/if}

		<!-- EC Budget Warnung -->
		{#if result.ec_budget_warnung}
			<Banner tone="warn">
				{result.ec_budget_warnung}
			</Banner>
		{/if}

		<!-- CalMag-Zielwerte (mg/L) für den Mischvorgang -->
		{#if result.schema.ca_ziel !== undefined && result.schema.mg_ziel !== undefined}
			<div class="bg-gb-surface rounded-xl p-3 space-y-2">
				<div class="flex items-center justify-between">
					<h3 class="text-sm font-medium">CalMag-Zielwerte</h3>
					<Chip tone={result.calmag.ratio_ok ? 'green' : 'warn'}>
						Ca:Mg {result.calmag.camg_ratio} {result.calmag.ratio_ok ? '✓' : '⚠'}
					</Chip>
				</div>
				<div class="grid grid-cols-2 gap-2">
					<div class="bg-gb-bg rounded-lg p-2">
						<p class="text-[11px] text-gb-text-muted">Calcium (Ist / Ziel)</p>
						<p class="text-sm font-semibold text-gb-accent">{result.calmag.ca_ist} <span class="text-xs text-gb-text-muted font-normal">/ {Math.round(result.schema.ca_ziel)} mg/L</span></p>
					</div>
					<div class="bg-gb-bg rounded-lg p-2">
						<p class="text-[11px] text-gb-text-muted">Magnesium (Ist / Ziel)</p>
						<p class="text-sm font-semibold text-gb-accent">{result.calmag.mg_ist} <span class="text-xs text-gb-text-muted font-normal">/ {Math.round(result.schema.mg_ziel)} mg/L</span></p>
					</div>
				</div>
				{#if result.calmag.ca_basis > 0 || result.calmag.mg_basis > 0}
					<p class="text-[11px] text-gb-text-muted">aus Leitungswasser: Ca {result.calmag.ca_basis} · Mg {result.calmag.mg_basis} mg/L</p>
				{/if}
			</div>
		{/if}

		<!-- Anmischen — Dosierung + Reihenfolge zusammengelegt als grafische Step-Timeline.
		     Quelle: result.mix_steps (Wasser → MonoMg → CalMag → Cleanse → Pulver → pH → EC).
		     Produkt-Steps tragen die g/10L-Rate im Detail, rechts die Tankmenge. -->
		<div class="space-y-2">
			<h2 class="t-section">{tr('calc.mix_section')}</h2>
			<Card pad="md">
				{#each result.mix_steps as step, i}
					<div class="flex items-stretch gap-3">
						<!-- Nummern-Chip + Verbindungslinie (Timeline-Look) -->
						<div class="flex flex-col items-center shrink-0">
							<span class="bg-gb-green/20 text-gb-green text-xs font-bold rounded-full w-7 h-7 flex items-center justify-center tabular-nums">{step.nr}</span>
							{#if i < result.mix_steps.length - 1}
								<span class="w-px flex-1 bg-gb-border my-1"></span>
							{/if}
						</div>
						<div class="flex-1 min-w-0 flex items-start justify-between gap-3 {i < result.mix_steps.length - 1 ? 'pb-4' : ''}">
							<div class="min-w-0">
								<p class="font-medium text-sm">{step.label}</p>
								{#if step.detail}<p class="text-xs text-gb-text-muted mt-0.5">{step.detail}</p>{/if}
							</div>
							<p class="text-base font-bold text-gb-green shrink-0 tabular-nums">{step.menge}</p>
						</div>
					</div>
				{/each}
			</Card>
		</div>

		<!-- Apply als Check-in (v1.3.80: Hint VOR dem Button als Beschreibung statt awkward -mt-2 darunter) -->
		<div class="space-y-2 pt-1">
			<p class="text-xs text-gb-text-muted text-center px-2">
				Tippe um automatisch einen Check-in mit Wasser- &amp; Düngermengen für deinen aktiven Grow anzulegen.
			</p>
			<button
				onclick={openApply}
				class="w-full text-gb-bg font-semibold px-4 py-3.5 rounded-xl text-sm active:scale-[0.98] transition-transform"
				style="background:var(--grad-green);box-shadow:var(--glow-green)"
			>
				🧪 Nährlösung angemischt &amp; gegeben
			</button>
		</div>
	{/if}
</div>

<!-- Apply-Modal -->
{#if showApply}
	<div
		class="fixed inset-0 z-[60] bg-black/60 flex items-end sm:items-center justify-center px-4 pt-4 pb-24 sm:p-4"
		role="dialog"
		aria-modal="true"
		onclick={() => (showApply = false)}
		onkeydown={(e) => e.key === 'Escape' && (showApply = false)}
		tabindex="-1"
	>
		<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
		<!-- svelte-ignore a11y_click_events_have_key_events -->
		<div
			class="bg-gb-surface rounded-2xl p-5 w-full max-w-sm space-y-4 border border-gb-border max-h-[85vh] overflow-y-auto"
			onclick={(e) => e.stopPropagation()}
			role="document"
		>
			<div>
				<h3 class="font-bold text-lg">Als Check-in anlegen</h3>
				<p class="text-xs text-gb-text-muted mt-1">
					Ein Check-in wird für den gewählten Grow erstellt — mit Wassermenge, Düngermenge und Schema-Notiz.
				</p>
			</div>

			<div>
				<label for="calc-applygrow" class="block text-xs text-gb-text-muted mb-1">Grow auswählen</label>
				<select
					id="calc-applygrow"
					bind:value={applyGrowId}
					class="w-full bg-gb-bg border border-gb-border rounded-lg px-3 py-3 text-sm"
				>
					{#each activeGrows as g}
						<option value={g.id}>{g.name || g.strain}</option>
					{/each}
				</select>
			</div>

			<div class="bg-gb-bg rounded-lg p-3 text-xs space-y-1">
				<div class="flex justify-between"><span class="text-gb-text-muted">Wasser:</span><span class="font-medium">{calcState.reservoir} L</span></div>
				<div class="flex justify-between"><span class="text-gb-text-muted">EC-Soll:</span><span class="font-medium">{result ? formatECValue(result.ec_soll, calcState.ec_einheit) : ''} {calcState.ec_einheit}</span></div>
				<div class="flex justify-between"><span class="text-gb-text-muted">pH-Ziel:</span><span class="font-medium">{result?.ph_ziel}</span></div>
				<div class="flex justify-between"><span class="text-gb-text-muted">Phase/Woche/Tag:</span><span class="font-medium">{calcState.phase} W{calcState.woche}T{calcState.tag}</span></div>
			</div>

			<!-- v1.7.9: Messung nach dem Anmischen (optional) -->
			<div class="grid grid-cols-2 gap-2">
				<label class="block">
					<span class="block text-xs text-gb-text-muted mb-1">EC gemessen ({calcState.ec_einheit})</span>
					<input type="number" inputmode="decimal" step={ecStep(calcState.ec_einheit)} bind:value={applyEc}
						placeholder={result ? formatECValue(result.ec_soll, calcState.ec_einheit) : ''}
						class="w-full bg-gb-bg border border-gb-border rounded-lg px-3 py-3 text-sm" />
				</label>
				<label class="block">
					<span class="block text-xs text-gb-text-muted mb-1">pH gemessen</span>
					<input type="number" inputmode="decimal" step="0.1" min="3" max="9" bind:value={applyPh}
						placeholder={result ? String(result.ph_min) : ''}
						class="w-full bg-gb-bg border border-gb-border rounded-lg px-3 py-3 text-sm" />
				</label>
			</div>
			{#if applyEcDev !== null}
				<p class="text-xs {Math.abs(applyEcDev) <= 10 ? 'text-gb-green' : Math.abs(applyEcDev) <= 20 ? 'text-gb-warning' : 'text-gb-danger'}">
					{applyEcDev > 0 ? '+' : ''}{applyEcDev} % zum Soll{Math.abs(applyEcDev) <= 10 ? ' – passt' : applyEcDev > 0 ? ' – mit Wasser verdünnen oder Dosierung prüfen' : ' – Dosierung/Einwaage prüfen'}
				</p>
			{:else if applyPh !== null && result && (applyPh < result.ph_min || applyPh > result.ph_max)}
				<p class="text-xs text-gb-warning">pH außerhalb {result.ph_ziel} – nachregeln</p>
			{:else}
				<p class="text-[11px] text-gb-text-muted">Leer lassen, wenn nicht gemessen – dann zählt nur der Sollwert, nicht als Messung.</p>
			{/if}

			<!-- v1.3.80: Modal-Buttons auf 44px (Konsistenz zu CheckInForm v1.3.79) -->
			<div class="flex gap-2">
				<button
					onclick={() => (showApply = false)}
					class="flex-1 bg-gb-surface-2 text-gb-text px-4 rounded-lg text-sm font-medium"
					style="min-height:44px"
				>
					Abbrechen
				</button>
				<button
					onclick={applyAsCheckin}
					disabled={!applyGrowId}
					class="flex-1 bg-gb-green text-gb-bg px-4 rounded-lg text-sm font-semibold disabled:opacity-50"
					style="min-height:44px"
				>
					Anlegen
				</button>
			</div>
		</div>
	</div>
{/if}

<style>
	/* v1.3.80: Custom-Chevron für die Voll-Modus details/summary — rotiert bei [open] */
	.calc-advanced summary::-webkit-details-marker { display: none; }
	.calc-advanced summary { list-style: none; }
	.calc-chevron {
		display: inline-block;
		transition: transform 0.2s ease;
	}
	.calc-advanced[open] .calc-chevron {
		transform: rotate(90deg);
	}
</style>
