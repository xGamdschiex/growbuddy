# GrowBuddy — Projektregeln

## Verhaltensregeln

- Mach was gefragt wird, nicht mehr
- NIE Dateien erstellen die nicht nötig sind
- IMMER bestehende Dateien editieren statt neue zu erstellen
- NIE Doku/README erstellen ohne Aufforderung
- IMMER Datei lesen vor dem Editieren
- NIE Secrets/Credentials committen
- Sprache: Deutsch, kurz und knapp
- Autonom arbeiten, keine Rückfragen — nach bestem Wissen vorgehen

## App Tech-Stack

- SvelteKit 2 + Svelte 5 (Runes: `$state`, `$derived`, `$effect`)
- Tailwind CSS 4 mit `@theme` Design-Tokens (gb-green, gb-surface, gb-bg etc.)
- TypeScript, adapter-static, Auslieferung nur als Android-APK (Vercel/Web-Version abgeschaltet 2026-11-14)
- Lokal-only: Grows, Check-ins, Fotos nur auf dem Gerät (localStorage + IndexedDB), kein Login/Konto
- Einzige Ausnahme Supabase: Geräte-Relay (Pi-Bridge ↔ App) per Geräte-Token, RPCs `client_*`/`bridge_*` in `supabase-schema.sql` (SQL spielt der Nutzer im SQL Editor ein)
- Pi-Bridge in `bridge/` (Python: bridge.py, marshydro.py, display.py, test_bridge.py) – steuert Mars-Hydro-Lampe/-Lüfter per BLE
- Capacitor Android-App `app.growbuddy.de.next` („GrowBuddy Next“)
- Kein Gemini, kein Stripe mehr (`stores/pro.ts` ist Altlast: `isPro` immer true)

## Store-Pattern (Svelte 5 Runes)

**REAKTIV** (UI updated bei Store-Änderung):
```typescript
import { onMount } from 'svelte';
let tr = $state<(k: string) => string>((k) => k);
onMount(() => t.subscribe(x => tr = x));

let userIsPro = $state(false);
onMount(() => isPro.subscribe(v => userIsPro = v));
```

**ANTIPATTERN — verursacht Reactivity-Bug** (Subscriber sofort unsubscribed, reagiert NIE auf Updates):
```typescript
// ❌ NICHT mehr nutzen — gefixt in v1.3.24/v1.3.27 in 22+ Files
let tr = $derived.by(() => { let v: any = (k: string) => k; t.subscribe(x => v = x)(); return v; });
```

**One-Shot-Read in Funktions-Body** (z.B. async Handler) ist OK:
```typescript
async function save() {
  let snap; growStore.subscribe(s => snap = s)();
  // snap ist ein Snapshot, keine Reactivity nötig
}
```

## Wissenschaftliche Korrektheit

- KEIN Neem-Öl empfehlen (Azadirachtin-Rückstände bei Consumables)
- IPM: Nur Nützlinge, Bt, Spinosad, Kaliseife (nur Veg), Beauveria bassiana
- VPD/DLI/pH/EC: Immer phasen- und medium-spezifisch
- Trocknung: 18-21°C, 55-62% RH, 10-14 Tage
- Training: Autos NUR LST — kein Topping bei Autos empfehlen
- Im Zweifelsfall: lieber keine Empfehlung als eine falsche

## Build & Test

```bash
cd "C:/Users/lauri/OneDrive/Desktop/growbuddy" && npm run build
cd "C:/Users/lauri/OneDrive/Desktop/growbuddy" && npm run dev
```

- IMMER nach Änderungen Build prüfen
- Bei UI-Änderungen: Preview MCP nutzen (preview_start → preview_screenshot)
- Preview Port: 5174 (launch.json config "growbuddy" im Claude-sheet Projekt)

## Deploy

Nur Android-APK (`app.growbuddy.de.next`): Vite-Build → `npx cap sync android` → `gradlew assembleRelease` (Keystore-Flags wie `scripts/release.sh`) → `adb install -r`. Kein Web-Deploy mehr (Vercel gelöscht).

## Parallelisierung

- Alle unabhängigen Operationen parallel in EINER Message
- Alle File-Reads/Writes/Edits gebündelt

## Codebase-Map

### Stores (`src/lib/stores/`)
| File | Export | Zweck |
|------|--------|-------|
| `grow.ts` | `growStore`, `activeGrows`, `harvestedGrows` | Grows + Check-ins (localStorage) |
| `devices.ts` | `devicesStore`, `linkedGrowId`, `liveClimate` | Pi-Bridge: Status, Befehle, Verlauf, Kopplung (Geräte-Token) |
| `pro.ts` | `isPro` (immer true) | Altlast, nur noch Imports |
| `xp.ts` | `xpStore`, `currentLevel`, `xpProgress` | XP, Level, Achievements |
| `toast.ts` | `toastStore` | UI-Notifications |
| `onboarding.ts` | `onboardingStore` | Onboarding-Flow State |
| `reminders.ts` | `reminderStore` | Check-in Erinnerungen |

### Calc-Engine (`src/lib/calc/`)
| File | Zweck |
|------|-------|
| `nutrients.ts` | Haupt-Berechnung: EC, pH, Dosierungen, Mix-Steps |
| `factor.ts` | Auto-Faktor Interpolation (fmin→fmax) |
| `calmag.ts` | CalMag Ca-First-Logik |
| `feedlines/` | Athena Pro, BioBizz, GH Feeding (×3), Atami B'Cuzz |

### Routen
| Route | Zweck |
|-------|-------|
| `/` | Dashboard (Zelt live + Klima-Graph, Active Grows) |
| `/tools/devices` | Geräte: Lampe/Abluft, Grenzen, VPD-Steuerung, Zeitschaltung, Sonnenauf/-untergang, Kopplung |
| `/grow` | Grow-Liste + `/grow/new` + `/grow/[id]` |
| `/calc` | Düngerrechner (Pro-Gate: max 2 Feedlines free) |
| `/tools` | Tool-Übersicht |
| `/tools/vpd` | VPD-Rechner |
| `/tools/dli` | DLI-Rechner |
| `/tools/dry` | Trocknungs-Timer |
| `/guide/ipm` | IPM Guide (8 Schädlinge, kein Neem) |
| `/guide/training` | Training Guide (7 Techniken) |
| `/pro` | „Alles freigeschaltet“ (Altlast) |
| `/profile` | XP, Achievements, Backup |
| `/onboarding` | 4 Slides + Experience + Goal |
| `/legal` | Impressum + Datenschutz |

### i18n (`src/lib/i18n/`)
- `de.ts` + `en.ts`: ~270 Keys, `tr()` Funktion via `$derived`
- Locale in localStorage (`growbuddy_locale`)
