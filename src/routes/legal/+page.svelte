<script lang="ts">
	import { t } from '$lib/i18n';
	import { onMount } from 'svelte';
	let tr = $state<any>((k: string) => k);
	let tab = $state<'impressum' | 'datenschutz' | 'cannabis'>('impressum');

	onMount(() => {
		const unsub = t.subscribe(v => tr = v);
		// Tab per URL vorwählbar (z.B. /legal?tab=cannabis aus den Einstellungen)
		const urlTab = new URLSearchParams(window.location.search).get('tab');
		if (urlTab === 'cannabis' || urlTab === 'datenschutz') tab = urlTab;
		return unsub;
	});
</script>

<div class="px-4 pt-6 max-w-lg mx-auto space-y-6 pb-24">
	<div>
		<a href="/profile" class="text-gb-text-muted text-sm hover:text-gb-text">&larr; {tr('general.back')}</a>
		<h1 class="text-xl font-bold mt-2">{tr('legal.title')}</h1>
	</div>

	<!-- Tabs -->
	<div class="bg-gb-surface rounded-2xl p-1 flex gap-1">
		<button onclick={() => tab = 'impressum'}
			class="flex-1 py-2.5 rounded-lg text-xs font-medium transition-colors
				{tab === 'impressum' ? 'grad-green-bg text-gb-bg' : 'text-gb-text-muted'}">
			{tr('legal.impressum')}
		</button>
		<button onclick={() => tab = 'datenschutz'}
			class="flex-1 py-2.5 rounded-lg text-xs font-medium transition-colors
				{tab === 'datenschutz' ? 'grad-green-bg text-gb-bg' : 'text-gb-text-muted'}">
			{tr('legal.privacy')}
		</button>
		<button onclick={() => tab = 'cannabis'}
			class="flex-1 py-2.5 rounded-lg text-xs font-medium transition-colors
				{tab === 'cannabis' ? 'grad-green-bg text-gb-bg' : 'text-gb-text-muted'}">
			{tr('legal.cannabis')}
		</button>
	</div>

	{#if tab === 'impressum'}
		<div class="bg-gb-surface rounded-2xl p-5 space-y-4 text-sm leading-relaxed">
			<h2 class="font-bold text-lg">Impressum</h2>

			<div>
				<p class="font-semibold">Angaben gemäß § 5 TMG</p>
				<p class="text-gb-text-muted mt-1">
					GrowBuddy<br>
					Lauritz Wirtz<br>
					[Adresse auf Anfrage]<br>
					Deutschland
				</p>
			</div>

			<div>
				<p class="font-semibold">Kontakt</p>
				<p class="text-gb-text-muted mt-1">
					E-Mail: kontakt@growbuddy.app
				</p>
			</div>

			<div>
				<p class="font-semibold">Verantwortlich für den Inhalt nach § 55 Abs. 2 RStV</p>
				<p class="text-gb-text-muted mt-1">Lauritz Wirtz</p>
			</div>

			<div>
				<p class="font-semibold">Haftungsausschluss</p>
				<p class="text-gb-text-muted mt-1">
					Die Inhalte dieser App wurden mit größter Sorgfalt erstellt. Für die Richtigkeit,
					Vollständigkeit und Aktualität der Inhalte übernehmen wir keine Gewähr.
					Die berechneten Nährstoffmengen und Messwerte dienen als Richtwerte und ersetzen
					nicht die eigene Kontrolle mit kalibrierten Messgeräten.
				</p>
			</div>

			<div>
				<p class="font-semibold">Hinweis</p>
				<p class="text-gb-text-muted mt-1">
					GrowBuddy ist ein Werkzeug für legalen Pflanzenanbau. Der Nutzer ist selbst
					verantwortlich für die Einhaltung geltender Gesetze in seinem Land/Bundesland.
				</p>
			</div>
		</div>
	{:else if tab === 'datenschutz'}
		<div class="bg-gb-surface rounded-2xl p-5 space-y-4 text-sm leading-relaxed">
			<h2 class="font-bold text-lg">Datenschutzerklärung</h2>

			<div>
				<p class="font-semibold">1. Datenspeicherung</p>
				<p class="text-gb-text-muted mt-1">
					GrowBuddy speichert alle Daten <strong>ausschließlich lokal</strong> auf deinem Gerät
					(localStorage + IndexedDB). Es werden <strong>keine Daten an Server übertragen</strong> —
					die App läuft vollständig lokal, ohne Account und ohne Cloud.
				</p>
			</div>

			<div>
				<p class="font-semibold">2. Welche Daten werden gespeichert?</p>
				<p class="text-gb-text-muted mt-1">
					• Grow-Daten: Strain, Messwerte, Fotos (komprimiert, lokal)<br>
					• Check-in-Daten: Temperatur, Luftfeuchte, VPD, EC, pH<br>
					• Einstellungen: Sprache, Erinnerungszeiten, Tier-Status<br>
					• XP/Level: Spielfortschritt und Achievements
				</p>
			</div>

			<div>
				<p class="font-semibold">3. Fotos</p>
				<p class="text-gb-text-muted mt-1">
					Fotos werden als kleines Anzeige-Bild und im Original lokal in der IndexedDB
					deines Geräts gespeichert. <strong>Sie verlassen das Gerät nie</strong> —
					kein Upload, keine Weitergabe an Dritte.
				</p>
			</div>

			<div>
				<p class="font-semibold">4. Push-Benachrichtigungen</p>
				<p class="text-gb-text-muted mt-1">
					Optional kannst du tägliche Check-in-Reminder aktivieren. Die Zeitplanung
					erfolgt lokal auf deinem Gerät (Service Worker / Capacitor Local Notifications).
					Es werden keine Daten an Server gesendet.
				</p>
			</div>

			<div>
				<p class="font-semibold">5. Analytics &amp; Tracking</p>
				<p class="text-gb-text-muted mt-1">
					Wir verwenden keine Tracking-Tools, Cookies oder Analytics-Dienste.
					Es werden keine Nutzungsdaten an Dritte weitergegeben.
				</p>
			</div>

			<div>
				<p class="font-semibold">6. Deine Rechte (DSGVO)</p>
				<p class="text-gb-text-muted mt-1">
					Da keine Daten an uns übertragen werden, speichern wir nichts über dich.
					Du hast volle Kontrolle direkt in der App: Einsicht, Bearbeitung, Export
					(Einstellungen → Daten → Export) und vollständige Löschung
					(Einstellungen → Danger Zone → Alles löschen).
				</p>
			</div>

			<div>
				<p class="font-semibold">7. Kontakt</p>
				<p class="text-gb-text-muted mt-1">
					Bei Fragen zum Datenschutz: kontakt@growbuddy.app
				</p>
			</div>

			<p class="text-xs text-gb-text-muted">Stand: November 2026</p>
		</div>
	{:else}
		<!-- Cannabis-Recht (DE KCanG) — vereinfachte Zusammenfassung, keine Rechtsberatung -->
		<div class="bg-gb-surface rounded-2xl p-5 space-y-4 text-sm leading-relaxed">
			<h2 class="font-bold text-lg">Cannabis-Recht (Deutschland)</h2>
			<p class="text-gb-text-muted">
				Seit dem 1. April 2024 (Konsumcannabisgesetz, KCanG) ist der private Eigenanbau
				für Volljährige unter Auflagen erlaubt. Die wichtigsten Grenzen im Überblick:
			</p>

			<div>
				<p class="font-semibold">🌿 Pflanzen</p>
				<p class="text-gb-text-muted mt-1">
					Max. <strong>3 lebende Pflanzen gleichzeitig pro volljähriger Person</strong> im Haushalt.
					Leben mehrere Erwachsene zusammen, steigt das Limit entsprechend (2 → 6, 3 → 9 …).
					Die Personenzahl stellst du in den <a href="/settings" class="text-gb-green">Einstellungen</a> ein.
				</p>
			</div>

			<div>
				<p class="font-semibold">⚖️ Besitz</p>
				<p class="text-gb-text-muted mt-1">
					Zuhause bis zu <strong>50 g</strong> getrocknetes Cannabis, unterwegs bis zu <strong>25 g</strong>.
				</p>
			</div>

			<div>
				<p class="font-semibold">🔞 Alter</p>
				<p class="text-gb-text-muted mt-1">Nur für Volljährige (18+).</p>
			</div>

			<div>
				<p class="font-semibold">🔒 Lagerung &amp; Jugendschutz</p>
				<p class="text-gb-text-muted mt-1">
					Pflanzen und Ernte müssen vor dem Zugriff von Kindern und Jugendlichen geschützt
					(z. B. abschließbar) und nicht öffentlich einsehbar aufbewahrt werden.
				</p>
			</div>

			<div>
				<p class="font-semibold">🚫 Konsum-Verbotszonen</p>
				<p class="text-gb-text-muted mt-1">
					Kein Konsum innerhalb von 100 m um Schulen, Spielplätze, Kinder- und Jugendeinrichtungen
					sowie Sportstätten. In Fußgängerzonen erst ab 20 Uhr.
				</p>
			</div>

			<div>
				<p class="font-semibold">🤝 Keine Weitergabe</p>
				<p class="text-gb-text-muted mt-1">
					Anbau ausschließlich für den Eigenbedarf. Die Abgabe, der Verkauf oder das Verschenken
					an andere ist verboten.
				</p>
			</div>

			<div class="bg-gb-warning/10 border border-gb-warning/30 rounded-lg p-3">
				<p class="text-xs text-gb-text-muted leading-relaxed">
					<strong class="text-gb-warning">Keine Rechtsberatung.</strong>
					Vereinfachte Zusammenfassung (Stand 2024/25). Maßgeblich ist allein das KCanG;
					Bundesländer können Details abweichend regeln. Im Zweifel rechtlich prüfen lassen.
				</p>
			</div>
		</div>
	{/if}
</div>
