# build-apk.ps1 – Release-APK bauen, OHNE OneDrive-Ärger.
#
# Das Projekt liegt im OneDrive-Ordner; OneDrive macht frisch geschriebene Dateien zu Platzhaltern
# ("Cannot snapshot … not a regular file"). Deshalb baut Gradle in einer Kopie außerhalb von OneDrive
# (%LOCALAPPDATA%\gb-build). Kein git, kein push.
#
#   powershell -ExecutionPolicy Bypass -File scripts\build-apk.ps1            # nur bauen
#   powershell -ExecutionPolicy Bypass -File scripts\build-apk.ps1 -Install   # bauen + adb install -r
#
# Keystore-Passwort aus keystore\keystore.properties (lokal, gitignored) oder $env:GROWBUDDY_KEYSTORE_PASSWORD.
param([switch]$Install)
$ErrorActionPreference = 'Stop'

$repo = Split-Path $PSScriptRoot -Parent
$mirror = Join-Path $env:LOCALAPPDATA 'gb-build'
$keystore = Join-Path $repo 'keystore\growbuddy-release.jks'

$pw = $env:GROWBUDDY_KEYSTORE_PASSWORD
if (-not $pw) {
	$props = Join-Path $repo 'keystore\keystore.properties'
	if (Test-Path $props) { $pw = ((Get-Content $props) | Where-Object { $_ -like 'storePassword=*' }) -replace '^storePassword=', '' }
}
if (-not $pw) { throw 'Keystore-Passwort fehlt (keystore\keystore.properties oder GROWBUDDY_KEYSTORE_PASSWORD)' }

# 1. Web-Build + Capacitor-Sync (im Projekt)
Push-Location $repo
try {
	Remove-Item -Recurse -Force build, .svelte-kit\output -ErrorAction SilentlyContinue
	npm run build | Out-Host
	if ($LASTEXITCODE) { throw 'npm run build fehlgeschlagen' }
	npx cap sync android | Out-Host
	if ($LASTEXITCODE) { throw 'cap sync fehlgeschlagen' }
} finally { Pop-Location }

# 2. Spiegeln (Gradle braucht android\ + node_modules\@capacitor\*). Build-Ordner bleiben im Spiegel (schneller).
function Mirror($from, $to) {
	robocopy $from $to /MIR /XD build .gradle /NFL /NDL /NJH /NJS /NP | Out-Null
	if ($LASTEXITCODE -ge 8) { throw "robocopy $from fehlgeschlagen ($LASTEXITCODE)" }
}
Mirror (Join-Path $repo 'android') (Join-Path $mirror 'android')
Mirror (Join-Path $repo 'node_modules\@capacitor') (Join-Path $mirror 'node_modules\@capacitor')

# 3. Gradle im Spiegel
Push-Location (Join-Path $mirror 'android')
try {
	& .\gradlew.bat assembleRelease --no-daemon -q `
		"-PGROWBUDDY_KEYSTORE_FILE=$keystore" "-PGROWBUDDY_KEYSTORE_PASSWORD=$pw" `
		"-PGROWBUDDY_KEY_ALIAS=growbuddy" "-PGROWBUDDY_KEY_PASSWORD=$pw"
	if ($LASTEXITCODE) { throw 'Gradle-Build fehlgeschlagen' }
} finally { Pop-Location }

# 4. APK nach Downloads (alte GrowBuddy-Next-Versionen dort ersetzen)
$apk = Join-Path $mirror 'android\app\build\outputs\apk\release\app-release.apk'
$version = (Get-Content (Join-Path $repo 'package.json') -Raw | ConvertFrom-Json).version
$dl = Join-Path $env:USERPROFILE 'Downloads'
Get-ChildItem $dl -Filter 'GrowBuddy-Next-*.apk' -ErrorAction SilentlyContinue | Remove-Item -Force
$out = Join-Path $dl "GrowBuddy-Next-$version.apk"
Copy-Item $apk $out
Write-Host "APK: $out"

if ($Install) {
	$adb = Join-Path $env:LOCALAPPDATA 'Android\Sdk\platform-tools\adb.exe'
	& $adb install -r $out
	if ($LASTEXITCODE) { throw 'adb install fehlgeschlagen (Handy per kabellosem Debugging verbunden?)' }
}
