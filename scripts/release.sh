#!/usr/bin/env bash
# release.sh — One-Shot Release-Pipeline für GrowBuddy
# Usage: bash scripts/release.sh 1.3.60 "Commit message subject"
# Macht: clean Vite-Build → cap:sync → Gradle assembleRelease → ADB install/push → git commit/tag/push
#
# Token-Spar-Idee: statt 6+ Bash-Calls pro Release nur 1 Call.

set -e

VERSION="${1:?Usage: bash scripts/release.sh <version> <commit-subject>}"
SUBJECT="${2:?Usage: bash scripts/release.sh <version> <commit-subject>}"

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
ADB="${LOCALAPPDATA:-$HOME/AppData/Local}/Android/Sdk/platform-tools/adb.exe"
DEVICE="192.168.2.62:5555"
APK="$PROJECT_DIR/android/app/build/outputs/apk/release/app-release.apk"
KEYSTORE="$PROJECT_DIR/keystore/growbuddy-release.jks"
# Passwort nie im Repo: aus GROWBUDDY_KEYSTORE_PASSWORD oder keystore/keystore.properties (lokal, gitignored)
KS_PASS="${GROWBUDDY_KEYSTORE_PASSWORD:-$(sed -n 's/^storePassword=//p' "$PROJECT_DIR/keystore/keystore.properties" 2>/dev/null)}"
[ -n "$KS_PASS" ] || { echo "Keystore-Passwort fehlt (keystore/keystore.properties oder GROWBUDDY_KEYSTORE_PASSWORD)"; exit 1; }

cd "$PROJECT_DIR"

# 1. Version-Bump (package.json + build.gradle)
# POSIX sed statt grep -P — sonst bricht's auf Windows Git Bash: "grep: -P supports only unibyte and UTF-8 locales"
echo "→ Version-Bump auf $VERSION"
PREV_VERSION=$(sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' package.json | head -n1)
PREV_CODE=$(sed -n 's/.*versionCode  *\([0-9][0-9]*\).*/\1/p' android/app/build.gradle | head -n1)
NEW_CODE=$((PREV_CODE + 1))
sed -i "s/\"version\": \"$PREV_VERSION\"/\"version\": \"$VERSION\"/" package.json
sed -i "s/versionCode $PREV_CODE/versionCode $NEW_CODE/" android/app/build.gradle
sed -i "s/versionName \"$PREV_VERSION\"/versionName \"$VERSION\"/" android/app/build.gradle

# 2. Clean Vite-Build (vermeidet Cache-Bug wie v1.3.55)
echo "→ Clean Vite-Build"
rm -rf build/ .svelte-kit/output/
npm run cap:sync >/dev/null 2>&1

# 3. Gradle Release-APK
echo "→ Gradle assembleRelease"
(cd android && ./gradlew assembleRelease \
  -PGROWBUDDY_KEYSTORE_FILE="$KEYSTORE" \
  -PGROWBUDDY_KEYSTORE_PASSWORD="$KS_PASS" \
  -PGROWBUDDY_KEY_ALIAS=growbuddy \
  -PGROWBUDDY_KEY_PASSWORD="$KS_PASS" >/dev/null 2>&1

# 4. ADB install + push (best-effort — WLAN-Debug kann aus sein, blockiert den Release NICHT)
# Ziel-Gerät: bevorzugt $DEVICE, sonst erstes bereits verbundenes Gerät
# (WLAN-Debug vergibt zufällige Ports → mit `adb pair`/mDNS verbundenes Gerät automatisch nutzen).
echo "→ ADB install + push"
DEVICE_OK=0
"$ADB" connect "$DEVICE" >/dev/null 2>&1 || true
TARGET=$("$ADB" devices | awk '$2=="device"{print $1; exit}')
if [ -n "$TARGET" ] && "$ADB" -s "$TARGET" install -r "$APK" >/dev/null 2>&1; then
  DEVICE_OK=1
  "$ADB" -s "$TARGET" shell "am force-stop app.growbuddy.de" >/dev/null 2>&1 || true
  "$ADB" -s "$TARGET" shell "monkey -p app.growbuddy.de -c android.intent.category.LAUNCHER 1" >/dev/null 2>&1 || true
  "$ADB" -s "$TARGET" push "$APK" "//sdcard/Download/GrowBuddy-$VERSION.apk" >/dev/null 2>&1 || true
  "$ADB" -s "$TARGET" shell "rm -f //sdcard/Download/GrowBuddy-$PREV_VERSION.apk" >/dev/null 2>&1 || true
  echo "  📱 Ziel-Gerät: $TARGET"
else
  echo "  ⚠ Kein Gerät erreichbar — Device-Install übersprungen (WLAN-Debug aus?)"
fi

# 4b. PC-Downloads-Kopie aktuell halten (zum Weitergeben an Freunde)
echo "→ PC-Downloads aktualisieren"
DOWNLOADS="$HOME/Downloads"
if [ -d "$DOWNLOADS" ]; then
  cp -f "$APK" "$DOWNLOADS/GrowBuddy-$VERSION.apk"
  rm -f "$DOWNLOADS/GrowBuddy-$PREV_VERSION.apk"
fi

# 5. Git commit + tag + push (alles in einem)
echo "→ Git commit + tag v$VERSION"
git add -A
git commit -m "v$VERSION: $SUBJECT" >/dev/null
git push >/dev/null 2>&1
git tag "v$VERSION"
git push origin "v$VERSION" >/dev/null 2>&1

echo "✓ v$VERSION released (versionCode $NEW_CODE) — GitHub + PC-Downloads aktuell"
if [ "$DEVICE_OK" = "1" ]; then
  echo "  📱 Gerät aktualisiert"
else
  echo "  📱 Gerät NICHT aktualisiert (offline) — APK liegt in Downloads zum Sideload / später via ADB"
fi
