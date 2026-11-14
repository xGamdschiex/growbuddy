<script lang="ts">
	import { goto } from '$app/navigation';
	import { growStore, totalGrows, activeGrows } from '$lib/stores/grow';
	import { xpStore } from '$lib/stores/xp';
	import { proStore, isPro, limits } from '$lib/stores/pro';
	import { householdStore } from '$lib/stores/household';
	import { plantLimit } from '$lib/utils/compliance';
	import { t } from '$lib/i18n';
	import { onMount } from 'svelte';
	import { getAllFeedLines, getFeedLine } from '$lib/calc/feedlines/registry';
	import type { StrainType, GrowSystem, GrowStrainEntry } from '$lib/stores/grow';
	import type { Medium } from '$lib/data/science';
	import { hapticSuccess } from '$lib/utils/haptic';
	import { toastStore } from '$lib/stores/toast';
	import StrainList from '$lib/components/StrainList.svelte';
	import SpacePicker from '$lib/components/SpacePicker.svelte';
	import { joinedStrainName, totalPlantCount, validateStrains } from '$lib/utils/grow-strains';
	import { WASSER_PROFILE } from '$lib/calc/schema';
	import Banner from '$lib/components/ui/Banner.svelte';

	let tr = $state<(key: string, params?: Record<string, string | number>) => string>((k) => k);
	const feedlines = getAllFeedLines();
	let activeCount = $state(0);
	let activePlants = $state(0);
	let adults = $state(1);
	let lim = $state<any>({});
	let userIsPro = $state(true);
	let atLimit = $derived(activeCount >= (lim.max_active_grows ?? 1));

	onMount(() => {
		const subs = [
			t.subscribe(v => tr = v),
			activeGrows.subscribe(v => { activeCount = v.length; activePlants = v.reduce((s, g) => s + (g.plant_count || 0), 0); }),
			limits.subscribe(v => lim = v),
			isPro.subscribe(v => userIsPro = v),
			totalGrows.subscribe(v => growCount = v),
			householdStore.subscribe(v => adults = v.adults),
		];
		return () => subs.forEach(u => u());
	});

	let name = $state('');
	let strainEntries = $state<GrowStrainEntry[]>([{ strain: '', plant_count: 1 }]);
	let strainType = $state<StrainType>('auto');
	let medium = $state<Medium>('coco');
	let space = $state('60x60');
	let feedlineId = $state('athena-pro');
	let wasserProfil = $state('');
	let lightInfo = $state('');
	let notes = $state('');
	let startDate = $state(new Date().toISOString().slice(0, 10));
	let system = $state<GrowSystem>('topf');
	let cocoPerliteRatio = $state(70); // % Kokos (Rest Perlite)
	// v1.4.30: Vermehrung + geplante Veg-Zeit + AutoPot-Eintopfdatum
	let propagation = $state<'seedling' | 'steckling'>('seedling');
	let germinationDays = $state(5);
	let acclimationDays = $state(4);
	let vegWeeks = $state(4);
	let pottedDate = $state('');
	let vegMax = $derived(getFeedLine(feedlineId)?.phasen.find((p) => p.name === 'Veg')?.max_wochen ?? 8);

	let strainsValid = $derived(validateStrains(strainEntries));

	// Compliance: würde dieser Grow das Pflanzen-Limit (3 × Erwachsene, §9 KCanG) sprengen?
	let newPlants = $derived(strainEntries.reduce((s, e) => s + (e.plant_count > 0 ? e.plant_count : 0), 0));
	let plantLimitTotal = $derived(plantLimit(adults));
	let wouldExceedLimit = $derived(activePlants + newPlants > plantLimitTotal);

	let growCount = $state(0);

	// Pro-Gate für Hydro-Systeme (AutoPot/DWC/RDWC)
	function selectSystem(s: GrowSystem) {
		if (s !== 'topf' && !userIsPro) {
			toastStore.error('Hydro-Systeme sind Pro-Feature');
			return;
		}
		system = s;
	}

	function startGrow() {
		if (!strainsValid.ok) {
			toastStore.error(strainsValid.error ?? 'Strain-Liste ungültig');
			return;
		}
		const cleanedEntries = strainEntries.filter(e => e.strain && e.strain.trim() && e.plant_count > 0)
			.map(e => ({
				strain: e.strain.trim(),
				plant_count: e.plant_count,
				// flowering_weeks pro Strain mitspeichern (sonst geht die Blütezeit-Eingabe verloren)
				...(typeof e.flowering_weeks === 'number' && e.flowering_weeks > 0
					? { flowering_weeks: e.flowering_weeks }
					: {}),
			}));
		const joinedStrain = joinedStrainName(cleanedEntries);
		const totalPlants = totalPlantCount({ strain: joinedStrain, plant_count: 0, strains: cleanedEntries });
		const growName = name.trim() || `${cleanedEntries[0].strain} #1`;
		const isFirst = growCount === 0;
		const id = growStore.addGrow({
			name: growName,
			strain: joinedStrain,
			strain_type: strainType,
			medium,
			space,
			feedline_id: feedlineId,
			light_info: lightInfo.trim(),
			plant_count: totalPlants,
			strains: cleanedEntries,
			started_at: new Date(startDate).toISOString(),
			notes: notes.trim(),
			system,
			coco_perlite_ratio: medium === 'coco' ? cocoPerliteRatio : undefined,
			propagation,
			germination_days: propagation === 'seedling' ? germinationDays : undefined,
			acclimation_days: propagation === 'steckling' ? acclimationDays : undefined,
			veg_weeks: vegWeeks,
			potted_at: system !== 'topf' && pottedDate ? new Date(pottedDate).toISOString() : undefined,
			wasserprofil: wasserProfil || undefined,
		});
		xpStore.awardGrowStart(isFirst);
		hapticSuccess();
		goto(`/grow/${id}`);
	}
</script>

<div class="px-4 pt-6 max-w-lg mx-auto space-y-5">
	<div>
		<a href="/grow" class="text-gb-text-muted text-sm hover:text-gb-text">&larr; {tr('grow.back')}</a>
		<h1 class="text-xl font-bold mt-2">{tr('grow.new')}</h1>
	</div>

	<!-- Strains (Multi: pro Strain Name + Pflanzen-Anzahl) -->
	<div>
		<span class="block text-xs text-gb-text-muted mb-2">Strain(s) + Anzahl Pflanzen *</span>
		<StrainList bind:entries={strainEntries} placeholder={tr('grow.strain_placeholder')} {strainType} />
	</div>

	<!-- Name (optional) -->
	<div>
		<label for="grow-name" class="block text-xs text-gb-text-muted mb-1">{tr('grow.name')}</label>
		<input id="grow-name" type="text" bind:value={name} placeholder={tr('grow.name_placeholder')}
			class="w-full bg-gb-surface border border-gb-border rounded-lg px-3 py-2.5 text-sm placeholder:text-gb-border" />
	</div>

	<!-- Strain Type -->
	<div>
		<span class="block text-xs text-gb-text-muted mb-2">{tr('grow.type')}</span>
		<div class="grid grid-cols-2 gap-2">
			<button onclick={() => strainType = 'auto'}
				class="px-3 py-2.5 rounded-lg text-sm transition-colors
					{strainType === 'auto' ? 'grad-green-bg text-gb-bg font-semibold' : 'bg-gb-surface-2 text-gb-text-muted'}">
				{tr('general.auto')}
			</button>
			<button onclick={() => strainType = 'photo'}
				class="px-3 py-2.5 rounded-lg text-sm transition-colors
					{strainType === 'photo' ? 'grad-green-bg text-gb-bg font-semibold' : 'bg-gb-surface-2 text-gb-text-muted'}">
				{tr('general.photo')}
			</button>
		</div>
	</div>

	<!-- Vermehrung (v1.4.30): Seedling → Keimtage, Steckling → Klon-Eingewöhnung vor Veg -->
	<div>
		<span class="block text-xs text-gb-text-muted mb-2">Vermehrung</span>
		<div class="grid grid-cols-2 gap-2">
			<button onclick={() => propagation = 'seedling'}
				class="px-3 py-2.5 rounded-lg text-sm transition-colors
					{propagation === 'seedling' ? 'grad-green-bg text-gb-bg font-semibold' : 'bg-gb-surface-2 text-gb-text-muted'}">
				🌱 Seedling
			</button>
			<button onclick={() => propagation = 'steckling'}
				class="px-3 py-2.5 rounded-lg text-sm transition-colors
					{propagation === 'steckling' ? 'grad-green-bg text-gb-bg font-semibold' : 'bg-gb-surface-2 text-gb-text-muted'}">
				✂️ Steckling
			</button>
		</div>
		{#if propagation === 'seedling'}
			<div class="flex items-center gap-2 mt-2">
				<label for="grow-germ" class="text-xs text-gb-text-muted">Keimtage</label>
				<input id="grow-germ" type="number" bind:value={germinationDays} min="0" max="21" step="1"
					class="w-16 bg-gb-surface border border-gb-border rounded-lg px-2 py-2 text-sm text-center" />
				<span class="text-[11px] text-gb-text-muted">düngerfreie Keim-Vorphase vor Veg</span>
			</div>
		{:else}
			<div class="flex items-center gap-2 mt-2">
				<label for="grow-acc" class="text-xs text-gb-text-muted">Eingewöhnung</label>
				<input id="grow-acc" type="number" bind:value={acclimationDays} min="0" max="4" step="1"
					class="w-16 bg-gb-surface border border-gb-border rounded-lg px-2 py-2 text-sm text-center" />
				<span class="text-[11px] text-gb-text-muted">Tage Klon-Schema (bewurzelter Steckling), dann Veg</span>
			</div>
		{/if}
	</div>

	<!-- Geplante Veg-Zeit (grow-weit) -->
	<div>
		<label for="grow-vegweeks" class="block text-xs text-gb-text-muted mb-1">Geplante Veg-Zeit: <span class="text-gb-text font-medium">{vegWeeks} Wochen</span></label>
		<input id="grow-vegweeks" type="range" min="1" max={vegMax} step="1" bind:value={vegWeeks} class="w-full accent-gb-green" />
		<p class="text-[11px] text-gb-text-muted mt-1">Steuert Auto-Phase & Ernteprognose — danach beginnt Bloom automatisch (bis ein Check-in es überschreibt).</p>
	</div>

	<!-- Medium -->
	<div>
		<span class="block text-xs text-gb-text-muted mb-2">{tr('grow.medium')}</span>
		<div class="grid grid-cols-3 gap-2">
			{#each [['soil', tr('grow.medium_soil')], ['coco', tr('grow.medium_coco')], ['hydro', tr('grow.medium_hydro')]] as [val, label]}
				<button onclick={() => medium = val as Medium}
					class="px-3 py-2.5 rounded-lg text-sm transition-colors
						{medium === val ? 'grad-green-bg text-gb-bg font-semibold' : 'bg-gb-surface-2 text-gb-text-muted'}">
					{label}
				</button>
			{/each}
		</div>
	</div>

	<!-- Coco / Perlite Verhältnis (nur bei Coco) -->
	{#if medium === 'coco'}
		<div>
			<label for="grow-cocoperlite" class="block text-xs text-gb-text-muted mb-2">
				Kokos/Perlite-Mix: <span class="text-gb-text">{cocoPerliteRatio}% Kokos · {100 - cocoPerliteRatio}% Perlite</span>
			</label>
			<input id="grow-cocoperlite" type="range" min="50" max="100" step="5" bind:value={cocoPerliteRatio}
				class="w-full accent-gb-green" />
			<p class="text-xs text-gb-text-muted mt-1">
				Empfehlung: 70/30 für ausgeglichen, 60/40 bei viel Wasser, 80/20 bei trockener Umgebung. Relevant für Diagnose.
			</p>
		</div>
	{/if}

	<!-- Anbausystem -->
	<div>
		<span class="block text-xs text-gb-text-muted mb-2">Anbausystem</span>
		<div class="grid grid-cols-2 gap-2">
			{#each [
				{ val: 'topf', label: '🪴 Topf', desc: 'Klassisch' },
				{ val: 'autopot', label: '💧 AutoPot', desc: 'Pro', pro: true },
				{ val: 'dwc', label: '🫧 DWC', desc: 'Pro', pro: true },
				{ val: 'rdwc', label: '♻️ RDWC', desc: 'Pro', pro: true }
			] as opt}
				<button onclick={() => selectSystem(opt.val as GrowSystem)}
					disabled={opt.pro && !userIsPro}
					class="px-3 py-2.5 rounded-lg text-sm text-left transition-colors
						{system === opt.val ? 'grad-green-bg text-gb-bg font-semibold' : 'bg-gb-surface-2 text-gb-text-muted'}
						{opt.pro && !userIsPro ? 'opacity-50 cursor-not-allowed' : ''}">
					<div class="flex items-center justify-between">
						<span>{opt.label}</span>
						{#if opt.pro && !userIsPro}
							<span class="text-[10px] bg-gb-accent/20 text-gb-accent px-1.5 py-0.5 rounded">PRO</span>
						{/if}
					</div>
				</button>
			{/each}
		</div>
		<p class="text-xs text-gb-text-muted mt-2">
			{#if system === 'topf'}Topf: Standard-Dosierung (100%)
			{:else if system === 'autopot'}AutoPot: Reduzierte EC (85%) — konstante Wasserverfügbarkeit
			{:else if system === 'dwc'}DWC: Stark reduzierte EC (65%) — direkte Wurzelzone
			{:else if system === 'rdwc'}RDWC: Reduzierte EC (68%) — Rezirkulation
			{/if}
		</p>
	</div>

	<!-- Eintopf-Datum (nur Reservoir-Systeme) — AutoPot-Fahrplan -->
	{#if system !== 'topf'}
		<div>
			<label for="grow-potted" class="block text-xs text-gb-text-muted mb-1">Eintopf-Datum (AutoPot)</label>
			<input id="grow-potted" type="date" bind:value={pottedDate} max={new Date().toISOString().slice(0, 10)}
				class="w-full bg-gb-surface border border-gb-border rounded-lg px-3 py-2.5 text-sm" />
			<p class="text-[11px] text-gb-text-muted mt-1">Air Domes +5 Tage · Tankbetrieb +8 Tage. Leer = Startdatum.</p>
		</div>
	{/if}

	<!-- Space (Preset oder Custom Größe) -->
	<div>
		<span class="block text-xs text-gb-text-muted mb-1">{tr('grow.space')}</span>
		<SpacePicker bind:value={space} />
	</div>

	<!-- Feedline -->
	<div>
		<label for="grow-feedline" class="block text-xs text-gb-text-muted mb-1">{tr('grow.feedline')}</label>
		<select id="grow-feedline" bind:value={feedlineId} class="w-full bg-gb-surface border border-gb-border rounded-lg px-3 py-2.5 text-sm">
			{#each feedlines as fl}
				<option value={fl.id}>{fl.name}</option>
			{/each}
		</select>
	</div>

	<!-- Wasserprofil / Standort (pro Grow — z.B. Mainz vs. Freisen) -->
	<div>
		<label for="grow-waterprofile" class="block text-xs text-gb-text-muted mb-1">Wasserprofil / Standort</label>
		<select id="grow-waterprofile" bind:value={wasserProfil} class="w-full bg-gb-surface border border-gb-border rounded-lg px-3 py-2.5 text-sm">
			<option value="">— Rechner-Standard (global)</option>
			{#each WASSER_PROFILE as p}
				<option value={p.name}>{p.name}</option>
			{/each}
		</select>
		<p class="text-[11px] text-gb-text-muted mt-1">Wird im Rechner automatisch übernommen, wenn dieser Grow aktiv ist.</p>
	</div>

	<!-- Licht -->
	<div>
		<label for="grow-light" class="block text-xs text-gb-text-muted mb-1">{tr('grow.light')}</label>
		<input id="grow-light" type="text" bind:value={lightInfo} placeholder={tr('grow.light_placeholder')}
			class="w-full bg-gb-surface border border-gb-border rounded-lg px-3 py-2.5 text-sm placeholder:text-gb-border" />
	</div>

	<!-- Notizen -->
	<div>
		<label for="grow-notes" class="block text-xs text-gb-text-muted mb-1">{tr('grow.notes')}</label>
		<textarea id="grow-notes" bind:value={notes} rows="2" placeholder={tr('grow.notes_placeholder')}
			class="w-full bg-gb-surface border border-gb-border rounded-lg px-3 py-2.5 text-sm placeholder:text-gb-border resize-none"></textarea>
	</div>

	<!-- Startdatum -->
	<div>
		<label for="grow-startdate" class="block text-xs text-gb-text-muted mb-1">Startdatum (retroaktiv möglich)</label>
		<input id="grow-startdate" type="date" bind:value={startDate} max={new Date().toISOString().slice(0, 10)}
			class="w-full bg-gb-surface border border-gb-border rounded-lg px-3 py-2.5 text-sm" />
	</div>

	<!-- Pro Limit Warning -->
	{#if atLimit}
		<Banner tone="purple">
			<div class="text-center">
				<p class="font-semibold text-sm text-gb-text">{tr('grow.limit_reached')}</p>
				<p class="text-xs text-gb-text-muted mt-1">{tr('grow.limit_desc', { max: lim.max_active_grows })}</p>
				<a href="/pro" class="inline-block mt-3 bg-gb-accent text-white font-semibold text-sm px-5 py-2.5 rounded-lg hover:bg-gb-accent/80 transition-colors">
					{tr('grow.unlock_pro')}
				</a>
			</div>
		</Banner>
	{/if}

	<!-- Compliance-Warnung: Pflanzen-Limit (Soft, blockiert nicht) -->
	{#if wouldExceedLimit}
		<Banner tone="warn">
			<p class="text-sm font-medium text-gb-warning">⚠️ Über dem Pflanzen-Limit</p>
			<p class="text-xs text-gb-text-muted mt-1 leading-relaxed">
				Mit diesem Grow hättest du <strong>{activePlants + newPlants}</strong> lebende Pflanzen.
				In Deutschland sind max. <strong>{plantLimitTotal}</strong> erlaubt ({adults} × 3, §9 KCanG).
				Reduziere die Anzahl oder passe die Personen im Haushalt in den
				<a href="/settings" class="text-gb-green underline">Einstellungen</a> an.
			</p>
		</Banner>
	{/if}

	<!-- Start Button -->
	<button
		onclick={startGrow}
		disabled={!strainsValid.ok || atLimit}
		class="w-full grad-green-bg glow-green-sh text-gb-bg font-semibold py-3 rounded-xl text-sm
			transition-transform active:scale-[0.98]
			disabled:opacity-30 disabled:cursor-not-allowed disabled:shadow-none"
	>
		{tr('grow.start')}
	</button>
</div>
