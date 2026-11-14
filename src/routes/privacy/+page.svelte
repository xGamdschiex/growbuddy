<script lang="ts">
	/**
	 * Datenschutzerklärung — DSGVO-orientiert.
	 * Erreichbar via /privacy (App + Web).
	 *
	 * Private App für einen begrenzten Nutzerkreis (kein öffentlicher Store-Release).
	 * Keine Rechtsberatung — vor Verlass im Zweifel anwaltlich prüfen lassen.
	 */
	const STAND = '7. November 2026';
	const VERSION = '3.0';
	const CONTACT = 'lauritz.wirtz@gmail.com';
</script>

<svelte:head>
	<title>Datenschutz — GrowBuddy</title>
	<meta name="description" content="Datenschutzerklärung von GrowBuddy — vollständig lokal, keine Datenübertragung, kein Account, Fotos verlassen das Gerät nie." />
</svelte:head>

<div class="px-4 pt-6 max-w-2xl mx-auto pb-24 space-y-6">
	<div>
		<a href="/about" class="text-gb-text-muted text-sm hover:text-gb-text">&larr; Über</a>
		<h1 class="text-2xl font-bold mt-1">🔒 Datenschutzerklärung</h1>
		<p class="text-xs text-gb-text-muted mt-1">Stand: {STAND} · Version {VERSION}</p>
	</div>

	<section class="space-y-2">
		<h2 class="text-lg font-bold">1. Verantwortlicher</h2>
		<p class="text-sm leading-relaxed text-gb-text-muted">
			Lauritz Wirtz · 55116 Mainz · Deutschland<br />
			E-Mail: <a href="mailto:{CONTACT}" class="text-gb-info hover:underline">{CONTACT}</a>
		</p>
	</section>

	<section class="space-y-2">
		<h2 class="text-lg font-bold">2. Überblick</h2>
		<p class="text-sm leading-relaxed">
			GrowBuddy ist eine <strong>vollständig lokale</strong> App. Alle Daten werden
			<strong>ausschließlich auf deinem Gerät</strong> gespeichert und verarbeitet.
			Es gibt <strong>keinen Account, keine Cloud und keine Datenübertragung</strong> —
			<strong>nichts verlässt dein Gerät</strong>. Die App funktioniert vollständig offline.
			Einzige, freiwillige Ausnahme: die Geräte-Funktion (siehe 3.2).
		</p>
	</section>

	<section class="space-y-2">
		<h2 class="text-lg font-bold">3. Welche Daten werden verarbeitet?</h2>
		<p class="text-sm leading-relaxed">
			Sämtliche Daten liegen nur lokal auf deinem Gerät. Wir (der Verantwortliche) haben
			<strong>keinen Zugriff</strong> darauf.
		</p>
		<ul class="text-sm space-y-1 list-disc list-inside text-gb-text-muted leading-relaxed">
			<li>Grows (Name, Strain, Substrat, Phase, Notizen)</li>
			<li>Check-ins (Datum, Temperatur, EC, pH, VPD, Bewässerung, Notizen)</li>
			<li><strong>Fotos</strong> (Thumbnail + Original) — in der IndexedDB deines Geräts</li>
			<li>Einstellungen (Sprache, Reminder-Zeit, EC-Einheit, Haushalts-Größe)</li>
			<li>App-State (Onboarding-Status, XP, Streak)</li>
		</ul>
		<p class="text-xs text-gb-text-muted">
			<strong>Speicherort:</strong> localStorage (Textdaten) + IndexedDB (Fotos) auf deinem Gerät.
			<strong>Zugriff:</strong> Nur du. Grows, Check-ins und Fotos werden an keinen Server übertragen.
		</p>

		<h3 class="text-sm font-semibold mt-3">3.2 Ausnahme: Geräte-Relay (optional, nur mit gekoppelter Bridge)</h3>
		<p class="text-sm leading-relaxed">
			Nur wenn du unter Tools → Geräte eine eigene Bridge (z. B. Raspberry Pi am Zelt) koppelst,
			laufen folgende Daten über unser Backend (Supabase, EU-Server), damit du Lampe und Abluft
			auch von unterwegs sehen und steuern kannst:
		</p>
		<ul class="text-sm space-y-1 list-disc list-inside text-gb-text-muted leading-relaxed">
			<li>Klima-Messwerte (Temperatur, Luftfeuchte), Status von Lampe/Abluft, Schaltbefehle</li>
			<li>Ein zufälliges Geräte-Token (nur als Hash gespeichert) — <strong>kein Konto, keine E-Mail</strong></li>
		</ul>
		<p class="text-xs text-gb-text-muted">
			<strong>Grows, Check-ins und Fotos bleiben immer lokal.</strong><br />
			<strong>Rechtsgrundlage:</strong> Art. 6 Abs. 1 lit. b DSGVO (Bereitstellung der Geräte-Funktion).<br />
			<strong>Speicherort:</strong> Supabase EU (Frankfurt am Main, Deutschland).<br />
			<strong>Speicherdauer:</strong> Messwerte max. 400 Tage; alles wird gelöscht, sobald das letzte Gerät entkoppelt ist.
		</p>
	</section>

	<section class="space-y-2">
		<h2 class="text-lg font-bold">4. Was wir NICHT tun</h2>
		<ul class="text-sm space-y-1 leading-relaxed">
			<li>❌ Keine Übertragung von Grows, Check-ins oder Fotos — sie verlassen nie das Gerät</li>
			<li>❌ Kein Account, kein Login, keine Cloud-Synchronisation</li>
			<li>❌ Kein Foto-Upload, keine KI-/Server-Analyse deiner Fotos</li>
			<li>❌ Keine Werbung, kein Tracking</li>
			<li>❌ Keine Analyse-Tools (Google Analytics, Firebase Analytics, etc.)</li>
			<li>❌ Keine Cookies, keine Session-Tokens</li>
			<li>❌ Kein Verkauf an Dritte, keine automatischen Crash-Reports</li>
			<li>❌ Kein Standort, keine Kontakte, keine Telefon-IDs</li>
			<li>❌ Kein öffentliches Profil, kein Community-Feed</li>
		</ul>
	</section>

	<section class="space-y-2">
		<h2 class="text-lg font-bold">5. Drittanbieter</h2>
		<p class="text-sm leading-relaxed">
			Die App selbst bindet <strong>keine Drittanbieter-Dienste</strong> ein und sendet keine Daten
			an Dritte. Es werden keine externen Schriftarten, Analyse- oder KI-Dienste geladen.
		</p>
		<h3 class="text-sm font-semibold mt-3">5.1 Web-Version (Hosting)</h3>
		<p class="text-xs text-gb-text-muted leading-relaxed">
			Falls du die Web-Version im Browser aufrufst, werden die statischen App-Dateien von einem
			Hosting-Anbieter (Vercel) ausgeliefert. Dabei fallen beim Anbieter technisch bedingt
			Standard-Server-Logs an (z.B. IP-Adresse des Abrufs). Es werden <strong>keine</strong> deiner
			Grow-Daten oder Fotos übertragen — diese bleiben im Browser-Speicher deines Geräts. Die
			als Android-App installierte Version lädt gar nichts nach.
			<a href="https://vercel.com/legal/privacy-policy" target="_blank" rel="noopener" class="text-gb-info hover:underline">vercel.com/legal/privacy-policy</a>
		</p>
	</section>

	<section class="space-y-2">
		<h2 class="text-lg font-bold">6. Deine Rechte (DSGVO)</h2>
		<p class="text-sm leading-relaxed">
			Da keine Daten an uns übertragen werden, können wir auch keine über dich speichern.
			Die volle Kontrolle liegt bei dir — direkt in der App:
		</p>
		<ul class="text-sm space-y-1 list-disc list-inside text-gb-text-muted leading-relaxed">
			<li><strong>Auskunft/Einsicht:</strong> Alle Daten sind in der App einsehbar</li>
			<li><strong>Berichtigung:</strong> Einträge jederzeit bearbeiten</li>
			<li><strong>Löschung:</strong> Einstellungen → Danger Zone → Alles löschen</li>
			<li><strong>Datenübertragbarkeit:</strong> JSON-Export<br />
				<span class="text-xs">→ In-App: Einstellungen → Daten → Export</span>
			</li>
		</ul>
		<p class="text-xs text-gb-text-muted">
			Fragen an <a href="mailto:{CONTACT}" class="text-gb-info hover:underline">{CONTACT}</a>
		</p>
	</section>

	<section class="space-y-2">
		<h2 class="text-lg font-bold">7. Fotos &amp; Kamera</h2>
		<p class="text-sm leading-relaxed">
			Die Kamera-/Medien-Berechtigung wird <strong>nur lokal</strong> für Check-in-Fotos benötigt.
			Fotos werden als kleines Anzeige-Bild <strong>und im Original</strong> ausschließlich in der
			IndexedDB deines Geräts gespeichert. <strong>Sie werden niemals hochgeladen, an Dritte
			gesendet oder geteilt</strong> und verlassen dein Gerät nicht.
		</p>
	</section>

	<section class="space-y-2">
		<h2 class="text-lg font-bold">8. Push-Benachrichtigungen</h2>
		<p class="text-sm leading-relaxed">
			Lokale Benachrichtigungen für tägliche Check-in-Erinnerungen werden <strong>nur lokal
			auf deinem Gerät</strong> geplant (Capacitor LocalNotifications). Es werden keine
			Server-Push-Nachrichten versendet.
		</p>
	</section>

	<section class="space-y-2">
		<h2 class="text-lg font-bold">9. Kinder &amp; Jugendschutz</h2>
		<p class="text-sm leading-relaxed">
			GrowBuddy ist ausschließlich für volljährige Personen (18+) bestimmt.
		</p>
	</section>

	<section class="space-y-2">
		<h2 class="text-lg font-bold">10. Änderungen</h2>
		<p class="text-sm leading-relaxed">
			Diese Datenschutzerklärung kann angepasst werden. Die jeweils aktuelle Version
			ist immer in der App (Einstellungen → Rechtliches → Datenschutz) einsehbar.
		</p>
	</section>

	<section class="space-y-2">
		<h2 class="text-lg font-bold">11. Beschwerderecht</h2>
		<p class="text-sm leading-relaxed">
			Du hast das Recht, dich bei einer Datenschutz-Aufsichtsbehörde zu beschweren:
		</p>
		<p class="text-xs text-gb-text-muted leading-relaxed">
			Landesbeauftragter für den Datenschutz Rheinland-Pfalz<br />
			Hintere Bleiche 34, 55116 Mainz<br />
			<a href="https://www.datenschutz.rlp.de" target="_blank" rel="noopener" class="text-gb-info hover:underline">datenschutz.rlp.de</a>
		</p>
	</section>

	<section class="space-y-2">
		<h2 class="text-lg font-bold">12. Kontakt</h2>
		<p class="text-sm leading-relaxed">
			Datenschutz-Anfragen + allgemeine Fragen:<br />
			<a href="mailto:{CONTACT}" class="text-gb-info hover:underline">{CONTACT}</a>
		</p>
	</section>

	<hr class="border-gb-border" />

	<p class="text-[11px] text-gb-text-muted text-center pt-2">
		GrowBuddy · Made with 🌱 in Mainz · {new Date().getFullYear()}
	</p>
</div>
