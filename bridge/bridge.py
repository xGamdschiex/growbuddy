#!/usr/bin/env python3
"""GrowBuddy-Bridge: Mars-Hydro-Geräte (Bluetooth) ↔ Supabase.

Läuft als systemd-Dienst auf einem Raspberry Pi neben dem Zelt (siehe install.sh).

  bridge.py            Dienst starten
  bridge.py --pair     neuen Kopplungscode holen und anzeigen
  bridge.py --probe    Geräte suchen und mitlesen – schreibt nichts (Diagnose)

Grundsätze:
- Die Bridge schaltet nie von sich aus. Sie führt Befehle aus der App sofort aus oder gar nicht.
  Einzige Ausnahme: Sie stellt die Geräteuhr, so wie es die Original-App bei jedem Verbinden tut.
- Zeit kommt von der Datenbank (der Pi hat keine Echtzeituhr); intern zählt nur time.monotonic().
- Bluetooth: Scan und Verbindungsaufbau nie gleichzeitig (BlueZ), ein Schreibvorgang je Gerät.
- Statusmeldungen enthalten WLAN-Zugangsdaten der Geräte. Sie werden nur über marshydro.parse_status
  ausgewertet (das diese Felder überspringt) und nie roh protokolliert oder gespeichert.
- Tests: python3 -m unittest discover -s bridge -p "test_*.py"  (ohne bleak/httpx lauffähig)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import platform
import random
import re
import secrets
import signal
import sqlite3
import struct
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import marshydro as mh
import targets as tg

log = logging.getLogger("bridge")

VERSION = 1
STATE_DIR = Path(os.environ.get("GB_STATE_DIR", "/var/lib/growbuddy-bridge"))

# Lokaler Status fürs Display am Zelt (nur Anzeige, keine Geheimnisse). Fehlt das Verzeichnis, wird nichts geschrieben.
STATUS_FILE = Path(os.environ.get("GB_STATUS_FILE", "/run/growbuddy-bridge/status.json"))
SYNC_IDLE_S = 10.0  # niemand schaut zu
SYNC_FAST_S = 2.0  # App ist offen
SAMPLE_S = 60.0
BUCKET_S = 300  # Cloud-Auflösung: 5-Minuten-Mittel
FRESH_S = 30.0  # Status kommt alle ~3 s; älter = Gerät nicht erreichbar
SILENT_S = 90.0  # verbunden, aber so lange stumm → neu verbinden
# Bluetooth-Selbstheilung (23.12.: nach einem Neustart scheiterten beide Geräte 4 min lang an jedem Verbindungsversuch)
HEAL_FORGET_FAILS = 3  # sichtbar, aber so oft vergeblich verbunden → Gerät in BlueZ vergessen (stört das andere nicht)
HEAL_ALL_DOWN_S = 180.0  # kein Gerät verbunden → Bluetooth-Adapter aus/an
HEAL_ONE_DOWN_S = 600.0  # nur eines fehlt, ist aber sichtbar → Adapter aus/an (trennt kurz auch das andere)
HEAL_GAP_S = 600.0  # Adapter höchstens so oft neu starten …
HEAL_ONE_GAP_S = 3600.0  # … wenn das andere Gerät dafür getrennt wird (Test 23.12.: 2,5 min bis beide wieder da waren)
CONFIRM_S = 6.0  # so lange auf die bestätigende Statusmeldung warten (kommt nach 1–3 s)
WRITE_TIMEOUT_S = 5.0
WRITE_GAP_S = 0.3
CLOCK_TOLERANCE_S = 60  # ab dieser Abweichung die Geräteuhr neu stellen
CLOCK_RETRY_S = 600.0
MAX_DEVICES = 4
TZ_NAME = os.environ.get("GB_TZ", "Europe/Berlin")  # Ortszeit der Lampen-Zeitschaltung (Gerät rechnet in UTC)
VPD_STEP_S = 60.0  # so oft prüft die VPD-Steuerung
VPD_TOLERANCE = 0.05  # kPa unter dem Ziel gilt noch als gehalten
VPD_DRY = 1.6  # kPa: darüber "sehr trocken" (kann die Abluft nicht beheben)
VPD_ISSUE_S = 1200.0  # erst nach 20 min melden
ALERT_OFFLINE_S = 600.0  # Gerät so lange stumm → Alarm
ALERT_CLIMATE_S = 600.0  # Hitze/Kälte so lange → Alarm
ALERT_REPEAT_S = 6 * 3600.0  # Alarm bei anhaltendem Problem höchstens so oft wiederholen
ALERT_HOT_C = 40.0  # Nutzerwunsch 2026-11-15: erst ab 40 °C melden
ALERT_COLD_C = 15.0
ALERT_RESOLVED = {"offline": "Gerät ist wieder erreichbar.", "hot": "Temperatur wieder im Rahmen.",
                  "cold": "Temperatur wieder im Rahmen.", "vpd": "VPD-Ziel wird wieder gehalten."}
RAMP_STEP_S = 15.0  # Sonnenauf-/-untergang + Lampen-Wächter
LOCAL_PORT =int(os.environ.get("GB_LOCAL_PORT", "8765"))  # Steuerung vom Zelt-Display, nur 127.0.0.1
VPD_MIN_GAP_S = 300.0  # frühestens so oft wird rF-Max neu an den Lüfter geschickt
VPD_AUTO_S = 300.0  # so oft wird das VPD-Ziel nach Phase nachgeführt
GROW_CARD_S = 120.0  # so oft holt die Bridge die Grow-Kurzinfo
VPD_RAISE_MIN = 2  # rF-Max erst anheben, wenn das Ziel mindestens so viel höher liegt (Hysterese)
# Lüfterregelung (Bridge): Gerät läuft dauerhaft (Automatik-Grenze rF 20–22 %), die Bridge stellt die Stufe
# zwischen min und max nach VPD-Ziel, Temperatur und Außenluft nach.
FANREG_DEFAULT = {"on": False, "min": 25, "max": 60}
FANREG_ALWAYS = {"rh_min": 20, "rh_max": 22}  # unter 22 % rF kommt das Zelt nie → Gerät läuft immer
FANREG_STEP_S = 60.0  # Messwert je Minute
FANREG_STEP_PCT = 5  # grober Schritt (weit vom Ziel) und Mindestabstand für Sprünge zur gelernten besten Stufe
# Schrittweite nach Abstand zum Ziel: Bewertung > 0,1 → 5 %, darunter 2 %, im VPD-Band 1 % (Feinabstimmung)
FANREG_FINE_COST = 0.1
# Gelernte Wirkung: je Lichtzustand und 5-%-Bereich gleitendes Mittel aus VPD, °C und Außenfeuchte jeder
# eingeschwungenen Messung. Keine Umrechnung auf andere Raumluft: an den Daten vom 21./22.12. lag sie bei Licht weiter
# daneben (0,19 kPa) als der rohe Messwert (0,05). Nach einem Fenster-/Abluftwechsel verschiebt stattdessen die erste neue
# Messung die ganze Tabelle.
# Getrennt nach Raumluft (absolute Feuchte in 2-g/m³-Klassen): trocken hilft mehr Abluft, feucht weniger (21.–23.12.:
# unter 10 g/m³ 40–45 % am besten, bei 11–12 g/m³ um 35 %).
FANREG_LEARN_AH = 2
FANREG_LEARN_BUCKET = 5
FANREG_LEARN_ALPHA = 0.3
FANREG_LEARN_MIN_N = 2  # so viele Messungen je Bereich, bevor er zählt
LAMP_GUARD_WAIT_S = 600.0  # Lampe so lange falsch (aus in der Lichtphase / an im Dunkeln) → Zeitschaltung neu setzen
LAMP_GUARD_GAP_S = 300.0  # danach höchstens alle 5 min erneut
FANREG_LAMP_STALE_S = 600.0  # Lampe kurz nicht per Bluetooth erreichbar → so lange gilt ihr letzter Zustand
FANREG_DARK_OFFSET = 0.2  # kPa: VPD-Ziel in der Dunkelphase niedriger
# Suche nach dem „Sweet Spot“ (Perturb & Observe): Stufe ändern, Wirkung abwarten, bewerten, weiter/zurück.
# Mehr Abluft trocknet, kühlt aber auch – und kühlere Luft senkt den VPD. Welche Wirkung überwiegt, hängt von Lampe,
# Pflanzen und Außenluft ab; deshalb wird gemessen statt gerechnet.
# Entfeuchter im Zelt taktet nachts alle ~8 min (29.12.: rF pendelt 53–65 %) → über zwei ganze Takte mitteln, sonst hält die
# Regelung die trockene/feuchte Taktphase für die Wirkung des Lüfters.
FANREG_CYCLE_S = 1500.0  # nach jeder Änderung so lange warten, dann bewerten (rund 9 min Einschwingen + Messfenster)
FANREG_WINDOW_S = 960.0  # bewertet wird das Mittel der letzten 16 min davon
FANREG_HOLD_S = 1800.0  # Optimum gefunden (zurück nach Verschlechterung) → halten, dann erneut prüfen
FANREG_HOLD_LONG_S = 5400.0  # mehr und weniger Abluft brachten beide nichts → länger halten (Luftwechsel beendet es sofort)
FANREG_HINT_BLOCK_S = 6 * 3600.0  # gelernte Stufe im direkten Vergleich widerlegt → so lange nicht wieder dorthin springen
FANREG_EPS = 0.04  # Bewertungs-Unterschied darunter = nicht sicher messbar (Messrauschen ~0,02–0,05 kPa)
FANREG_TIE = 0.02  # innerhalb von EPS: ab hier die bessere Stufe halten, darunter echter Gleichstand → niedrigere Stufe
FANREG_DRY_MARGIN = 0.15  # kPa über dem VPD-Ziel = zu trocken
FANREG_COLD_C = 18.0  # darunter zählt Kälte als Nachteil
# Zelttemperatur springt bei gleicher Lampe (Fenster auf/zu, Abluft raus/in den Raum) → Messung ungültig, neu messen
FANREG_JUMP_C = 1.0  # °C zwischen zwei aufeinanderfolgenden Messfenstern (je 16 min, gleicht den Entfeuchter-Takt aus) …
FANREG_JUMP_PER_PCT = 0.1  # … plus so viel je % Lüfteränderung in der Zeit (die bewegt die Temperatur selbst)
FANREG_JUMP_MIN_N = 45  # so viele Minutenwerte bei gleicher Lampe nötig (sonst Aufheizen/Abkühlen nach Licht-Wechsel)
# Außenluft ändert sich (Fenster auf/zu, Wetter) → Messung ungültig, neu messen
FANREG_OUT_DT = 1.0  # °C
FANREG_OUT_DAH = 0.8  # g/m³
# Vorausschau beim Licht-Wechsel (Zeiten stehen im Lampenplan). Messung 22.12.: Licht aus → in 50 min 27,9 → 20,4 °C und
# 61 → 78 % rF; die Pflanzen geben noch Feuchte ab, während die Luft kühlt. Licht an → VPD steigt in 40 min von selbst.
FANREG_DUSK_AFTER_MIN = 30  # so lange nach Licht-aus noch mehr Abluft
FANREG_DAWN_AFTER_MIN = 10  # so lange nach dem Sonnenaufgang noch nicht suchen
FANREG_DUSK_AH = 1.5  # g/m³ Feuchteüberschuss Zelt gegen Raum: ab hier lohnt mehr Abluft …
FANREG_DUSK_AH_OK = 0.8  # … darunter ist die Feuchte raus
FANREG_DUSK_COLD_C = 19.0  # nicht weiter auskühlen
FANREG_DUSK_DRY = 0.3  # kPa über dem Nacht-Ziel: Zelt schon trocken (Entfeuchter) → keine volle Abluft nötig
# Lüftungshinweis: VPD deutlich unter Ziel und die Raumluft selbst zu feucht → mehr Abluft hilft nicht, nur frische Luft
AIR_HINT_AH = 11.0  # g/m³ Raumluft: ab hier Hinweis …
AIR_HINT_AH_OK = 10.5  # … darunter wieder weg
AIR_HINT_SHORT = 0.15  # kPa unter dem Ziel
AIR_HINT_WAIT_S = 1800.0  # so lange muss es anhalten
AIR_HINT_REPEAT_S = 6 * 3600.0  # Push höchstens so oft
AIR_HINT_QUIET = (23, 8)  # Uhrzeit: Push ohne Ton
OUTDOOR_STEP_S = 5.0  # Außensensor: Mitlesen an/aus prüfen
OUTDOOR_STALE_S = 1800.0  # älter = Außenwert nicht mehr anzeigen

MEAN_KEYS = ("temp_c", "rh", "fan_rpm", "out_temp_c", "out_rh")  # out_*: Außensensor (falls eingerichtet)
LAST_KEYS = ("fan_pct", "lamp_pct", "lamp_on", "vpd_target")  # vpd_target: gültiges VPD-Ziel (Graph zeigt, was wann galt)



# ─── Außensensor: passiv mitlesen (MiBeacon verschlüsselt / BTHome v2 / pvvx 0x181A) ──────────────────
# Ohne Verbindung, nur aus Werbepaketen. MiBeacon (Xiaomi-Originalfirmware) liefert Werte erst, wenn der Sensor in
# Xiaomi Home verknüpft ist, und dann AES-CCM-verschlüsselt → Bind Key nötig. AES in reinem Python (keine Krypto-
# Bibliothek in der venv; ein paar Pakete pro Minute). Der Bind Key wird nie protokolliert oder in Status/Info gezeigt.

UUID_MIBEACON = "0000fe95-0000-1000-8000-00805f9b34fb"
UUID_BTHOME = "0000fcd2-0000-1000-8000-00805f9b34fb"
UUID_ENV = "0000181a-0000-1000-8000-00805f9b34fb"

# ─── AES-128 (FIPS-197), nur Verschlüsseln – mehr braucht CCM nicht ─────────

_SBOX = [0] * 256
_RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36]


def _xtime(a: int) -> int:
    a <<= 1
    return (a ^ 0x1B) & 0xFF if a & 0x100 else a


def _init_sbox() -> None:
    p = q = 1
    while True:
        # p · 3, q / 3 im GF(2^8)
        p = p ^ ((p << 1) & 0xFF) ^ (0x1B if p & 0x80 else 0)
        q ^= q << 1
        q ^= q << 2
        q ^= q << 4
        q &= 0xFF
        if q & 0x80:
            q ^= 0x09
        x = q ^ ((q << 1 | q >> 7) & 0xFF) ^ ((q << 2 | q >> 6) & 0xFF) ^ ((q << 3 | q >> 5) & 0xFF) ^ ((q << 4 | q >> 4) & 0xFF)
        _SBOX[p] = x ^ 0x63
        if p == 1:
            break
    _SBOX[0] = 0x63


_init_sbox()


def _expand_key(key: bytes) -> list[list[int]]:
    w = [list(key[i:i + 4]) for i in range(0, 16, 4)]
    for i in range(4, 44):
        t = list(w[i - 1])
        if i % 4 == 0:
            t = t[1:] + t[:1]
            t = [_SBOX[b] for b in t]
            t[0] ^= _RCON[i // 4 - 1]
        w.append([w[i - 4][j] ^ t[j] for j in range(4)])
    return [sum(w[r * 4:r * 4 + 4], []) for r in range(11)]


def aes128_encrypt_block(key: bytes, block: bytes) -> bytes:
    rk = _expand_key(key)
    s = [block[i] ^ rk[0][i] for i in range(16)]
    for rnd in range(1, 11):
        s = [_SBOX[b] for b in s]  # SubBytes
        s = [s[(i + 4 * (i % 4)) % 16] for i in range(16)]  # ShiftRows (spaltenweise Ablage)
        if rnd != 10:  # MixColumns
            out = []
            for c in range(4):
                a = s[c * 4:c * 4 + 4]
                t = a[0] ^ a[1] ^ a[2] ^ a[3]
                out += [a[i] ^ t ^ _xtime(a[i] ^ a[(i + 1) % 4]) for i in range(4)]
            s = out
        s = [s[i] ^ rk[rnd][i] for i in range(16)]
    return bytes(s)


def ccm_decrypt(key: bytes, nonce: bytes, data: bytes, aad: bytes, tag: bytes) -> bytes | None:
    """AES-CCM (RFC 3610) entschlüsseln + prüfen. None, wenn der Tag nicht passt (falscher Schlüssel)."""
    L = 15 - len(nonce)
    M = len(tag)
    # Klartext über CTR
    out = bytearray()
    for i in range(0, len(data), 16):
        ctr = bytes([L - 1]) + nonce + (i // 16 + 1).to_bytes(L, "big")
        ks = aes128_encrypt_block(key, ctr)
        out += bytes(a ^ b for a, b in zip(data[i:i + 16], ks))
    plain = bytes(out)
    # CBC-MAC
    flags = (0x40 if aad else 0) | (((M - 2) // 2) << 3) | (L - 1)
    b = bytes([flags]) + nonce + len(plain).to_bytes(L, "big")
    x = aes128_encrypt_block(key, b)
    blocks = b""
    if aad:
        a = len(aad).to_bytes(2, "big") + aad
        blocks += a + b"\x00" * (-len(a) % 16)
    blocks += plain + b"\x00" * (-len(plain) % 16)
    for i in range(0, len(blocks), 16):
        x = aes128_encrypt_block(key, bytes(p ^ q for p, q in zip(x, blocks[i:i + 16])))
    s0 = aes128_encrypt_block(key, bytes([L - 1]) + nonce + (0).to_bytes(L, "big"))
    mac = bytes(p ^ q for p, q in zip(x[:M], s0[:M]))
    return plain if mac == tag else None


# ─── Formate ──────────────────────────────────────────────────────────────


def _mac_bytes(mac: str) -> bytes:
    return bytes.fromhex(mac.replace(":", "").replace("-", ""))


def _mi_objects(payload: bytes) -> dict[str, float]:
    out: dict[str, float] = {}
    i = 0
    while i + 3 <= len(payload):
        oid = int.from_bytes(payload[i:i + 2], "little")
        ln = payload[i + 2]
        v = payload[i + 3:i + 3 + ln]
        i += 3 + ln
        if len(v) != ln:
            break
        if oid == 0x1004 and ln == 2:
            out["temp"] = struct.unpack("<h", v)[0] / 10
        elif oid == 0x1006 and ln == 2:
            out["rh"] = struct.unpack("<H", v)[0] / 10
        elif oid == 0x100A and ln >= 1:
            out["bat"] = v[0]
        elif oid == 0x100D and ln == 4:
            t, h = struct.unpack("<hH", v)
            out["temp"], out["rh"] = t / 10, h / 10
    return out


def parse_mibeacon(data: bytes, mac: str, bindkey: bytes | None) -> dict[str, float] | None:
    """MiBeacon v4/v5. None = kein Messwert im Paket (z. B. unverknüpft) oder Schlüssel fehlt/falsch."""
    if len(data) < 5:
        return None
    fc = int.from_bytes(data[0:2], "little")
    version = fc >> 12
    encrypted, has_mac, has_cap, has_obj = fc & 0x08, fc & 0x10, fc & 0x20, fc & 0x40
    if not has_obj:
        return None
    i = 5
    mac_rev = _mac_bytes(mac)[::-1]
    if has_mac:
        if data[i:i + 6] != mac_rev:
            return None  # Paket eines anderen Geräts
        i += 6
    if has_cap:
        cap = data[i]
        i += 1
        if cap & 0x20:
            i += 2  # I/O-Fähigkeit
    if not encrypted:
        return _mi_objects(data[i:]) or None
    if version < 4 or bindkey is None or len(data) < i + 7:
        return None
    payload, ext, tag = data[i:-7], data[-7:-4], data[-4:]
    nonce = mac_rev + data[2:4] + data[4:5] + ext
    plain = ccm_decrypt(bindkey, nonce, payload, b"\x11", tag)
    if plain is None:
        return None
    return _mi_objects(plain) or None


# BTHome v2: Objekt-ID → (Länge, Schlüssel, Faktor, vorzeichenbehaftet)
_BTHOME: dict[int, tuple[int, str | None, float, bool]] = {
    0x00: (1, None, 1, False), 0x01: (1, "bat", 1, False), 0x02: (2, "temp", 0.01, True),
    0x03: (2, "rh", 0.01, False), 0x0C: (2, "mv", 1, False), 0x2E: (1, "rh", 1, False),
    0x45: (2, "temp", 0.1, True), 0x10: (1, None, 1, False), 0x11: (1, None, 1, False),
}


def parse_bthome(data: bytes) -> dict[str, float] | None:
    if not data or data[0] & 0x01 or (data[0] >> 5) != 2:
        return None  # verschlüsselt oder nicht v2
    out: dict[str, float] = {}
    i = 1
    while i < len(data):
        spec = _BTHOME.get(data[i])
        if spec is None:
            break  # unbekanntes Objekt → Rest nicht sicher lesbar
        ln, key, fac, signed = spec
        v = data[i + 1:i + 1 + ln]
        if len(v) != ln:
            break
        i += 1 + ln
        if key:
            out[key] = round(int.from_bytes(v, "little", signed=signed) * fac, 2)
    return out or None


def parse_env(data: bytes, mac: str) -> dict[str, float] | None:
    """0x181A: pvvx (15 Byte, little endian) oder atc1441 (13 Byte, big endian)."""
    m = _mac_bytes(mac)
    if len(data) >= 15 and data[0:6] == m[::-1]:
        t, h, mv, bat = struct.unpack("<hHHB", data[6:13])
        return {"temp": t / 100, "rh": h / 100, "mv": mv, "bat": bat}
    if len(data) >= 13 and data[0:6] == m:
        t, h, bat, mv = struct.unpack(">hBBH", data[6:12])
        return {"temp": t / 10, "rh": h, "bat": bat, "mv": mv}
    return None


def parse_adv(service_data: dict[str, bytes], mac: str, bindkey: bytes | None) -> dict[str, float] | None:
    for uuid, data in service_data.items():
        u = uuid.lower()
        if u == UUID_BTHOME:
            r = parse_bthome(bytes(data))
        elif u == UUID_ENV:
            r = parse_env(bytes(data), mac)
        elif u == UUID_MIBEACON:
            r = parse_mibeacon(bytes(data), mac, bindkey)
        else:
            continue
        if r:
            return r
    return None


def plausible(v: dict[str, float]) -> dict[str, float]:
    """Unsinnige Werte verwerfen (−40…60 °C, 0…100 % rF)."""
    out = dict(v)
    if "temp" in out and not -40 <= out["temp"] <= 60:
        out.pop("temp")
    if "rh" in out and not 0 <= out["rh"] <= 100:
        out.pop("rh")
    return out


def check_outdoor(raw: Any) -> dict | None:
    """Einstellung {mac, key?} prüfen. key = 32 Hex-Zeichen (Bind Key) oder None."""
    if not isinstance(raw, dict):
        return None
    mac = str(raw.get("mac") or "").upper()
    parts = mac.split(":")
    if len(parts) != 6 or not all(len(p) == 2 and all(c in "0123456789ABCDEF" for c in p) for p in parts):
        return None
    key = raw.get("key")
    if key is not None:
        key = str(key).strip().lower()
        if len(key) != 32 or any(c not in "0123456789abcdef" for c in key):
            return None
    return {"mac": mac, "key": key}


# ─── Konfiguration ───────────────────────────────────────────────────────


@dataclass
class Config:
    path: Path
    supabase_url: str = ""
    anon_key: str = ""
    token: str = ""

    @classmethod
    def load(cls, path: Path) -> "Config":
        data = json.loads(path.read_text()) if path.exists() else {}
        cfg = cls(
            path=path,
            supabase_url=str(data.get("supabase_url", "")).rstrip("/"),
            anon_key=str(data.get("anon_key", "")),
            token=str(data.get("token", "")),
        )
        if not cfg.token:
            cfg.token = secrets.token_urlsafe(32)
            cfg.save()
        return cfg

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(
                {"supabase_url": self.supabase_url, "anon_key": self.anon_key, "token": self.token},
                indent=2,
            )
        )
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)


# ─── Zeit, Aggregation, Puffer (reine Logik) ─────────────────────────────


def local_to_utc(hhmm: str, tz: str | None = None, at: datetime | None = None) -> str:
    """Ortszeit "HH:MM" → UTC "HH:MM" für das heutige Datum (Sommer-/Winterzeit beachtet)."""
    from zoneinfo import ZoneInfo

    zone = ZoneInfo(tz or TZ_NAME)
    day = (at or datetime.now(zone)).astimezone(zone)
    h, m = (int(x) for x in hhmm.split(":"))
    local = day.replace(hour=h, minute=m, second=0, microsecond=0)
    return local.astimezone(timezone.utc).strftime("%H:%M")


class Clock:
    """Wanduhr aus der DB-Zeit. Unabhängig von der Systemuhr des Pi."""

    def __init__(self, mono: Callable[[], float] = time.monotonic):
        self._mono = mono
        self._offset: float | None = None

    @property
    def known(self) -> bool:
        return self._offset is not None

    def set_server_now(self, server_now: float) -> None:
        self._offset = float(server_now) - self._mono()

    def wall(self, mono_t: float) -> float:
        if self._offset is None:
            raise RuntimeError("Uhr noch nicht bekannt")
        return mono_t + self._offset

    def now(self) -> float:
        return self.wall(self._mono())


class Aggregator:
    """Sammelt Minutenwerte und gibt fertige 5-Minuten-Zeilen heraus – erst, wenn die Uhr stimmt."""

    def __init__(self, clock: Clock, bucket_s: int = BUCKET_S, max_samples: int = 1500):
        self.clock = clock
        self.bucket_s = bucket_s
        self._samples: deque[tuple[float, dict]] = deque(maxlen=max_samples)

    def add(self, mono_t: float, sample: dict) -> None:
        if any(v is not None for v in sample.values()):
            self._samples.append((mono_t, sample))

    def flush(self) -> list[dict]:
        if not self.clock.known:
            return []
        now = self.clock.now()
        done: dict[int, list[dict]] = {}
        keep: deque[tuple[float, dict]] = deque(maxlen=self._samples.maxlen)
        for mono_t, sample in self._samples:
            bucket = int(self.clock.wall(mono_t) // self.bucket_s) * self.bucket_s
            if bucket + self.bucket_s <= now:
                done.setdefault(bucket, []).append(sample)
            else:
                keep.append((mono_t, sample))
        self._samples = keep
        return [self._row(b, done[b]) for b in sorted(done)]

    @staticmethod
    def _row(bucket: int, samples: list[dict]) -> dict:
        row: dict[str, Any] = {"t": datetime.fromtimestamp(bucket, timezone.utc).isoformat()}
        for key in MEAN_KEYS:
            vals = [s[key] for s in samples if s.get(key) is not None]
            row[key] = None if not vals else round(sum(vals) / len(vals), 0 if key == "fan_rpm" else 2)
        if row["fan_rpm"] is not None:
            row["fan_rpm"] = int(row["fan_rpm"])
        for key in LAST_KEYS:
            vals = [s[key] for s in samples if s.get(key) is not None]
            row[key] = vals[-1] if vals else None
        return row


class Buffer:
    """Fertige Messzeilen auf der SD-Karte, bis die Datenbank sie bestätigt hat."""

    def __init__(self, path: str | Path, max_rows: int = 120_000):
        self._db = sqlite3.connect(str(path))
        self._db.execute("create table if not exists readings (t text primary key, body text not null)")
        self._db.commit()
        self._max = max_rows

    def put(self, rows: list[dict]) -> None:
        if not rows:
            return
        self._db.executemany(
            "insert or replace into readings (t, body) values (?, ?)",
            [(r["t"], json.dumps(r)) for r in rows],
        )
        extra = self.count() - self._max
        if extra > 0:
            self._db.execute(
                "delete from readings where t in (select t from readings order by t limit ?)", (extra,)
            )
        self._db.commit()

    def peek(self, n: int) -> list[dict]:
        cur = self._db.execute("select body from readings order by t limit ?", (n,))
        return [json.loads(body) for (body,) in cur.fetchall()]

    def drop(self, ts: list[str]) -> None:
        if ts:
            self._db.executemany("delete from readings where t = ?", [(t,) for t in ts])
            self._db.commit()

    def count(self) -> int:
        return int(self._db.execute("select count(*) from readings").fetchone()[0])


# ─── Bluetooth ───────────────────────────────────────────────────────────


@dataclass
class Found:
    name: str
    address: str
    rssi: int | None = None
    handle: Any = None  # BLEDevice aus dem Scan


class BleakConn:
    def __init__(self, client: Any):
        self._client = client

    @property
    def connected(self) -> bool:
        return bool(self._client.is_connected)

    async def write(self, data: bytes) -> None:
        await self._client.write_gatt_char(mh.WRITE_UUID, data, response=True)

    async def close(self) -> None:
        try:
            await self._client.disconnect()
        except Exception as e:  # Verbindung ist ohnehin weg
            log.debug("Trennen: %s", e)


class BleakBackend:
    """Dünne Hülle um bleak. Import erst hier, damit die Logik ohne bleak testbar bleibt."""

    async def scan(self, timeout: float) -> list[Found]:
        from bleak import BleakScanner

        found = await BleakScanner.discover(timeout=timeout, return_adv=True)
        out = []
        for dev, adv in found.values():
            name = adv.local_name or dev.name or ""
            if name.startswith(mh.NAME_PREFIX):
                out.append(Found(name=name, address=dev.address, rssi=adv.rssi, handle=dev))
        return out

    async def listen(self, on_adv: Callable[[str, dict, int | None], None]) -> Any:
        """Passiv mitlesen (Außensensor): Werbepakete aller Geräte an on_adv. Rückgabe: Scanner (stop() beendet)."""
        from bleak import BleakScanner

        scanner = BleakScanner(detection_callback=lambda d, a: on_adv(d.address, dict(a.service_data), a.rssi))
        await scanner.start()
        return scanner

    async def forget(self, found: Found) -> None:
        """Gerät aus BlueZ entfernen (hängende Verbindung/alte Daten). Der nächste Scan findet es neu; es gibt keine Kopplung."""
        path = (getattr(found.handle, "details", None) or {}).get("path")
        if path:
            await self._bluez(path.rsplit("/", 1)[0], "org.bluez.Adapter1", "RemoveDevice", "o", [path])

    async def reset(self) -> None:
        """Bluetooth-Adapter aus- und wieder einschalten."""
        from dbus_fast import Variant

        async def power(on: bool) -> None:
            await self._bluez("/org/bluez/hci0", "org.freedesktop.DBus.Properties", "Set", "ssv",
                              ["org.bluez.Adapter1", "Powered", Variant("b", on)])

        try:
            await power(False)
            await asyncio.sleep(2)
        finally:
            for i in range(5):  # darf auf keinen Fall ausgeschaltet bleiben
                try:
                    await power(True)
                    break
                except Exception:
                    if i == 4:
                        raise
                    await asyncio.sleep(2)
        await asyncio.sleep(1)

    @staticmethod
    async def _bluez(path: str, interface: str, member: str, signature: str, body: list) -> None:
        from dbus_fast import BusType, Message, MessageType
        from dbus_fast.aio import MessageBus

        bus = await asyncio.wait_for(MessageBus(bus_type=BusType.SYSTEM).connect(), 5)
        try:
            reply = await asyncio.wait_for(bus.call(Message(destination="org.bluez", path=path, interface=interface, member=member,
                                                            signature=signature, body=body)), 10)
            if reply is not None and reply.message_type == MessageType.ERROR:
                raise RuntimeError(f"{reply.error_name}: {reply.body}")
        finally:
            bus.disconnect()

    async def connect(self, found: Found, on_data: Callable[[bytes], None], on_disconnect: Callable[[], None]) -> BleakConn:
        from bleak import BleakClient

        client = BleakClient(found.handle, disconnected_callback=lambda _c: on_disconnect(), timeout=20)
        await client.connect()  # nie pair(): die Geräte arbeiten ohne Kopplung
        try:
            await client.start_notify(mh.NOTIFY_UUID, lambda _ch, data: on_data(bytes(data)))
        except Exception:
            await client.disconnect()
            raise
        return BleakConn(client)


def abs_humidity(temp_c: float, rh: float) -> float:
    """Absolute Feuchte in g/m³ (Magnus)."""
    import math

    return 6.112 * math.exp(17.67 * temp_c / (temp_c + 243.5)) * rh * 2.1674 / (273.15 + temp_c)


def climate_at_level(temp_c: float, rh: float, out: dict | None, level: int | None, target_level: int,
                     light: bool | None = None) -> tuple[float, float] | None:
    """Erwarteter VPD bei einer anderen Lüfterstufe. Abstand innen–außen (Temperatur und absolute Feuchte) schrumpft
    etwa mit 1/Luftmenge (Lampe und Pflanzen liefern gleich viel Wärme/Wasser nach); Luftmenge ∝ Stufe.
    Schätzung – real kommt noch Trägheit dazu. None ohne Außenwerte oder bei stehendem Lüfter."""
    if not out or out.get("temp") is None or out.get("rh") is None or not level or level <= 0 or target_level <= 0:
        return None
    f = level / target_level
    t = out["temp"] + (temp_c - out["temp"]) * f
    ah_out = abs_humidity(out["temp"], out["rh"])
    ah = ah_out + (abs_humidity(temp_c, rh) - ah_out) * f
    return t, mh.vpd(t, min(100.0, ah / abs_humidity(t, 100.0) * 100), mh.leaf_offset(light))


def vpd_at_level(temp_c: float, rh: float, out: dict | None, level: int | None, target_level: int) -> float | None:
    c = climate_at_level(temp_c, rh, out, level, target_level)
    return None if c is None else round(c[1], 2)


def more_air_lowers_vpd(vpd: float, temp_c: float, out: dict | None, level: int, light: bool | None) -> bool:
    """Senkt mehr Raumluft den VPD (kühler und/oder feuchter als im Zelt)? Nur die Richtung, nicht die Höhe."""
    rh = (mh.vpd(temp_c, 0, mh.leaf_offset(light)) - vpd) / mh.vpd(temp_c, 0, 0) * 100
    c = climate_at_level(temp_c, max(1.0, min(100.0, rh)), out, level, level + FANREG_STEP_PCT, light)
    return c is not None and c[1] < vpd


def best_level(temp_c: float, rh: float, out: dict | None, level: int | None, lo: int, hi: int,
               target: float | None, light: bool | None = None) -> dict | None:
    """Voraussichtlich beste Stufe (kleinste fanreg_cost; bei Gleichstand die niedrigere) aus dem heutigen
    Innen/Außen-Abstand. Grobe Schätzung als Startpunkt – die Suche misst danach nach."""
    best = None
    for lv in range(lo, hi + 1):
        c = climate_at_level(temp_c, rh, out, level, lv, light)
        if c is None:
            return None
        cost = fanreg_cost(c[1], c[0], target)
        if best is None or cost < best[0] - 1e-9:
            best = (cost, lv, c)
    return None if best is None else {"level": best[1], "vpd": round(best[2][1], 2), "temp": round(best[2][0], 1)}


def check_fanreg(p: object, cur: dict | None = None) -> dict | None:
    """Einstellung der Lüfterregelung prüfen: {on, min, max}; min ≥ 25, max ≤ 100, mindestens 5 % Spanne."""
    if not isinstance(p, dict):
        return None
    out = dict(cur or FANREG_DEFAULT)
    if "on" in p:
        if not isinstance(p["on"], bool):
            return None
        out["on"] = p["on"]
    for k in ("min", "max"):
        if k in p:
            v = p[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                return None
            out[k] = int(v)
    if not (mh.LEVEL_MIN["fan"] <= out["min"] <= out["max"] - 5 and out["max"] <= mh.LEVEL_MAX):
        return None
    return {"on": out["on"], "min": out["min"], "max": out["max"]}


def fanreg_target(vpd_min: float | None, light_on: bool | None) -> float | None:
    """VPD-Ziel der Lüfterregelung: in der Dunkelphase niedriger (Spaltöffnungen zu, kaum Verdunstung)."""
    if vpd_min is None:
        return None
    return round(max(mh.VPD_RANGE[0], vpd_min - FANREG_DARK_OFFSET), 2) if light_on is False else vpd_min


def fanreg_step_pct(cost: float) -> int:
    """Schrittweite der Suche: grob weit weg vom Ziel, fein (1 %) im VPD-Band."""
    return 1 if cost <= 1e-9 else 2 if cost < FANREG_FINE_COST else FANREG_STEP_PCT


def fanreg_cost(vpd: float, temp_c: float, target: float | None) -> float:
    """Bewertung des Klimas (0 = ideal): Abstand zum VPD-Band in kPa + Kälte (0,1 je °C unter 18 °C).
    Wärme zählt bewusst nicht (Nutzerwunsch: Luftfeuchte vor Temperatur) – Hitze treibt den Lüfter nie hoch."""
    c = 0.0
    if target is not None:
        c += max(0.0, target - VPD_TOLERANCE - vpd) + max(0.0, vpd - target - FANREG_DRY_MARGIN)
    c += 0.1 * max(0.0, FANREG_COLD_C - temp_c)
    return c


def light_change(minute: float, light_min: int, ramp: dict | None) -> tuple[str, float] | None:
    """Licht-Wechsel nach Lampenplan, `minute` Minuten nach Lichtbeginn: ("dawn"|"dusk", Restminuten) oder None."""
    if light_min >= 1440:
        return None
    rise, sset = (min((ramp or {}).get(k, 0), light_min // 2) for k in ("rise", "set"))
    if minute < rise + FANREG_DAWN_AFTER_MIN:
        return "dawn", rise + FANREG_DAWN_AFTER_MIN - minute
    if light_min - sset <= minute < light_min + FANREG_DUSK_AFTER_MIN:
        return "dusk", light_min + FANREG_DUSK_AFTER_MIN - minute
    return None


def learn_light(light: bool | None) -> str:
    return "on" if light is True else "off" if light is False else "?"


def learn_key(light: str, ah: float | None) -> str:
    """Tabelle je Lichtzustand und Raumluft-Klasse, z. B. "on|10" = Licht an, 10–12 g/m³."""
    return f"{light}|{'?' if ah is None else int(ah // FANREG_LEARN_AH * FANREG_LEARN_AH)}"


def check_learn(data: object) -> dict:
    """Gespeicherte Lerntabelle prüfen: {"on|10": {"40": [vpd, °C, außen g/m³|None, n]}}. Ältere Tabellen ohne
    Raumluft-Klasse ("on"/"off") werden anhand der gespeicherten Außenfeuchte einsortiert."""
    out: dict = {}
    if not isinstance(data, dict):
        return out
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)  # noqa: E731
    for light, rows in data.items():
        if not isinstance(light, str) or not re.fullmatch(r"(on|off)(\|(\d{1,2}|\?))?", light) or not isinstance(rows, dict):
            continue
        for lv, r in rows.items():
            if (isinstance(lv, str) and lv.isdigit() and isinstance(r, list) and len(r) == 4 and num(r[0]) and num(r[1])
                    and (r[2] is None or num(r[2])) and num(r[3]) and 0 < r[0] < 5 and -10 < r[1] < 60):
                out.setdefault(light if "|" in light else learn_key(light, r[2]), {})[lv] = [float(r[0]), float(r[1]), None if r[2] is None else float(r[2]), int(r[3])]
    return out


class FanTuner:
    """Sucht die Lüfterstufe mit dem besten Klima (Perturb & Observe, wie MPPT bei Solarreglern).

    Ablauf: Stufe um 5/2/1 % ändern (je näher am Ziel, desto feiner) → 25 min warten → Mittel der letzten 16 min bewerten (fanreg_cost) →
    besser: weiter in dieselbe Richtung; schlechter: zurück und 30 min halten (Optimum), dann erneut prüfen;
    kaum Unterschied: die etwas bessere Stufe halten; echter Gleichstand: die niedrigere. Messungen über einen
    Licht-Wechsel werden verworfen. Ändert sich die Außenluft oder springt die Zelttemperatur (Fenster, Abluft raus/in den
    Raum), gilt keine alte Messung mehr: auf der jetzigen Stufe neu messen. Die Modell-Schätzung steuert nichts.
    """

    def __init__(self, learn: dict | None = None, best: dict | None = None) -> None:
        self.samples: deque[tuple] = deque(maxlen=60)  # (t, vpd, °C, Licht, außen °C, außen g/m³)
        self.out_ref: tuple[float, float] | None = None  # Außenluft beim letzten Ansetzen
        self.changed_at: float | None = None
        self.prev: dict | None = None  # Bewertung vor der letzten Änderung: {cost, level, key}
        self.hold_until = -1e9
        self.cost: float | None = None
        self.phase = "start"
        self.best: dict = dict(best or {})  # Optimum je Lichtzustand ("on"/"off") → Startpunkt nach dem Licht-Wechsel
        self.checked_at: float | None = None  # letzte Bewertung (Monotonzeit)
        self.ref: dict | None = None  # beste Messung im jetzigen Licht-/Außenzustand: {cost, level, key}
        self.learn: dict = learn if learn is not None else {}  # gelernte Wirkung, siehe check_learn
        self.learned_at = -1e9
        self.learn_changed = False
        self.rebase: set[str] = set()  # Lichtzustände, deren Tabelle nach einem Luftwechsel neu einzupegeln ist
        self.last_level: int | None = None
        self.moves: deque[tuple[float, int]] = deque(maxlen=20)  # (t, |Änderung| in %) – auch Änderungen von Hand
        self.jump_at = -1e9
        self.held = False  # gerade gehalten → nächste Bewertung ist ein frischer Ausgangswert
        self.failed = 0  # Richtung des letzten erfolglosen Versuchs (±1) → danach die andere probieren
        self.fails = 0  # erfolglose Versuche in Folge
        self.hinted: int | None = None  # gerade auf diese gelernte Stufe gesprungen
        self.hint_block: tuple[int, float] | None = None  # (widerlegte Stufe, gesperrt bis)
        self.light: bool | None = None  # letzter bekannter Lichtzustand

    def add(self, t: float, vpd: float, temp_c: float, key: tuple, out: dict | None = None) -> None:
        o_t = o_ah = None
        if out and out.get("temp") is not None and out.get("rh") is not None:
            o_t, o_ah = out["temp"], abs_humidity(out["temp"], out["rh"])
        self.samples.append((t, vpd, temp_c, key, o_t, o_ah))

    def _out_now(self) -> tuple[float, float] | None:
        """Letzter Außenwert (Sensorrauschen ~0,1 °C liegt weit unter den Schwellen)."""
        for x in reversed(self.samples):
            if x[4] is not None:
                return x[4], x[5]
        return None

    def _outside_changed(self) -> bool:
        cur = self._out_now()
        if cur is None or self.out_ref is None:
            return False
        return abs(cur[0] - self.out_ref[0]) > FANREG_OUT_DT or abs(cur[1] - self.out_ref[1]) > FANREG_OUT_DAH

    def _temp_jumped(self, t: float) -> bool:
        """Zelttemperatur (Mittel über 16 min) deutlich gesprungen, ohne dass Lampe oder Lüfter es erklären."""
        xs = self.samples
        if len(xs) < FANREG_JUMP_MIN_N or t - self.jump_at < 2 * FANREG_WINDOW_S or len({x[3] for x in xs}) > 1:
            return False
        old = [x[2] for x in xs if t - 2 * FANREG_WINDOW_S <= x[0] < t - FANREG_WINDOW_S]
        new = [x[2] for x in xs if x[0] >= t - FANREG_WINDOW_S]
        if len(old) < 8 or len(new) < 8:
            return False
        # Lüfter wirkt nach → auch Änderungen kurz vor dem Vergleichsfenster zählen
        moved = sum(d for mt, d in self.moves if mt >= t - 2 * FANREG_WINDOW_S - 300)
        return abs(sum(new) / len(new) - sum(old) / len(old)) >= FANREG_JUMP_C + FANREG_JUMP_PER_PCT * moved

    def _air_changed(self, t: float) -> None:
        """Fenster/Abluft/Wetter gewechselt: laufende Suche verwerfen, Gelerntes bei der nächsten Messung einpegeln."""
        self.prev, self.ref, self.phase, self.hold_until = None, None, "measure", -1e9
        self.held, self.failed, self.fails = False, 0, 0
        self.hinted = self.hint_block = None
        self.rebase = {"on", "off"}
        self._moved(t)

    def _window(self, t: float) -> tuple[float, float, tuple, float | None] | None:
        start = max(t - FANREG_WINDOW_S, (t if self.changed_at is None else self.changed_at) + FANREG_CYCLE_S - FANREG_WINDOW_S)
        xs = [x for x in self.samples if x[0] >= start - 1]
        if len(xs) < 4 or len({x[3] for x in xs}) > 1:
            return None
        ah = [x[5] for x in xs if x[5] is not None]
        return (sum(x[1] for x in xs) / len(xs), sum(x[2] for x in xs) / len(xs), xs[0][3],
                sum(ah) / len(ah) if ah else None)

    def _learn(self, t: float, level: int, w: tuple) -> None:
        """Eingeschwungene Messung in die Lerntabelle (gleitendes Mittel je Lichtzustand und 5-%-Bereich)."""
        vpd, temp, key, ah = w
        light = learn_light(key[0])
        if light == "?":
            return
        lv = str(int(round(level / FANREG_LEARN_BUCKET)) * FANREG_LEARN_BUCKET)
        name = learn_key(light, ah)
        rows = self.learn.setdefault(name, {})
        if light in self.rebase:
            self.rebase.discard(light)
            if rows:  # Form der Kurve bleibt, nur die Höhe ändert sich → alle Bereiche um denselben Betrag verschieben
                near = rows[min(rows, key=lambda k: abs(int(k) - level))]
                dv, dt = vpd - near[0], temp - near[1]
                for r in rows.values():
                    r[0], r[1] = max(0.01, round(r[0] + dv, 3)), round(r[1] + dt, 2)
        row = rows.get(lv)
        if row is None:
            row = [vpd, temp, ah, 0]
        else:
            a = FANREG_LEARN_ALPHA
            row = [row[0] + a * (vpd - row[0]), row[1] + a * (temp - row[1]), ah, row[3]]
        row[3] = min(99, row[3] + 1)
        rows[lv] = [round(row[0], 3), round(row[1], 2), None if row[2] is None else round(row[2], 2), row[3]]
        self.learned_at, self.learn_changed = t, True

    def measured_best(self, light: bool | None, lo: int, hi: int, target: float | None) -> dict | None:
        """Beste Stufe aus den Messungen bei ähnlicher Raumluft; bei Gleichstand die niedrigere.
        None, solange weniger als zwei Bereiche genug Messungen haben."""
        now = self._out_now()
        rows = self.learn.get(learn_key(learn_light(light), None if now is None else now[1]), {})
        cand = []
        for lv, (v, temp, _ah, n) in rows.items():
            if n >= FANREG_LEARN_MIN_N and lo <= int(lv) <= hi:
                cand.append((fanreg_cost(v, temp, target), int(lv), v, temp))
        if len(cand) < 2:
            return None
        low = min(c[0] for c in cand)
        c = min((c for c in cand if c[0] <= low + FANREG_EPS / 2), key=lambda c: c[1])
        top = max(cand, key=lambda c: c[2])
        return {"level": c[1], "vpd": round(c[2], 2), "temp": round(c[3], 1), "src": "measured",
                "reach": round(top[2], 2), "levels": len(cand)}

    def _moved(self, t: float) -> None:
        self.changed_at = t
        self.out_ref = self._out_now()

    def _light_switch(self, t: float, level: int, lo: int, hi: int, target: float | None) -> tuple[int, str]:
        """Anderes Licht: alte Bewertung verwerfen, zur besten bekannten Stufe dieses Lichtzustands."""
        self.prev, self.phase, self.held, self.failed, self.fails = None, "measure", False, 0, 0
        self.hinted = self.hint_block = None
        self._moved(t)
        light = self.samples[-1][3][0] if self.samples else None
        jump = self.best.get(learn_light(light))
        mb = self.measured_best(light, lo, hi, target)
        if mb is not None:
            jump = mb["level"]
        if jump is not None and lo <= jump <= hi and jump != level:
            return jump, "Licht gewechselt – zum letzten Optimum"
        return level, "Licht gewechselt – misst neu"

    def decide(self, t: float, level: int, lo: int, hi: int, target: float | None,
               temp_now: float, out: dict | None, hint: int | None = None) -> tuple[int, str]:
        """hint: beste Stufe aus eigenen Messungen (measured_best), nie die Modell-Schätzung."""
        if self.last_level is not None and level != self.last_level:
            self.moves.append((t, abs(level - self.last_level)))
        self.last_level = level
        light = self.samples[-1][3][0] if self.samples else None
        switched = light is not None and self.light is not None and light != self.light
        if light is not None:
            self.light = light
        cur = max(lo, min(hi, level))
        if cur != level:
            self.prev, self.phase = None, "search"
            self._moved(t)
            return cur, "Grenzen"
        if self.changed_at is None:
            self._moved(t)
            self.phase = "measure"
            return level, "misst"
        if self._outside_changed():
            self._air_changed(t)
            return level, "Außenluft geändert (Fenster?) – misst neu"
        if self._temp_jumped(t):
            self.jump_at = t
            self._air_changed(t)
            return level, "Zelttemperatur gesprungen (Fenster/Abluft?) – misst neu"
        if switched and t < self.hold_until:  # gehaltenes Optimum gilt nur für das alte Licht
            self.hold_until = -1e9
            return self._light_switch(t, level, lo, hi, target)
        if t < self.hold_until:
            self.phase = "hold"
            if t - self.changed_at >= FANREG_CYCLE_S and t - self.learned_at >= FANREG_CYCLE_S:
                w = self._window(t)  # beim Halten weiter lernen (je Zyklus eine Messung)
                if w is not None:
                    self._learn(t, level, w)
            return level, "Optimum gefunden – hält"
        if t - self.changed_at < FANREG_CYCLE_S:
            return level, "wartet auf Wirkung" if self.phase == "search" else "misst"
        w = self._window(t)
        if w is None:
            return self._light_switch(t, level, lo, hi, target)
        vpd, temp, key, _ah = w
        self._learn(t, level, w)
        self.checked_at = t
        cost = fanreg_cost(vpd, temp, target)
        self.cost = round(cost, 3)
        if self.held:  # nach 30+ min Halten zählt der alte Vergleichswert nicht mehr (Raumluft kann sich geändert haben)
            self.held, self.prev, self.ref = False, None, None
        prev = self.prev if self.prev and self.prev["key"] == key else None
        ref = self.ref if self.ref and self.ref["key"] == key and lo <= self.ref["level"] <= hi else None
        if ref is not None and ref["level"] == level:
            ref = self.ref = {"cost": cost, "level": level, "key": key}  # gleiche Stufe neu gemessen → alter Wert zählt nicht mehr
        peak = False
        pct = None
        hinted, self.hinted = self.hinted, None
        if self.hint_block and (t >= self.hint_block[1] or hint != self.hint_block[0]):
            self.hint_block = None
        moved = 0 if prev is None else (level > prev["level"]) - (level < prev["level"])
        if prev is None or moved == 0:
            humid = target is not None and vpd < target - VPD_TOLERANCE
            if hint is not None and self.hint_block is None and abs(hint - level) >= FANREG_STEP_PCT:
                self.hinted = hint
                step, why = (1 if hint > level else -1), f"Messungen: {hint} % am besten – dorthin"
                pct = abs(hint - level)
            elif humid and self.failed > 0:
                step, why = -1, "zu feucht – weniger Abluft probieren"  # mehr hat zuletzt nichts gebracht
            elif target is not None and vpd > target + FANREG_DRY_MARGIN:
                # Erste Richtung aus der gemessenen Raumluft, nach einem Fehlversuch die andere
                more = self.failed < 0 or (self.failed == 0 and more_air_lowers_vpd(vpd, temp, out, level, key[0]))
                step, why = (1, "zu trocken – mehr Abluft probieren") if more else (-1, "zu trocken – weniger Abluft probieren")
            else:
                step, why = (1, "zu feucht – mehr Abluft probieren") if humid else (-1, "weniger Lüfter probieren")
        else:
            d = cost - prev["cost"]
            if d < -FANREG_EPS:
                step, why = moved, "besser – weiter so"
            elif d > FANREG_EPS:
                step, why, peak = -moved, "schlechter – zurück", True
            elif ref is not None and cost > ref["cost"] + FANREG_TIE and ref["level"] != level:
                step, why, peak = (1 if ref["level"] > level else -1), "kaum Unterschied – bessere Stufe halten", True
                pct = abs(ref["level"] - level)
            elif moved > 0 and d <= -FANREG_TIE:
                step, why, peak, pct = 0, "etwas besser – hält", True, 0
            elif moved > 0:
                step, why, peak = -1, "kein Unterschied – zurück zur niedrigeren Stufe", True
            else:
                step, why = -1, "kein Unterschied – weniger Lüfter"  # bis es messbar schlechter wird
        if pct is None:
            pct = abs(level - prev["level"]) if peak else fanreg_step_pct(cost)  # zurück = genau auf die vorige Stufe
        if peak and step != 0 and hinted == level:  # Sprung brachte nichts (auch bei kleinem Unterschied) → nicht wiederholen
            self.hint_block = (level, t + FANREG_HINT_BLOCK_S)
        if peak:
            self.failed = moved if step != 0 else 0
            self.fails = self.fails + 1 if step != 0 else 0
        elif moved and why.startswith("besser"):
            self.failed = self.fails = 0
        if ref is None or cost < ref["cost"]:
            self.ref = {"cost": cost, "level": level, "key": key}
        if (prev is None or moved == 0) and not lo <= level + step * pct <= hi:
            step, why = -step, "am Rand – andere Richtung probieren"  # sonst bliebe die Suche am Rand hängen
        new = max(lo, min(hi, level + step * pct))
        self.prev = {"cost": cost, "level": level, "key": key}
        self._moved(t)
        if peak:
            self.hold_until = t + FANREG_CYCLE_S + (FANREG_HOLD_LONG_S if self.fails >= 2 else FANREG_HOLD_S)
            self.held = True
            self.best[learn_light(key[0])] = new
        if new == level:
            self.phase = "hold"
            if step == 0:
                return level, why
            self.hold_until = max(self.hold_until, t + FANREG_HOLD_S)
            self.held = True
            return level, "am " + ("Minimum" if level == lo else "Maximum") + " – hält"
        self.phase = "search"
        return new, why


class DeviceLink:
    """Ein Gerät: Verbindung, zuletzt gemeldeter Status, Befehle."""

    def __init__(self, ident: mh.Ident, mono: Callable[[], float] = time.monotonic, route: Callable[[str], None] | None = None):
        self.ident = ident
        self._mono = mono
        # Statuszeilen der Lampe kommen zeitweise über die Lüfter-Verbindung (Mesh) → immer nach ID zuordnen.
        self.route = route or self._route_own
        self.found: Found | None = None
        self.conn: Any = None
        self.status: mh.Status | None = None
        self.status_at: float | None = None
        self.connected_at = 0.0
        self.time_set_at = -1e9
        self.rssi: int | None = None
        self.next_try = 0.0
        self._backoff = 2.0
        self._lines = mh.LineBuffer()
        self._changed = asyncio.Event()
        self._write_lock = asyncio.Lock()
        self._last_write = -1e9
        # Lüfter-Automatik: das Gerät meldet die Grenzen nicht zurück → letzter gesetzter Stand (Bridge speichert ihn)
        caps = mh.caps(ident.model)
        self.auto_cfg: dict[str, int] | None = dict(mh.AUTO_DEFAULT) if caps.get("auto") else None
        self.vpd_min: float | None = None  # VPD-Steuerung aktiv, wenn gesetzt
        self.vpd_sent_at = -1e9
        # VPD-Ziel automatisch nach Phase (Kurve aus targets.py, max. 0,05 kPa/Tag); Hand-Eingabe schaltet es ab
        self.vpd_auto: dict | None = ({"on": False, "value": None, "t": None, "floor": None, "ramp": dict(tg.RAMP_DEFAULT)}
                                      if caps.get("auto") else None)
        self.vpd_auto_info: dict | None = None  # für Display/App: Ziel, Phase, wohin die Rampe läuft
        # Lüfterregelung der Bridge (siehe FANREG_*); prev = Grenzen/Stufe vor dem Einschalten (fürs Ausschalten)
        self.fanreg: dict | None = dict(FANREG_DEFAULT) if caps.get("auto") else None
        self.fanreg_prev: dict | None = None
        self.fanreg_tuner = FanTuner()
        self.open_fails = 0  # vergebliche Verbindungsversuche in Folge (Gerät war sichtbar)
        self.down_since: float | None = None  # seit wann nicht verbunden (Selbstheilung)
        self.fanreg_info: dict | None = None
        self.fan_trans: dict | None = None  # laufender Licht-Wechsel, siehe Bridge._light_change_level
        self.fanreg_last: dict | None = None  # letzte Stufen-Änderung {t, from, to, why, ok} für App/Display
        # VPD nicht haltbar: {"kind": "humid"|"dry", "since": Unix-Zeit}, erst nach VPD_ISSUE_S gemeldet
        self.vpd_issue: dict | None = None
        self._vpd_off: tuple[str, float] | None = None
        # Lampe: Zeitschaltung in Ortszeit + zuletzt ans Gerät gesendeter UTC-Start (für Sommer-/Winterzeit)
        self.timer_cfg: dict | None = dict(mh.TIMER_DEFAULT) if caps.get("timer") else None
        self.timer_utc: str | None = None
        self.ramp_cfg: dict[str, int] | None = dict(mh.RAMP_DEFAULT) if caps.get("ramp") else None
        self.ramp_phase: str | None = None  # "rise"/"set" während einer Rampe (fürs Protokoll)
        self.dark_tries = 0  # Versuche, die Lampe in der Dunkelphase zurück auf Zeitschaltung zu stellen
        # Lampen-Wächter: Lampe aus in der Lichtphase / an in der Dunkelphase (z. B. Regler am Gerät verstellt)
        self.lamp_wrong: str | None = None
        self.lamp_wrong_since = 0.0
        self.lamp_fix_at = -1e9
        self.lamp_fix_tries = 0
        self.on_auto: Callable[[], None] | None = None  # Einstellungen speichern

    @property
    def connected(self) -> bool:
        return self.conn is not None and self.conn.connected

    @property
    def fresh(self) -> bool:
        return self.status_at is not None and self._mono() - self.status_at < FRESH_S

    @property
    def product(self) -> str:
        return self.status.product if self.status else self.ident.product

    def _route_own(self, line: str) -> None:
        status = mh.parse_status(line)
        if status is not None and status.dev_id == self.ident.dev_id:
            self.apply(status)

    def on_data(self, data: bytes) -> None:
        for line in self._lines.feed(data):
            if log.isEnabledFor(logging.DEBUG):
                log.debug("%s ← %s", self.ident.model, mh.redact(line))
            self.route(line)

    def apply(self, status: mh.Status) -> None:
        self.status = status
        self.status_at = self._mono()
        self._changed.set()

    def on_disconnect(self) -> None:
        if self.conn is not None:
            log.info("%s: Verbindung getrennt", self.ident.model)
        self.conn = None

    def fail(self) -> None:
        self.next_try = self._mono() + self._backoff + random.uniform(0, 1)
        self._backoff = min(60.0, self._backoff * 2)

    async def open(self, backend: Any) -> bool:
        if self.found is None:
            return False
        self._lines = mh.LineBuffer()
        try:
            self.conn = await backend.connect(self.found, self.on_data, self.on_disconnect)
        except Exception as e:
            log.info("%s: Verbinden fehlgeschlagen (%s: %s)", self.ident.model, type(e).__name__, e)
            self.conn = None
            self.open_fails += 1
            self.fail()
            return False
        self.open_fails = 0
        self._backoff = 2.0
        self.next_try = 0.0
        self.connected_at = self._mono()
        log.info("%s: verbunden (RSSI %s)", self.ident.model, self.rssi)
        return True

    async def close(self) -> None:
        conn, self.conn = self.conn, None
        if conn is not None:
            await conn.close()

    def snapshot(self, clock_skew_s: int | None = None) -> dict:
        kind = self.ident.kind
        st = self.status if self.fresh else None
        state: dict[str, Any] = {
            "online": st is not None,  # Status ist frisch (auch wenn er über das andere Gerät kam)
            "linked": self.connected,  # eigene Verbindung steht → Befehle möglich
            "on": st.on if st else None,
            "level": st.level if st else None,
            "mode": st.mode if st else None,
            "min": mh.LEVEL_MIN[kind],
            "max": mh.LEVEL_MAX,
            "caps": mh.caps(self.ident.model),
            "model": self.ident.model,
            "fw": self.status.firmware if self.status else None,
            "rssi": self.rssi,
            "clock_skew_s": clock_skew_s if st else None,
        }
        if kind == "fan":
            state["auto"] = st.automation if st else None
            state["temp_c"] = st.temp_c if st else None
            state["rh"] = st.rh if st else None
            state["rpm"] = st.rpm if st else None
            state["auto_cfg"] = self.auto_cfg
            state["vpd_min"] = self.vpd_min
            state["vpd_issue"] = self.vpd_issue
            state["vpd_auto"] = self.vpd_auto_info
            if self.fanreg is not None:
                state["fanreg"] = {**self.fanreg, **(self.fanreg_info or {})} if self.fanreg["on"] else {**self.fanreg}
        if self.timer_cfg is not None:
            state["timer_cfg"] = self.timer_cfg
        if self.ramp_cfg is not None:
            state["ramp_cfg"] = self.ramp_cfg
        return {"device_key": self.ident.dev_id, "kind": kind, "name": self.ident.model, "state": state}

    async def _write(self, data: bytes) -> str | None:
        """Schreibt mit Mindestabstand. Rückgabe: Fehlertext oder None."""
        async with self._write_lock:
            gap = WRITE_GAP_S - (self._mono() - self._last_write)
            if gap > 0:
                await asyncio.sleep(gap)
            conn = self.conn
            if conn is None or not conn.connected:
                return "offline"
            try:
                await asyncio.wait_for(conn.write(data), WRITE_TIMEOUT_S)
            except Exception as e:
                return f"write failed ({type(e).__name__})"
            finally:
                self._last_write = self._mono()
        return None

    def check_vpd_issue(self, now: float, light: bool | None = None) -> None:
        """Merkt sich, wenn die VPD-Steuerung ihr Ziel dauerhaft nicht hält (zu feucht) oder es sehr trocken ist."""
        st = self.status if self.fresh else None
        if self.vpd_min is None or st is None or st.temp_c is None or st.rh is None:
            self._vpd_off, self.vpd_issue = None, None
            return
        v = mh.vpd(st.temp_c, st.rh, mh.leaf_offset(light))
        kind = "humid" if v < self.vpd_min - VPD_TOLERANCE else "dry" if v > VPD_DRY else None
        if kind is None:
            self._vpd_off, self.vpd_issue = None, None
            return
        if self._vpd_off is None or self._vpd_off[0] != kind:
            self._vpd_off = (kind, now)
        if now - self._vpd_off[1] >= VPD_ISSUE_S:
            self.vpd_issue = {"kind": kind, "since": int(self._vpd_off[1])}

    async def lamp_level(self, pct: int) -> tuple[bool, str | None]:
        """Nur für Sonnenauf-/-untergang: Lampe dimmen (schaltet die Zeitschaltung ab!) – nur wenn sie AN ist."""
        st = self.status
        if self.ident.kind != "lamp" or st is None or st.on is not True or not self.fresh:
            return False, "lamp not on"
        want = mh.clamp_level("lamp", pct)
        self._changed.clear()
        err = await self._write(mh.cmd_level("lamp", self.product, self.ident.dev_id, want))
        if err:
            return False, err
        deadline = self._mono() + CONFIRM_S
        while not (self.status is not None and self.status.level == want):
            left = deadline - self._mono()
            if left <= 0:
                return False, "no confirmation"
            self._changed.clear()
            try:
                await asyncio.wait_for(self._changed.wait(), left)
            except asyncio.TimeoutError:
                pass
        return True, None

    async def set_time(self, unix_utc: float) -> None:
        err = await self._write(mh.cmd_set_time(self.product, unix_utc))
        self.time_set_at = self._mono()
        log.info("%s: Geräteuhr %s", self.ident.model, f"nicht gestellt ({err})" if err else "gestellt")

    async def command(self, action: str, value: int, params: Any = None) -> tuple[bool, str | None]:
        """Befehl senden und auf die bestätigende Statusmeldung warten."""
        if not self.connected:
            return False, "offline"
        if not mh.caps(self.ident.model).get(action):
            return False, "unsupported"
        kind, dev_id = self.ident.kind, self.ident.dev_id
        auto_cfg: dict[str, int] | None = None
        timer_cfg: dict | None = None
        timer_utc = ""
        if action == "ramp":
            # Nur Einstellung der Bridge; die Rampen fährt ramp_step().
            ramp = mh.check_ramp(params)
            if ramp is None:
                return False, "invalid"
            self.ramp_cfg = ramp
            if self.on_auto:
                self.on_auto()
            return True, None
        if action == "vpd":
            # Nur Einstellung der Bridge; den Lüfter stellt danach vpd_step() über rF-Max nach.
            raw = params.get("vpd_min") if isinstance(params, dict) else None
            vpd = None if raw is None else mh.check_vpd(raw)
            if raw is not None and vpd is None:
                return False, "invalid"
            self.vpd_min, self.vpd_sent_at = vpd, -1e9
            if vpd is not None and self.vpd_auto and self.vpd_auto["on"]:
                # Von Hand gesetzt = Untergrenze; die Automatik hebt nur an, wenn ihre Kurve höher liegt
                self.vpd_auto["floor"] = vpd
                if self.vpd_auto["value"] is not None:
                    self.vpd_min = round(max(vpd, self.vpd_auto["value"]), 2)
                log.info("VPD-Ziel von Hand %.2f → Untergrenze der Automatik (Ziel jetzt %.2f)", vpd, self.vpd_min)
            if self.on_auto:
                self.on_auto()
            return True, None
        if action == "timer":
            timer_cfg = mh.check_timer(params)
            if timer_cfg is None:
                return False, "invalid"
            timer_utc = local_to_utc(timer_cfg["start"])
            data = mh.cmd_timer(self.product, dev_id, timer_utc, timer_cfg["minutes"])
            seen_t = {"n": 0}

            # Die Lampe meldet den Plan nicht zurück: bestätigt, wenn danach eine frische Meldung "Zeitschaltung an" kommt
            def confirmed() -> bool:
                seen_t["n"] += 1
                return seen_t["n"] > 1 and self.status is not None and self.status.mode == "auto"

        elif action == "auto":
            auto_cfg = mh.check_auto(params)
            if auto_cfg is None:
                return False, "invalid"
            data = mh.cmd_automation(self.product, dev_id, auto_cfg)
            seen = {"n": 0}

            # Grenzen kommen nicht zurück: bestätigt, wenn danach eine frische Meldung "Automatik an" zeigt
            def confirmed() -> bool:
                seen["n"] += 1
                st = self.status
                return seen["n"] > 1 and st is not None and st.mode == "auto" and st.automation is True

        elif action == "level":
            want = mh.clamp_level(kind, value)
            data = mh.cmd_level(kind, self.product, dev_id, want)

            def confirmed() -> bool:
                return self.status is not None and self.status.level == want

        elif action == "power":
            want_on = bool(value)
            data = mh.cmd_power(self.product, dev_id, want_on)

            def confirmed() -> bool:
                return self.status is not None and self.status.on is want_on

        else:
            return False, "unsupported"

        self._changed.clear()
        err = await self._write(data)
        if err:
            return False, err
        deadline = self._mono() + CONFIRM_S
        while not confirmed():
            left = deadline - self._mono()
            if left <= 0:
                return False, "no confirmation"
            self._changed.clear()
            try:
                await asyncio.wait_for(self._changed.wait(), left)
            except asyncio.TimeoutError:
                pass
        if auto_cfg is not None:
            self.auto_cfg = auto_cfg
        if timer_cfg is not None:
            self.timer_cfg, self.timer_utc = timer_cfg, timer_utc
        if (auto_cfg is not None or timer_cfg is not None) and self.on_auto:
            self.on_auto()
        return True, None


# ─── Benachrichtigungen (ntfy) ───────────────────────────────────────────


class Notifier:
    """Push-Nachrichten über ntfy (kostenlose App, kein Konto): wer das geheime Thema kennt, liest mit.
    Gesendet werden nur Zeltwerte und Gerätezustände – keine Grow-Daten, keine Zugangsdaten."""

    def __init__(self, topic: str, server: str = "https://ntfy.sh"):
        import httpx

        self.topic = topic
        self._http = httpx.AsyncClient(base_url=server.rstrip("/"), timeout=10.0)

    async def send(self, title: str, text: str, priority: str = "default", tags: str = "") -> bool:
        headers = {"Title": title if title.isascii() else _rfc2047(title), "Priority": priority}
        if tags:
            headers["Tags"] = tags
        try:
            r = await self._http.post(f"/{self.topic}", content=text.encode("utf-8"), headers=headers)
            return r.status_code < 300
        except Exception as e:  # noqa: BLE001
            log.warning("Benachrichtigung nicht gesendet (%s)", type(e).__name__)
            return False

    async def close(self) -> None:
        await self._http.aclose()


def _rfc2047(text: str) -> str:
    """HTTP-Header sind ASCII: Umlaute im Titel als RFC-2047-Wort (versteht ntfy)."""
    import base64

    return "=?UTF-8?B?" + base64.b64encode(text.encode("utf-8")).decode("ascii") + "?="


# ─── Cloud ───────────────────────────────────────────────────────────────


class CloudError(Exception):
    pass


def clean_grow_card(card: Any) -> dict | None:
    """Nur erwartete Felder mit plausiblen Typen übernehmen (Daten kommen aus der Cloud)."""
    if not isinstance(card, dict):
        return None
    num = lambda v: v if isinstance(v, (int, float)) and not isinstance(v, bool) else None  # noqa: E731
    out: dict[str, Any] = {
        "phase": str(card.get("phase") or "")[:20],
        "week": num(card.get("week")),
        "day": num(card.get("day")),
        "unit": str(card.get("unit") or "mS/cm")[:8],
        "phase_start": num(card.get("phase_start")),
        "area_m2": num(card.get("area_m2")),
        "ppf": num(card.get("ppf")),
        "water": None,
        "ec": [],
    }
    w = card.get("water")
    if isinstance(w, dict) and num(w.get("t")) is not None:
        out["water"] = {"t": num(w.get("t")), "ml": num(w.get("ml")), "mode": "reservoir" if w.get("mode") == "reservoir" else "hand",
                        "nutrients": w.get("nutrients") is True, "ec": num(w.get("ec")), "ph": num(w.get("ph"))}
    for p in card.get("ec") or []:
        if isinstance(p, list) and len(p) in (2, 3) and num(p[0]) is not None and num(p[1]) is not None:
            out["ec"].append([p[0], p[1], 1 if len(p) == 3 and p[2] == 1 else 0])  # 3. Feld: 1 = Sollwert
    out["ec"] = out["ec"][-60:]
    return out


class Cloud:
    def __init__(self, url: str, anon_key: str):
        import httpx

        headers = {"apikey": anon_key}
        if anon_key.startswith("eyJ"):  # klassischer anon-JWT; neue sb_publishable-Keys brauchen nur apikey
            headers["Authorization"] = f"Bearer {anon_key}"
        # Vereinzelte Verbindungs-Hänger im WLAN: kurzer Connect-Timeout + automatische Wiederholung
        self._http = httpx.AsyncClient(base_url=url.rstrip("/") + "/rest/v1/rpc/", headers=headers,
                                       timeout=httpx.Timeout(10.0, connect=5.0),
                                       transport=httpx.AsyncHTTPTransport(retries=2))

    async def rpc(self, fn: str, params: dict) -> Any:
        r = await self._http.post(fn, json=params)
        if r.status_code >= 400:
            try:
                msg = r.json().get("message") or r.text
            except Exception:
                msg = r.text
            raise CloudError(str(msg)[:200])
        return r.json()

    async def close(self) -> None:
        await self._http.aclose()


# ─── Bridge ──────────────────────────────────────────────────────────────


class Bridge:
    def __init__(self, cfg: Config, cloud: Any, backend: Any, buffer: Buffer, mono: Callable[[], float] = time.monotonic):
        self.cfg = cfg
        self.cloud = cloud
        self.backend = backend
        self.buffer = buffer
        self._mono = mono
        self.clock = Clock(mono)
        self.agg = Aggregator(self.clock)
        self.links: dict[str, DeviceLink] = {}
        self.acks: list[dict] = []
        self.pause_until = 0.0
        self.fast = False
        self.claimed: bool | None = None
        self.cloud_ok_at: float | None = None
        self.status_file: Path = STATUS_FILE
        self._started = mono()
        self._ble_lock = asyncio.Lock()
        self._local_lock = asyncio.Lock()
        self.notifier: Any = None  # Notifier oder None (aus)
        self.sent_alerts: list[tuple[str, str]] = []  # (Titel, Text) – zum Testen/Nachsehen
        self._alerts: dict[str, dict] = {}
        self.utcnow: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
        self.air_hint: dict | None = None  # Raumluft zu feucht → lüften: {since, ah, vpd, target}
        self._air_since: float | None = None
        self._air_sent = -1e9
        self._next_discovery = 0.0
        self._hint_at = -1e9
        self._ignored: set[str] = set()
        self.grow_card: dict | None = None  # Kurzinfo des Zelt-Grows aus der App (letztes Gießen, EC)
        self._card_warned = False
        self._card_seen_at: float | None = None
        self.outdoor_cfg: dict | None = check_outdoor(self._settings().get("_outdoor"))
        self.outdoor: dict | None = None  # letzte Außenwerte {temp, rh, bat, mv, rssi, t}
        self._outdoor_scanner: Any = None
        self._heal_at = -1e9  # letzter Adapter-Neustart
        self._no_link_since: float | None = None
        self.heal_now = False  # von Hand angefordert (lokale Schnittstelle)
        self._ble_busy = False  # Bridge sucht/verbindet gerade → passives Mitlesen kurz aus (BlueZ: nie parallel)

    @property
    def paused(self) -> bool:
        return self._mono() < self.pause_until

    def route_line(self, line: str) -> None:
        """Statuszeile dem Gerät zuordnen, dessen ID darin steht – egal, über welche Verbindung sie kam."""
        status = mh.parse_status(line)
        if status is None:
            self._log_unreadable(line)
            return
        link = self.links.get(status.dev_id)
        if link is not None:
            link.apply(status)

    def _log_unreadable(self, line: str) -> None:
        """Nicht erkannte Statuszeile fürs Protokoll – nur die STRUKTUR (die Zeilen enthalten WLAN-Name/-Passwort!).
        Feld 0–5 (Kennung, ID, Modell, Firmware, Produkt) im Klartext, alle anderen nur als Typ+Länge. Max. 1×/min."""
        fields = line.strip().split("|")
        if len(fields) < 2:
            return
        now = self._mono()
        if now - getattr(self, "_unreadable_at", -1e9) < 60:
            return
        self._unreadable_at = now

        def shape(v: str) -> str:
            if v == "":
                return "-"
            return ("D" if v.isdigit() else "A") + str(len(v))

        # Feld 8/9 = WLAN-Name/-Passwort → nie im Klartext; sonst nur kurze Felder (Modus, Zahlen) zeigen
        log.info("Unlesbare Statuszeile (%d Felder): %s", len(fields),
                 "|".join(shape(v) if i in (8, 9) or len(v) > 12 else v for i, v in enumerate(fields)))

    def clock_skew(self, link: DeviceLink) -> int | None:
        st = link.status
        if not self.clock.known or st is None or st.device_time is None or link.status_at is None:
            return None
        return int(round(st.device_time - self.clock.wall(link.status_at)))

    # Bluetooth: suchen, verbinden, stumme Verbindungen erneuern, bei Pause freigeben
    async def ble_step(self) -> None:
        if self.paused:
            for link in self.links.values():
                if link.conn is not None:
                    log.info("%s: Pause – Verbindung freigegeben", link.ident.model)
                    await link.close()
                link.down_since = None
            self._no_link_since = None
            return
        now = self._mono()
        for link in self.links.values():
            if link.connected and now - max(link.status_at or 0.0, link.connected_at) > SILENT_S:
                log.info("%s: verbunden, aber stumm – verbinde neu", link.ident.model)
                await link.close()
        await self._keep_clocks()
        why = self._heal_reason(now)
        if why:
            await self._heal(why)
        if now < self._next_discovery and not any(not l.connected and now >= l.next_try for l in self.links.values()):
            return
        self._ble_busy = True
        try:
            await self._outdoor_stop()
            await self._discover_and_connect()
        finally:
            self._ble_busy = False

    def _heal_reason(self, now: float) -> str | None:
        """Muss der Bluetooth-Adapter neu gestartet werden? Rückgabe: Grund oder None."""
        for link in self.links.values():
            link.down_since = None if link.connected else now if link.down_since is None else link.down_since
        if any(l.connected for l in self.links.values()):
            self._no_link_since = None
        elif self._no_link_since is None:
            self._no_link_since = now
        if self.heal_now:
            return "von Hand angefordert"
        if now - self._heal_at < HEAL_GAP_S:
            return None
        if self._no_link_since is not None and now - self._no_link_since >= HEAL_ALL_DOWN_S:
            return "kein Gerät verbunden"
        if self._no_link_since is None and now - self._heal_at < HEAL_ONE_GAP_S:
            return None
        for link in self.links.values():
            if link.down_since is not None and now - link.down_since >= HEAL_ONE_DOWN_S and link.open_fails >= HEAL_FORGET_FAILS:
                return f"{link.ident.model} sichtbar, aber nicht verbindbar"
        return None

    async def _heal(self, why: str) -> None:
        self.heal_now = False
        self._heal_at = self._mono()
        if not hasattr(self.backend, "reset"):
            return
        log.warning("Bluetooth-Selbstheilung: Adapter wird neu gestartet (%s)", why)
        self._ble_busy = True
        try:
            await self._outdoor_stop()
            for link in self.links.values():
                await link.close()
            async with self._ble_lock:
                await self.backend.reset()
            log.info("Bluetooth-Selbstheilung: Adapter läuft wieder")
        except Exception as e:  # noqa: BLE001
            log.warning("Bluetooth-Selbstheilung fehlgeschlagen (%s: %s)", type(e).__name__, e)
        finally:
            self._ble_busy = False
        for link in self.links.values():
            link.next_try, link._backoff, link.open_fails = 0.0, 2.0, 0
        self._next_discovery = 0.0

    async def _discover_and_connect(self) -> None:
        try:
            async with self._ble_lock:
                found = await self.backend.scan(8.0)
        except Exception as e:
            log.warning("Scan fehlgeschlagen (%s: %s)", type(e).__name__, e)
            self._next_discovery = self._mono() + 15
            return
        seen: set[str] = set()
        for f in found:
            ident = mh.parse_name(f.name)
            if ident is None:
                if f.name not in self._ignored:
                    self._ignored.add(f.name)
                    log.info("Unbekanntes Modell wird ignoriert: %s", f.name.rsplit("_", 1)[0])
                continue
            link = self.links.get(ident.dev_id)
            if link is None:
                if len(self.links) >= MAX_DEVICES:
                    continue
                link = self.links[ident.dev_id] = DeviceLink(ident, self._mono, self.route_line)
                self._restore_settings(link)
                link.on_auto = self._save_settings
                log.info("Gerät gefunden: %s (%s)", ident.model, ident.kind)
            link.found, link.rssi = f, f.rssi
            seen.add(ident.dev_id)
        now = self._mono()
        # BlueZ vergisst Geräte ~100 s nach dem Scan → immer direkt nach dem Scan verbinden.
        for link in [l for l in self.links.values() if not l.connected and now >= l.next_try]:
            if link.ident.dev_id not in seen:
                link.fail()  # außer Reichweite oder von Mars Legacy belegt
                continue
            async with self._ble_lock:
                opened = await link.open(self.backend)
            if not opened and link.open_fails % HEAL_FORGET_FAILS == 0 and hasattr(self.backend, "forget"):
                try:
                    await self.backend.forget(link.found)
                    log.info("Bluetooth-Selbstheilung: %s nach %s Fehlversuchen zurückgesetzt", link.ident.model, link.open_fails)
                except Exception as e:  # noqa: BLE001
                    log.info("Bluetooth-Selbstheilung: %s nicht zurückgesetzt (%s: %s)", link.ident.model, type(e).__name__, e)
            if opened and self.clock.known:
                await link.set_time(self.clock.now())
        all_up = bool(self.links) and all(l.connected for l in self.links.values())
        self._next_discovery = self._mono() + (300 if all_up else 15)

    async def _keep_clocks(self) -> None:
        """Geräteuhr nachstellen, wenn sie abweicht (z. B. nach Stromausfall am Gerät)."""
        if not self.clock.known:
            return
        for link in self.links.values():
            if not link.connected or self._mono() - link.time_set_at < CLOCK_RETRY_S:
                continue
            skew = self.clock_skew(link) if link.fresh else None
            never_set = link.time_set_at < 0 and link.fresh
            if never_set or (skew is not None and abs(skew) > CLOCK_TOLERANCE_S):
                await link.set_time(self.clock.now())

    # Einmal pro Minute den Stand festhalten
    async def sample_step(self) -> None:
        sample: dict[str, Any] = {k: None for k in MEAN_KEYS + LAST_KEYS}
        for link in self.links.values():
            st = link.status
            if st is None or not link.fresh:
                continue
            if link.ident.kind == "fan":
                sample["fan_pct"] = st.level if st.on else 0
                sample["fan_rpm"] = st.rpm
                sample["vpd_target"] = link.vpd_min
                # Sensor-Aussetzer (z. B. 100 % rF / −10 °C für eine Meldung) nicht in den Verlauf: sie verzerren das 5-min-Mittel
                if st.temp_c is not None and st.rh is not None and tg.climate_ok(st.temp_c, st.rh):
                    sample["temp_c"], sample["rh"] = st.temp_c, st.rh
            else:
                sample["lamp_pct"], sample["lamp_on"] = st.level, st.on
        out = self.outdoor_view()
        if out:
            sample["out_temp_c"], sample["out_rh"] = out.get("temp"), out.get("rh")
        self.agg.add(self._mono(), sample)

    # ─── Außensensor (passiv) ─────────────────────────────────────────────
    def outdoor_view(self) -> dict | None:
        o = self.outdoor
        if not o or time.time() - o["t"] > OUTDOOR_STALE_S:
            return None
        return {k: o.get(k) for k in ("temp", "rh", "bat", "mv", "rssi")} | {"age_s": int(time.time() - o["t"])}

    def on_adv(self, address: str, service_data: dict, rssi: int | None) -> None:
        cfg = self.outdoor_cfg
        if cfg is None or address.upper() != cfg["mac"]:
            return
        key = bytes.fromhex(cfg["key"]) if cfg.get("key") else None
        vals = parse_adv(service_data, cfg["mac"], key)
        if not vals:
            return
        vals = plausible(vals)
        if not vals:
            return
        first = self.outdoor is None
        self.outdoor = {**(self.outdoor or {}), **vals, "rssi": rssi, "t": time.time()}
        if first:
            log.info("Außensensor liefert Werte (%s)", ", ".join(sorted(vals)))

    async def _outdoor_stop(self) -> None:
        sc, self._outdoor_scanner = self._outdoor_scanner, None
        if sc is not None:
            try:
                await sc.stop()
            except Exception as e:  # noqa: BLE001
                log.debug("Außensensor: Stoppen (%s)", e)

    async def outdoor_step(self) -> None:
        """Passives Mitlesen an, solange ein Außensensor eingetragen ist und die Bridge nicht selbst sucht/verbindet."""
        want = self.outdoor_cfg is not None and not self._ble_busy and hasattr(self.backend, "listen")
        if want and self._outdoor_scanner is None:
            try:
                async with self._ble_lock:
                    self._outdoor_scanner = await self.backend.listen(self.on_adv)
            except Exception as e:  # noqa: BLE001
                log.warning("Außensensor: Mitlesen nicht gestartet (%s: %s)", type(e).__name__, e)
        elif not want and self._outdoor_scanner is not None:
            await self._outdoor_stop()

    def info(self) -> dict:
        return {
            "v": VERSION,
            "outdoor": self.outdoor_view(),
            "alerts": self.alerts_view(),
            "air_hint": self.air_hint,
            "uptime_s": int(self._mono() - self._started),
            "paused": self.paused,
            "buffered": self.buffer.count(),
            "host": platform.node(),
            "ntfy": self.notifier.topic if self.notifier is not None else None,
        }

    async def register(self) -> dict:
        resp = await self.cloud.rpc("bridge_register", {"p_token": self.cfg.token})
        if resp.get("claimed"):
            log.info("Bridge ist gekoppelt.")
        else:
            code = str(resp.get("pair_code", ""))
            log.info("Kopplungscode: %s-%s (15 Minuten gültig, neuer Code mit --pair)", code[:4], code[4:])
        return resp

    async def run_commands(self, commands: list[dict]) -> None:
        last = {(str(c.get("device_key")), str(c.get("action"))): c.get("id") for c in commands}
        for cmd in commands:
            if last[(str(cmd.get("device_key")), str(cmd.get("action")))] != cmd.get("id"):
                self.acks.append({"id": cmd.get("id"), "ok": False, "error": "superseded"})  # neuerer Wert folgt
                continue
            link = self.links.get(str(cmd.get("device_key")))
            if link is None:
                ok, err = False, "unknown device"
            else:
                try:
                    if cmd.get("action") == "fanreg":
                        p = cmd.get("params") if isinstance(cmd.get("params"), dict) else {}
                        ok, err = await self.set_fanreg(link, p)
                    else:
                        ok, err = await link.command(str(cmd.get("action")), int(cmd.get("value") or 0), cmd.get("params"))
                except Exception as e:
                    ok, err = False, f"error ({type(e).__name__})"
            shown = cmd.get("params") if cmd.get("action") in ("auto", "vpd", "timer", "ramp", "fanreg") else cmd.get("value")
            log.info("Befehl %s=%s an %s: %s", cmd.get("action"), json.dumps(shown, separators=(",", ":")),
                     link.ident.model if link else "?", "ok" if ok else err)
            self.acks.append({"id": cmd.get("id"), "ok": ok, "error": err})
            if ok and cmd.get("action") == "vpd":
                await self.vpd_step()  # neues Ziel sofort anwenden

    async def sync_once(self) -> float:
        """Ein Abgleich mit der Datenbank. Rückgabe: Sekunden bis zum nächsten."""
        self.buffer.put(self.agg.flush())
        rows = self.buffer.peek(200)
        acks = self.acks[:50]
        try:
            resp = await self.cloud.rpc(
                "bridge_sync",
                {
                    "p_token": self.cfg.token,
                    "p_states": [l.snapshot(self.clock_skew(l)) for l in self.links.values()],
                    "p_readings": rows,
                    "p_acks": acks,
                    "p_info": self.info(),
                },
            )
        except CloudError as e:
            if "unknown bridge" in str(e):
                self.claimed = False
                await self.register()
                return 5.0
            raise
        self.clock.set_server_now(resp["now"])
        self.cloud_ok_at = self._mono()
        if not resp.get("claimed"):
            self.claimed = False
            if self._mono() - self._hint_at > 600:
                self._hint_at = self._mono()
                log.info("Noch nicht gekoppelt – Code anzeigen mit: bridge.py --pair")
            return SYNC_IDLE_S
        if self.claimed is not True:
            log.info("Mit dem Konto gekoppelt – Abgleich läuft.")
        self.claimed = True
        self.buffer.drop([r["t"] for r in rows])
        del self.acks[: len(acks)]
        pause_s = float(resp.get("pause_s") or 0)
        self.pause_until = self._mono() + pause_s if pause_s > 0 else 0.0
        self.fast = bool(resp.get("fast"))
        commands = resp.get("commands") or []
        if commands:
            await self.run_commands(commands)
            return 0.0  # Quittungen sofort zurückmelden
        return SYNC_FAST_S if self.fast else SYNC_IDLE_S

    async def _loop(self, name: str, step: Callable[[], Any], delay: float) -> None:
        while True:
            try:
                await step()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Fehler in %s", name)
            await asyncio.sleep(delay)

    async def _sync_loop(self) -> None:
        fails = 0
        while True:
            try:
                delay = await self.sync_once()
                fails = 0
            except asyncio.CancelledError:
                raise
            except Exception as e:  # Internet weg o. ä. – Bluetooth läuft weiter, Werte bleiben im Puffer
                fails += 1
                delay = min(60.0, 5.0 * 2 ** min(fails - 1, 4))
                # Einzelner Aussetzer ist normal (WLAN) → nur Debug; ab dem 2. Fehlschlag in Folge warnen
                (log.warning if fails >= 2 else log.debug)(
                    "Abgleich fehlgeschlagen (%s: %s) – neuer Versuch in %.0f s", type(e).__name__, e, delay)
            await asyncio.sleep(delay)

    # ─── Geräte-Einstellungen, die die Geräte nicht zurückmelden (Grenzen, VPD-Ziel, Zeitschaltung) ───
    @property
    def _settings_file(self) -> Path:
        return self.cfg.path.parent / "settings.json"

    def _settings(self) -> dict:
        try:
            data = json.loads(self._settings_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _restore_settings(self, link: DeviceLink) -> None:
        s = self._settings().get(link.ident.dev_id)
        s = s if isinstance(s, dict) else {}
        if link.auto_cfg is not None:
            link.auto_cfg = mh.check_auto(s.get("auto")) or link.auto_cfg
            link.vpd_min = mh.check_vpd(s.get("vpd_min")) if s.get("vpd_min") is not None else None
            va = s.get("vpd_auto")
            if link.vpd_auto is not None and isinstance(va, dict):
                num = lambda v: float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None  # noqa: E731
                value = num(va.get("value"))
                floor = num(va.get("floor"))
                link.vpd_auto = {"on": va.get("on") is True, "value": None if value is None else tg._clamp(value),
                                 "t": num(va.get("t")), "floor": None if floor is None else tg._clamp(floor),
                                 "ramp": tg.clamp_ramp(va.get("ramp"))}
            if link.fanreg is not None:
                link.fanreg = check_fanreg(s.get("fanreg")) or link.fanreg
                prev = s.get("fanreg_prev")
                if isinstance(prev, dict) and mh.check_auto(prev.get("auto")) and isinstance(prev.get("level"), int):
                    link.fanreg_prev = {"auto": mh.check_auto(prev["auto"]), "level": prev["level"]}
                fb = s.get("fanreg_best5")  # 5: neu ab 28.12. (Entfeuchter im Zelt – ältere Messwerte gelten nicht mehr)
                best = {k: v for k, v in fb.items() if k in ("on", "off") and isinstance(v, int) and not isinstance(v, bool)
                        and mh.LEVEL_MIN["fan"] <= v <= mh.LEVEL_MAX} if isinstance(fb, dict) else {}
                learn = check_learn(s.get("fanreg_learn6"))
                if "fanreg_learn6" not in s:  # Nachtwerte bis 29.12. vom Entfeuchter-Takt verfälscht → nur Tagwerte behalten
                    learn = {k: v for k, v in check_learn(s.get("fanreg_learn5")).items() if k.startswith("on")}
                    best.pop("off", None)
                link.fanreg_tuner = FanTuner(learn, best)
        if link.timer_cfg is not None:
            saved = mh.check_timer(s.get("timer"))
            if saved:
                link.timer_cfg = saved
                link.timer_utc = s.get("timer_utc") if isinstance(s.get("timer_utc"), str) else None
            elif link.timer_cfg == mh.TIMER_DEFAULT:
                link.timer_utc = "13:00"  # so hat die Mars-App die Lampe programmiert (14:00 MEZ)
        if link.ramp_cfg is not None:
            link.ramp_cfg = mh.check_ramp(s.get("ramp")) or link.ramp_cfg

    def ntfy_topic(self) -> str | None:
        """Geheimes ntfy-Thema (einmal erzeugt, in settings.json). GB_NTFY=0 schaltet Benachrichtigungen ab."""
        if os.environ.get("GB_NTFY", "1") == "0":
            return None
        s = self._settings()
        topic = (s.get("_ntfy") or {}).get("topic") if isinstance(s.get("_ntfy"), dict) else None
        if not topic:
            topic = "growbuddy-" + secrets.token_hex(10)
            self._ntfy = topic
            self._save_settings()
        self._ntfy = topic
        return topic

    def _save_settings(self) -> None:
        # Bestehende Datei als Basis: Geräte, die (noch) nicht verbunden sind, behalten ihre Einstellungen
        data: dict[str, Any] = self._settings()
        if getattr(self, "_ntfy", None):
            data["_ntfy"] = {"topic": self._ntfy}
        for k, l in self.links.items():
            entry: dict[str, Any] = {}
            if l.auto_cfg is not None:
                entry.update(auto=l.auto_cfg, vpd_min=l.vpd_min)
                if l.vpd_auto is not None:
                    entry.update(vpd_auto=l.vpd_auto)
                if l.fanreg is not None:
                    entry.update(fanreg=l.fanreg, fanreg_prev=l.fanreg_prev, fanreg_learn6=l.fanreg_tuner.learn,
                                 fanreg_best5={k: v for k, v in l.fanreg_tuner.best.items() if k in ("on", "off")})
            if l.timer_cfg is not None:
                entry.update(timer=l.timer_cfg, timer_utc=l.timer_utc)
            if l.ramp_cfg is not None:
                entry.update(ramp=l.ramp_cfg)
            if entry:
                data[k] = entry
        try:
            tmp = self._settings_file.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as f:  # erst sicher auf der Karte, dann tauschen (Stromausfall)
                f.write(json.dumps(data))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self._settings_file)
        except OSError as e:
            log.warning("Geräte-Einstellungen nicht gespeichert (%s)", e)

    async def vpd_step(self) -> None:
        """VPD-Steuerung: rF-Max des Lüfters so nachführen, dass der VPD nicht unter das Ziel fällt."""
        for link in self.links.values():
            st = link.status
            if link.vpd_min is None or link.auto_cfg is None or not link.connected or not link.fresh or st is None:
                continue
            if link.fanreg is not None and link.fanreg["on"]:
                continue  # Lüfterregelung an: sie nutzt das VPD-Ziel selbst, das Gerät läuft dauerhaft
            if st.temp_c is None or st.rh is None or not tg.climate_ok(st.temp_c, st.rh) or st.mode != "auto" or self.paused:
                continue
            lamp = self._lamp_status()
            target = mh.rh_for_vpd(st.temp_c, link.vpd_min, mh.leaf_offset(lamp.on if lamp else None))
            cur = link.auto_cfg
            # Senken (trockener, schützt das VPD-Ziel) sofort; Anheben erst ab 2 % – sonst pendelt rF-Max
            # bei ±0,1 °C alle 5 min zwischen zwei Werten (unnötige Bluetooth-Befehle).
            if target >= cur["rh_max"] and target - cur["rh_max"] < VPD_RAISE_MIN:
                continue
            if self._mono() - link.vpd_sent_at < VPD_MIN_GAP_S:
                continue
            new = {**cur, "rh_max": target, "rh_min": min(cur["rh_min"], target - 2)}
            link.vpd_sent_at = self._mono()
            ok, err = await link.command("auto", 0, new)
            log.info("VPD-Steuerung: %.1f °C, Ziel ≥ %.2f kPa → rF-Max %s → %s: %s",
                     st.temp_c, link.vpd_min, cur["rh_max"], target, "ok" if ok else err)

    def _lamp_status(self) -> mh.Status | None:
        """Lampenzustand für die Klimabewertung; kurze Bluetooth-Aussetzer zählen nicht als Lichtwechsel."""
        return next((l.status for l in self.links.values() if l.ident.kind == "lamp" and l.status is not None
                     and l.status_at is not None and self._mono() - l.status_at < FANREG_LAMP_STALE_S), None)

    def _light_change_level(self, link: DeviceLink, now: float, key: tuple, st: mh.Status, out: dict | None,
                            target: float | None) -> tuple[int, str] | None:
        """Vorausschau beim Licht-Wechsel statt Suche (das Klima ändert sich ohnehin, Messungen wären wertlos).

        Licht aus: Feuchte sofort mit voller Abluft hinaus, bis der Überschuss gegen die Raumluft weg ist oder es zu kühl
        wird. Licht an: gleich auf die beste Tag-Stufe. Danach übernimmt die Suche wieder. None = kein Wechsel.
        """
        from zoneinfo import ZoneInfo

        fr, tuner, tr = link.fanreg, link.fanreg_tuner, link.fan_trans
        lo, hi = fr["min"], fr["max"]
        lamp = next((l for l in self.links.values() if l.ident.kind == "lamp" and l.timer_cfg is not None), None)
        phase = None
        if lamp is not None:
            local = self.utcnow().astimezone(ZoneInfo(TZ_NAME))
            h, m = (int(x) for x in lamp.timer_cfg["start"].split(":"))
            light_min = lamp.timer_cfg["minutes"]
            minute = ((local.hour * 60 + local.minute + local.second / 60) - (h * 60 + m)) % 1440
            phase = light_change(minute, light_min, lamp.ramp_cfg)
            if phase and minute < light_min and key[0] is False:
                phase = None  # Lampe folgt dem Plan nicht
        ah = abs_humidity(st.temp_c, st.rh)
        excess = None
        if out and out.get("temp") is not None and out.get("rh") is not None:
            excess = ah - abs_humidity(out["temp"], out["rh"])
        if tr is not None and (phase is None or phase[0] != tr["kind"]):
            link.fan_trans = None
            log.info("Lüfterregelung: Licht %s – Wechsel fertig: rF höchstens %.0f %%, jetzt %.1f °C %.0f %%, Feuchteüberschuss %s g/m³, Stufe %s",
                     "aus" if tr["kind"] == "dusk" else "an", tr["peak"], st.temp_c, st.rh,
                     "–" if excess is None else f"{excess:.1f}", st.level)
            if phase is None:
                return self._after_light_change(link, now, st.level, target, tr)
            tr = None
        if phase is None:
            return None
        kind, left = phase
        if tr is None:
            tr = link.fan_trans = {"kind": kind, "from": st.level, "sent": None, "peak": st.rh, "vent": False, "done": False}
        tr["left_s"], tr["peak"] = left * 60, max(tr["peak"], st.rh)
        # Suche ruht: alles Alte verwerfen, danach frisch messen
        tuner.prev, tuner.ref, tuner.hold_until, tuner.held, tuner.failed, tuner.fails = None, None, -1e9, False, 0, 0
        tuner.hinted = tuner.hint_block = None
        tuner._moved(now)
        tuner.phase = kind
        if key[0] is not None:
            tuner.light = key[0]
        if kind == "dusk":
            night = fanreg_target(link.vpd_min, False)
            dry = 0.0 if night is None else mh.vpd(st.temp_c, st.rh, mh.leaf_offset(False)) - night
            if tr["vent"] and dry > FANREG_DUSK_DRY:
                tr["vent"], tr["done"], tr["why"] = False, True, "trocken genug"
            elif excess is None or excess < FANREG_DUSK_AH_OK or st.temp_c < FANREG_DUSK_COLD_C:
                if tr["vent"]:
                    tr["done"] = True
                    tr["why"] = "es wird zu kühl" if excess is not None and excess >= FANREG_DUSK_AH_OK else "Feuchte ist raus"
                tr["vent"] = False
            elif excess >= FANREG_DUSK_AH and not tr["done"] and dry <= FANREG_DUSK_DRY / 2:
                tr["vent"] = True
            if tr["vent"]:
                want, why = hi, "Licht geht aus – Feuchte raus"
            elif tr["done"]:
                want, why = self._best_known(link, False, target, tr["from"]), f"Licht aus – {tr['why']}"
            else:
                want, why = st.level, "Licht geht aus – wartet ab"
        else:
            want, why = self._best_known(link, True, target, st.level), "Licht geht an – beste Tag-Stufe"
        want = max(lo, min(hi, want))
        if tr["sent"] == want:
            want = st.level  # schon gestellt; zwischendurch von Hand geändert → so lassen
        return want, why

    @staticmethod
    def _best_known(link: DeviceLink, light: bool, target: float | None, default: int) -> int:
        lo, hi = link.fanreg["min"], link.fanreg["max"]
        mb = link.fanreg_tuner.measured_best(light, lo, hi, target)
        return max(lo, min(hi, mb["level"] if mb else link.fanreg_tuner.best.get(learn_light(light), default)))

    def _after_light_change(self, link: DeviceLink, now: float, level: int, target: float | None, tr: dict) -> tuple[int, str]:
        link.fanreg_tuner.phase = "measure"
        link.fanreg_tuner._moved(now)
        want = self._best_known(link, tr["kind"] == "dawn", target, tr["from"] if tr["kind"] == "dusk" else level)
        return want, "Licht-Wechsel vorbei – misst neu"

    async def fanreg_step(self) -> None:
        """Lüfterregelung: Gerät auf Dauerlauf halten, Stufe in [min, max] nach Klima nachführen."""
        for link in self.links.values():
            fr = link.fanreg
            if fr is None or not fr["on"]:
                link.fanreg_info = None
                continue
            st = link.status
            if not link.connected or not link.fresh or st is None or st.mode != "auto" or self.paused or link.auto_cfg is None:
                continue
            if any(link.auto_cfg[k] != v for k, v in FANREG_ALWAYS.items()):
                ok, err = await link.command("auto", 0, {**link.auto_cfg, **FANREG_ALWAYS})
                log.info("Lüfterregelung: Gerät auf Dauerlauf (rF-Grenze %s–%s %%): %s",
                         FANREG_ALWAYS["rh_min"], FANREG_ALWAYS["rh_max"], "ok" if ok else err)
                continue
            if st.temp_c is None or st.rh is None or not tg.climate_ok(st.temp_c, st.rh) or st.level is None:
                continue
            out = self.outdoor_view()
            now = self._mono()
            lamp = self._lamp_status()
            key = (lamp.on, lamp.level) if lamp else (None, None)
            vpd_now = mh.vpd(st.temp_c, st.rh, mh.leaf_offset(key[0]))
            tuner = link.fanreg_tuner
            tuner.add(now, vpd_now, st.temp_c, key, out)
            target = fanreg_target(link.vpd_min, key[0])
            guess = tuner.measured_best(key[0], fr["min"], fr["max"], target)
            if guess is None:  # noch zu wenig gemessen → grobe Modell-Schätzung
                guess = best_level(st.temp_c, st.rh, out, st.level, fr["min"], fr["max"], target, key[0])
                if guess is not None:
                    guess["src"] = "model"
            trans = self._light_change_level(link, now, key, st, out, target)
            if trans is not None:
                want, why = trans
            else:
                want, why = tuner.decide(now, st.level, fr["min"], fr["max"], target, st.temp_c, out,
                                         guess["level"] if guess is not None and guess["src"] == "measured" else None)
            if tuner.learn_changed:
                tuner.learn_changed = False
                self._save_settings()
            nxt = link.fan_trans["left_s"] if link.fan_trans else max(tuner.hold_until, (now if tuner.changed_at is None else tuner.changed_at) + FANREG_CYCLE_S) - now
            link.fanreg_info = {"reason": why, "phase": tuner.phase, "vpd": round(vpd_now, 2), "score": tuner.cost,
                                "best": guess,
                                "checked_t": None if tuner.checked_at is None else int(time.time() - (now - tuner.checked_at)),
                                "last": link.fanreg_last,
                                "next_s": int(max(0, nxt)) if want == st.level else 0}
            if want == st.level:
                if "misst neu" in why:
                    log.info("Lüfterregelung: %s (innen %.1f °C %.0f %%, Stufe %s)", why, st.temp_c, st.rh, st.level)
                continue
            ok, err = await link.command("level", want)
            if link.fan_trans and ok:
                link.fan_trans["sent"] = want
            link.fanreg_last = {"t": int(time.time()), "from": st.level, "to": want, "why": why, "ok": ok}
            log.info("Lüfterregelung: innen %.1f °C %.0f %% (VPD %.2f, Ziel %s, Bewertung %s), außen %s → Stufe %s → %s (%s): %s",
                     st.temp_c, st.rh, vpd_now, "–" if target is None else f"{target:.2f}" + (" dunkel" if key[0] is False else ""),
                     "–" if tuner.cost is None else f"{tuner.cost:.3f}",
                     "–" if not out else f"{out.get('temp')} °C {out.get('rh')} %", st.level, want, why, "ok" if ok else err)

    async def set_fanreg(self, link: DeviceLink, p: dict) -> tuple[bool, str | None]:
        """Lüfterregelung an/aus bzw. Grenzen ändern. Aus → vorherige Grenzen und Stufe zurück."""
        if link.fanreg is None:
            return False, "unsupported"
        new = check_fanreg(p, link.fanreg)
        if new is None:
            return False, "invalid"
        was_on = link.fanreg["on"]
        if new["on"] and not was_on and link.auto_cfg is not None:
            st = link.status
            link.fanreg_prev = {"auto": dict(link.auto_cfg), "level": st.level if st and st.level else 40}
        if new != link.fanreg:
            old = link.fanreg_tuner
            link.fanreg_tuner = FanTuner(old.learn, old.best)  # neu suchen, Gelerntes bleibt
        link.fanreg, link.fan_trans = new, None
        err = None
        if was_on and not new["on"] and link.fanreg_prev:
            prev = link.fanreg_prev
            ok1, e1 = await link.command("auto", 0, prev["auto"])
            ok2, e2 = await link.command("level", prev["level"])
            err = None if ok1 and ok2 else (e1 or e2)
            link.vpd_sent_at = -1e9  # VPD-Steuerung übernimmt wieder
            link.fanreg_prev = None
        self._save_settings()
        log.info("Lüfterregelung %s (%s–%s %%)%s", "an" if new["on"] else "aus", new["min"], new["max"],
                 f" – Zurückstellen: {err}" if err else "")
        if new["on"]:
            await self.fanreg_step()
        return err is None, err

    async def vpd_auto_step(self, now: float | None = None) -> None:
        """VPD-Ziel nach Phase nachführen (nur wenn Automatik + VPD-Steuerung an). Ohne Phase: letzter Wert bleibt."""
        now = now if now is not None else time.time()
        card = self.grow_card
        kind = tg.phase_kind((card or {}).get("phase"))
        days = tg.days_in_phase(card, now, self._card_seen_at)
        changed = False
        for link in self.links.values():
            va = link.vpd_auto
            if va is None:
                continue
            info: dict[str, Any] = {"on": va["on"], "phase": kind, "ramp": va["ramp"], "target": None, "end": None, "end_t": None,
                                    "floor": va.get("floor"), "curve": None}
            if va["on"] and link.vpd_min is not None:
                cur = va["value"] if va["value"] is not None else link.vpd_min
                t0 = va["t"] if va["t"] is not None else now
                goal = tg.vpd_curve(kind, days, va["ramp"], last=cur)
                if goal is not None:
                    cur = tg.limit_step(cur, t0, goal, now)
                va["value"], va["t"] = cur, now
                floor = va.get("floor")
                eff = max(cur, floor) if floor is not None else cur  # Hand-Wert ist Untergrenze
                new = round(eff, 2)
                if abs(new - link.vpd_min) >= 0.005:
                    log.info("VPD-Automatik (%s, Tag %.1f): Ziel %.2f → %.2f kPa (Kurve %s)", kind, days or 0, link.vpd_min, new,
                             "–" if goal is None else f"{goal:.2f}")
                    link.vpd_min, link.vpd_sent_at = new, -1e9
                    changed = True
                info["target"], info["curve"] = eff, cur
                out = tg.vpd_outlook(kind, days, va["ramp"], now)
                if out:
                    info["end"], info["end_t"] = out
            link.vpd_auto_info = info
        if changed:
            self._save_settings()
            await self.vpd_step()

    async def ramp_step(self, now: datetime | None = None) -> None:
        """Sonnenauf-/-untergang + Wächter der Lampe.

        - Dunkelphase und Lampe im Handbetrieb → sofort Zeitschaltung setzen (Lampe geht aus).
        - Rampe → in kleinen Schritten dimmen (nur wenn die Lampe AN ist; eine aus-Lampe wird nie angefasst).
        - Plateau → Ziel-Helligkeit + Zeitschaltung sicherstellen.
        """
        from zoneinfo import ZoneInfo

        for link in self.links.values():
            if link.ramp_cfg is None or link.timer_cfg is None or link.timer_utc is None:
                continue
            st = link.status
            if not link.connected or not link.fresh or st is None or self.paused:
                continue
            if st.mode == "adc":
                # Drehregler am Gerät (21.12. bestätigt: Zeitschaltung setzen holt die Lampe zurück in den Plan, Stufe
                # inklusive). Nach der Wartefrist zurück auf Zeitschaltung – der Nutzer verstellt ihn meist versehentlich.
                link._odd_mode = None
                await self._lamp_guard(link, "adc")
                continue
            if st.mode not in mh.CONTROL_MODES:
                # Unbekannter Modus (der Codec kennt derzeit nur auto/cmd/adc): nur anzeigen, nichts verstellen
                if getattr(link, "_odd_mode", None) != st.mode:
                    log.warning("Lampe im unbekannten Modus %r (%s %%) – Bridge greift nicht ein", st.mode, st.level)
                    await self.push("Lampe in unbekanntem Modus",
                                    f"Lampe meldet Modus „{st.mode}“ ({st.level} %). Bitte prüfen – der Pi verstellt sie so nicht.",
                                    "high", "bulb")
                link._odd_mode = st.mode
                continue
            link._odd_mode = None
            local = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo(TZ_NAME))
            h, m = (int(x) for x in link.timer_cfg["start"].split(":"))
            minute = ((local.hour * 60 + local.minute + local.second / 60) - (h * 60 + m)) % 1440
            light_min = link.timer_cfg["minutes"]
            in_light = minute < light_min
            if not in_light:
                if link.ramp_phase is not None:
                    log.info("Sonnenuntergang beendet (Lampe %s %%)", st.level)
                    link.ramp_phase = None
                if st.mode != "cmd":
                    link.dark_tries = 0
                    # an trotz Zeitschaltung (Sonnenuntergang ist vorbei) → Zeitschaltung neu setzen
                    await self._lamp_guard(link, "dark_on" if st.on is True and minute - light_min >= 5 else None)
                    continue
                # Ende des Sonnenuntergangs (Lampe gedimmt im Handbetrieb) ist erwartet → still übergeben.
                # Eine ausgehende Lampe bestätigt oft nicht rechtzeitig: Alarm erst, wenn sie nach mehreren Versuchen
                # immer noch im Handbetrieb ist.
                expected = link.ramp_cfg.get("set", 0) > 0 and minute - light_min < 5
                link.dark_tries += 1
                ok, err = await link.command("timer", 0, link.timer_cfg)
                if ok:
                    (log.info if expected else log.warning)("Lampe in der Dunkelphase im Handbetrieb → Zeitschaltung gesetzt: ok")
                    if not expected:
                        await self.push("Lampe in der Dunkelphase an",
                                        "Lampe war im Handbetrieb – Zeitschaltung wurde zurückgesetzt (Lampe geht aus).", "high", "bulb")
                    link.dark_tries = 0
                else:
                    log.warning("Zeitschaltung in der Dunkelphase ohne Bestätigung (%s), Versuch %s", err, link.dark_tries)
                    if link.dark_tries == 3:
                        await self.push("Lampe in der Dunkelphase an",
                                        f"Lampe bleibt im Handbetrieb, Zeitschaltung nicht bestätigt ({err}). Bitte prüfen!",
                                        "urgent", "bulb")
                continue
            link.dark_tries = 0
            if st.on is not True:
                # Lampe aus in der Lichtphase: nicht dimmen (eine aus-Lampe wird nie gedimmt), aber nach einer Wartefrist
                # die Zeitschaltung neu setzen – die schaltet sie dann selbst wieder ein (Nutzerwunsch 2026-12-21:
                # Regler am Gerät wird manchmal versehentlich verstellt).
                await self._lamp_guard(link, "light_off")
                continue
            await self._lamp_guard(link, None)
            want, ramping = mh.ramp_target(minute, light_min, link.ramp_cfg)
            phase = ("rise" if minute < light_min / 2 else "set") if ramping else None
            if phase != link.ramp_phase:
                if phase:
                    log.info("%s beginnt (Lampe %s %% → Ziel %s %%)", "Sonnenaufgang" if phase == "rise" else "Sonnenuntergang",
                             st.level, link.ramp_cfg["level"] if phase == "rise" else "aus")
                elif link.ramp_phase == "rise":
                    log.info("Sonnenaufgang beendet")
                link.ramp_phase = phase
            if ramping:
                if st.level != want:
                    ok, err = await link.lamp_level(want)
                    if not ok:
                        log.warning("Rampe: Dimmen auf %s %% fehlgeschlagen (%s) → Zeitschaltung zurück", want, err)
                        await link.command("timer", 0, link.timer_cfg)
                continue
            if st.level != want or st.mode == "cmd":
                ok, err = (True, None)
                if st.level != want:
                    ok, err = await link.lamp_level(want)
                ok2, err2 = await link.command("timer", 0, link.timer_cfg)
                log.info("Lampe auf %s %% + Zeitschaltung: %s / %s", want, "ok" if ok else err, "ok" if ok2 else err2)

    async def _lamp_guard(self, link: DeviceLink, wrong: str | None) -> None:
        """Lampe stimmt nicht mit der Zeitschaltung überein (aus in der Lichtphase, an in der Dunkelphase):
        erst nach LAMP_GUARD_WAIT_S eingreifen (Gerät schaltet zum Phasenwechsel selbst, Nutzer hantiert kurz),
        dann Zeitschaltung neu setzen; höchstens alle LAMP_GUARD_GAP_S, Meldung beim 1. und (dringend) 3. Versuch."""
        now = self._mono()
        if wrong != link.lamp_wrong:
            if wrong is None and link.lamp_fix_tries:
                log.info("Lampe läuft wieder nach Zeitschaltung")
            link.lamp_wrong, link.lamp_wrong_since, link.lamp_fix_tries = wrong, now, 0
            return
        if wrong is None or now - link.lamp_wrong_since < LAMP_GUARD_WAIT_S or now - link.lamp_fix_at < LAMP_GUARD_GAP_S:
            return
        link.lamp_fix_at = now
        link.lamp_fix_tries += 1
        what, state = {"light_off": ("aus in der Lichtphase", "aus"), "dark_on": ("an in der Dunkelphase", "an"),
                       "adc": ("am Drehregler verstellt", "am Drehregler")}[wrong]
        was = link.status.level if link.status else None  # vor dem Befehl (danach meldet die Lampe schon den Plan)
        ok, err = await link.command("timer", 0, link.timer_cfg)
        log.warning("Lampe %s (Modus %s) → Zeitschaltung neu gesetzt (Versuch %s): %s",
                    what, link.status.mode if link.status else "?", link.lamp_fix_tries, "ok" if ok else err)
        mins = int(LAMP_GUARD_WAIT_S // 60)
        if link.lamp_fix_tries == 1:
            await self.push(f"Lampe {what}",
                            f"Lampe war über {mins} min {state}"
                            + (f" ({was} %)" if wrong == "adc" and was is not None else " (Regler verstellt?)")
                            + " – Zeitschaltung neu gesetzt.",
                            "high", "bulb")
        elif link.lamp_fix_tries == 3:
            await self.push(f"Lampe {what}", f"Lampe bleibt {state}, obwohl die Zeitschaltung neu gesetzt wurde. Bitte prüfen!",
                            "urgent", "bulb")

    # ─── Alarme ──
    async def push(self, title: str, text: str, priority: str = "default", tags: str = "") -> None:
        self.sent_alerts = (self.sent_alerts + [(title, text)])[-50:]
        log.info("Benachrichtigung: %s – %s", title, text)
        if self.notifier is not None:
            await self.notifier.send(title, text, priority, tags)

    async def alert_step(self) -> None:
        """Zustände prüfen; Alarm, wenn ein Problem lange genug anhält, Entwarnung, wenn es weg ist."""
        now = self._mono()
        active: dict[str, tuple[float, str, str, str]] = {}  # key → (Mindestdauer, Titel, Text, Priorität)
        for link in self.links.values():
            name = "Lampe" if link.ident.kind == "lamp" else "Abluft"
            if not link.fresh:
                if self.paused:
                    continue  # Bluetooth bewusst freigegeben (z. B. für die Mars-App)
                active[f"offline:{link.ident.dev_id}"] =(ALERT_OFFLINE_S, f"{name} nicht erreichbar",
                                                         f"{name} meldet sich seit über 10 min nicht per Bluetooth.", "high")
                continue
            st = link.status
            if link.ident.kind == "fan" and st is not None and st.temp_c is not None:
                if st.temp_c >= ALERT_HOT_C:
                    active["hot"] = (ALERT_CLIMATE_S, "Zelt zu heiß", f"{st.temp_c:.1f} °C im Zelt (ab {ALERT_HOT_C:.0f} °C).", "high")
                elif st.temp_c <= ALERT_COLD_C:
                    active["cold"] = (ALERT_CLIMATE_S, "Zelt zu kalt", f"{st.temp_c:.1f} °C im Zelt (unter {ALERT_COLD_C:.0f} °C).", "high")
            # „VPD nicht haltbar“ bewusst ohne Push (Nutzerwunsch) – nur Hinweis in App/Display
        for key, (min_s, title, text, prio) in active.items():
            a = self._alerts.setdefault(key, {"since": now, "sent": None})
            a["title"], a["text"] = title, text  # aktuell halten (Display zeigt gemeldete Alarme)
            due = now - a["since"] >= min_s and (a["sent"] is None or now - a["sent"] >= ALERT_REPEAT_S)
            if due:
                a["sent"] = now
                await self.push(title, text, prio, "warning")
        for key in [k for k in self._alerts if k not in active]:
            a = self._alerts.pop(key)
            if a["sent"] is not None:
                await self.push("Wieder in Ordnung", ALERT_RESOLVED.get(key.split(":")[0], "Problem behoben."), "low", "white_check_mark")

    async def air_step(self) -> None:
        """Lüftungshinweis: VPD lange deutlich unter Ziel, obwohl nur die feuchte Raumluft schuld ist (Display + Push)."""
        now = self._mono()
        fan = next((l for l in self.links.values() if l.ident.kind == "fan" and l.fresh and l.status), None)
        lamp = self._lamp_status()
        out = self.outdoor_view() or {}
        st = fan.status if fan else None
        target = fanreg_target(fan.vpd_min, lamp.on if lamp else None) if fan else None
        if (target is None or st is None or st.temp_c is None or st.rh is None or not tg.climate_ok(st.temp_c, st.rh)
                or out.get("temp") is None or out.get("rh") is None):
            return  # kurz keine Werte → Hinweis unverändert lassen
        ah, v = abs_humidity(out["temp"], out["rh"]), mh.vpd(st.temp_c, st.rh, mh.leaf_offset(lamp.on if lamp else None))
        limit = AIR_HINT_AH if self._air_since is None else AIR_HINT_AH_OK
        if ah < limit or v > target - (AIR_HINT_SHORT if self._air_since is None else VPD_TOLERANCE):
            self._air_since, self.air_hint = None, None
            return
        if self._air_since is None:
            self._air_since = now
        if now - self._air_since < AIR_HINT_WAIT_S:
            return
        self.air_hint = {"since": int(time.time() - (now - self._air_since)), "ah": round(ah, 1), "vpd": round(v, 2), "target": target}
        if now - self._air_sent >= AIR_HINT_REPEAT_S:
            self._air_sent = now
            hour = time.localtime().tm_hour
            quiet = hour >= AIR_HINT_QUIET[0] or hour < AIR_HINT_QUIET[1]
            await self.push("Raumluft zu feucht – bitte lüften",
                            f"Raum {out['rh']:.0f} % bei {out['temp']:.1f} °C, Zelt {st.rh:.0f} % (VPD {v:.2f}, Ziel {target:.2f}). "
                            "Mehr Lüfter hilft kaum – Fenster öffnen oder Abluft nach draußen leiten.",
                            "low" if quiet else "default", "droplet")

    def alerts_view(self) -> list[dict]:
        """Anhaltende Probleme fürs Display – dieselben, die auch als Push gemeldet wurden."""
        out = [{"title": a["title"], "text": a["text"]} for a in self._alerts.values() if a["sent"] is not None]
        what = {"light_off": "Lampe aus in der Lichtphase", "dark_on": "Lampe an in der Dunkelphase", "adc": "Lampe am Drehregler verstellt"}
        out += [{"title": what[l.lamp_wrong], "text": "Zeitschaltung wird neu gesetzt."}
                for l in self.links.values() if l.lamp_wrong and l.lamp_fix_tries]
        return out

    def _watchdog(self) -> None:
        """systemd-Wächter: hängt die Bridge, startet systemd sie neu (danach setzt ramp_step die Lampe zurück)."""
        addr = os.environ.get("NOTIFY_SOCKET")
        if not addr:
            return
        import socket

        if addr.startswith("@"):
            addr = "\0" + addr[1:]
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
                s.sendto(b"WATCHDOG=1", addr)
        except OSError:
            pass

    async def timer_step(self) -> None:
        """Sommer-/Winterzeit: Zeitschaltung neu senden, wenn sich der UTC-Start der Ortszeit verschoben hat."""
        for link in self.links.values():
            if link.timer_cfg is None or link.timer_utc is None or not link.connected or self.paused:
                continue
            if local_to_utc(link.timer_cfg["start"]) == link.timer_utc:
                continue
            ok, err = await link.command("timer", 0, link.timer_cfg)
            log.info("Zeitumstellung: Lampen-Zeitschaltung %s neu gesetzt: %s", link.timer_cfg["start"], "ok" if ok else err)

    async def grow_card_step(self) -> None:
        """Grow-Kurzinfo aus der App holen (nur fürs Display; keine Fotos/Notizen)."""
        if self.claimed is not True:
            return
        try:
            card = await self.cloud.rpc("bridge_grow_card", {"p_token": self.cfg.token})
        except CloudError as e:
            if not self._card_warned:  # z. B. SQL-Block v1.7.3 noch nicht eingespielt
                log.info("Grow-Info nicht verfügbar (%s)", e)
                self._card_warned = True
            return
        except Exception as e:  # noqa: BLE001 – Netz-Aussetzer: letzte Info bleibt, in 2 min neuer Versuch
            log.debug("Grow-Info: %s", type(e).__name__)
            return
        card = clean_grow_card(card)
        if card != self.grow_card:
            self._card_seen_at = time.time()
        self.grow_card = card

    def local_status(self) -> dict:
        return {
            "t": time.time(),
            "claimed": self.claimed,
            "paused": self.paused,
            "cloud_age_s": None if self.cloud_ok_at is None else int(self._mono() - self.cloud_ok_at),
            "ntfy": self.notifier.topic if self.notifier is not None else None,
            "grow": self.grow_card,
            "outdoor": self.outdoor_view(),
            "alerts": self.alerts_view(),
            "air_hint": self.air_hint,
            "devices":[l.snapshot(self.clock_skew(l)) for l in self.links.values()],
        }

    async def status_step(self) -> None:
        """Status atomar in eine Datei schreiben (Display-Dienst liest sie)."""
        self._watchdog()
        lamp = self._lamp_status()
        for link in self.links.values():
            link.check_vpd_issue(time.time(), lamp.on if lamp else None)
        if not self.status_file.parent.is_dir():
            return
        tmp = self.status_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.local_status()), encoding="utf-8")
        os.chmod(tmp, 0o644)
        os.replace(tmp, self.status_file)

    async def local_command(self, req: dict) -> dict:
        """Befehl vom Zelt-Display (lokal): gleiche Freigaben/Prüfungen wie Befehle aus der App."""
        action = str(req.get("action", ""))
        if action == "ble_reset":  # Bluetooth-Adapter neu starten (nächster Durchlauf der Bluetooth-Schleife)
            self.heal_now = True
            return {"ok": True, "error": None}
        if action == "outdoor":
            # Außensensor eintragen {mac, key?} oder mit {mac: null} entfernen. Bind Key wird nie protokolliert.
            p = req.get("params") if isinstance(req.get("params"), dict) else {}
            if p.get("mac") is None:
                self.outdoor_cfg, self.outdoor = None, None
            else:
                cfg = check_outdoor(p)
                if cfg is None:
                    return {"ok": False, "error": "invalid"}
                self.outdoor_cfg, self.outdoor = cfg, None
            data = self._settings()
            if self.outdoor_cfg is None:
                data.pop("_outdoor", None)
            else:
                data["_outdoor"] = self.outdoor_cfg
            try:
                tmp = self._settings_file.with_suffix(".tmp")
                tmp.write_text(json.dumps(data), encoding="utf-8")
                os.replace(tmp, self._settings_file)
            except OSError as e:
                return {"ok": False, "error": f"save ({e})"}
            await self._outdoor_stop()  # mit neuer Einstellung neu starten
            log.info("Außensensor %s%s", "entfernt" if self.outdoor_cfg is None else self.outdoor_cfg["mac"],
                     "" if not self.outdoor_cfg else (" mit Bind Key" if self.outdoor_cfg.get("key") else " ohne Schlüssel"))
            return {"ok": True, "error": None}
        if action == "ntfy_test":
            await self.push("GrowBuddy-Test", "Benachrichtigungen vom Zelt kommen an. ✓", "default", "seedling")
            return {"ok": self.notifier is not None, "error": None if self.notifier else "ntfy aus"}
        link = self.links.get(str(req.get("device_key", "")))
        if link is None:
            return {"ok": False, "error": "unknown device"}
        if self.paused:
            return {"ok": False, "error": "paused"}
        if action == "vpd_auto":
            p = req.get("params") if isinstance(req.get("params"), dict) else {}
            if link.vpd_auto is None or not isinstance(p.get("on"), bool):
                return {"ok": False, "error": "invalid"}
            if p["on"] != link.vpd_auto["on"]:
                # Start beim aktuellen Ziel; das aktuelle Ziel gilt als Untergrenze (Automatik hebt nur an)
                link.vpd_auto.update(on=p["on"], value=None, t=None, floor=link.vpd_min if p["on"] else None)
            if "ramp" in p:
                link.vpd_auto["ramp"] = tg.clamp_ramp({**link.vpd_auto["ramp"], **(p["ramp"] if isinstance(p["ramp"], dict) else {})})
            if "floor" in p:  # Untergrenze setzen oder mit null löschen (dann gilt nur die Kurve)
                f = p["floor"]
                link.vpd_auto["floor"] = None if f is None else mh.check_vpd(f)
            self._save_settings()
            log.info("Display: VPD-Automatik %s, Rampen %s", "an" if p["on"] else "aus", link.vpd_auto["ramp"])
            await self.vpd_auto_step()
            return {"ok": True, "error": None}
        if action == "fanreg":
            p = req.get("params") if isinstance(req.get("params"), dict) else {}
            async with self._local_lock:
                ok, err = await self.set_fanreg(link, p)
            return {"ok": ok, "error": err}
        if action not in ("level", "auto", "vpd", "timer", "ramp"):
            return {"ok": False, "error": "unsupported"}
        try:
            value = int(req.get("value") or 0)
        except (TypeError, ValueError):
            return {"ok": False, "error": "invalid"}
        async with self._local_lock:
            ok, err = await link.command(action, value, req.get("params"))
        log.info("Display-Befehl %s an %s: %s", action, link.ident.model, "ok" if ok else err)
        if ok and action == "vpd":
            await self.vpd_step()
        return {"ok": ok, "error": err}

    async def _serve_local(self) -> None:
        """Steuer-Schnittstelle nur für diesen Rechner (127.0.0.1): eine JSON-Zeile rein, eine raus."""

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                line = await asyncio.wait_for(reader.readline(), 5)
                req = json.loads(line or b"{}")
                resp = await self.local_command(req if isinstance(req, dict) else {})
            except Exception as e:  # noqa: BLE001
                resp = {"ok": False, "error": type(e).__name__}
            try:
                writer.write((json.dumps(resp) + "\n").encode())
                await writer.drain()
            finally:
                writer.close()

        server = await asyncio.start_server(handle, "127.0.0.1", LOCAL_PORT)
        async with server:
            await server.serve_forever()

    async def run(self) -> None:
        await asyncio.gather(
            self._serve_local(),
            self._loop("Bluetooth", self.ble_step, 2.0),
            self._loop("Status", self.status_step, 2.0),
            self._loop("VPD", self.vpd_step, VPD_STEP_S),
            self._loop("Lüfterregelung", self.fanreg_step, FANREG_STEP_S),
            self._loop("Lampe", self.ramp_step, RAMP_STEP_S),
            self._loop("Alarme", self.alert_step, 60.0),
            self._loop("Lüftungshinweis", self.air_step, 60.0),
            self._loop("Zeitschaltung", self.timer_step, 600.0),
            self._loop("Messwerte", self.sample_step, SAMPLE_S),
            self._loop("Grow-Info", self.grow_card_step, GROW_CARD_S),
            self._loop("VPD-Automatik", self.vpd_auto_step, VPD_AUTO_S),
            self._loop("Außensensor", self.outdoor_step, OUTDOOR_STEP_S),
            self._sync_loop(),
        )

    async def shutdown(self) -> None:
        await self._outdoor_stop()
        for link in self.links.values():
            await link.close()


# ─── Kommandozeile ───────────────────────────────────────────────────────


async def serve(cfg: Config) -> int:
    cloud = Cloud(cfg.supabase_url, cfg.anon_key)
    bridge = Bridge(cfg, cloud, BleakBackend(), Buffer(cfg.path.parent / "queue.db"))
    topic = bridge.ntfy_topic()
    if topic:
        bridge.notifier = Notifier(topic)
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, task.cancel)
    log.info("GrowBuddy-Bridge v%s gestartet", VERSION)
    try:
        await bridge.run()
    except asyncio.CancelledError:
        pass
    finally:
        await bridge.shutdown()  # Geräte sofort freigeben
        await cloud.close()
        if bridge.notifier is not None:
            await bridge.notifier.close()
    return 0


async def pair(cfg: Config) -> int:
    cloud = Cloud(cfg.supabase_url, cfg.anon_key)
    try:
        resp = await cloud.rpc("bridge_register", {"p_token": cfg.token})
    finally:
        await cloud.close()
    if resp.get("claimed"):
        print("Bridge ist bereits gekoppelt.")
    else:
        code = str(resp["pair_code"])
        print(f"Kopplungscode: {code[:4]}-{code[4:]}   (15 Minuten gültig)")
        print("In GrowBuddy: Tools → Geräte → Code eingeben.")
    return 0


async def probe(seconds: int) -> int:
    """Diagnose ohne Schreiben. Zeigt Statuszeilen nur geschwärzt (sie enthalten WLAN-Zugangsdaten)."""
    from bleak import BleakClient, BleakScanner

    print("Suche 15 s nach Geräten (MZ_…). Mars Legacy muss geschlossen sein.")
    found = await BleakScanner.discover(timeout=15, return_adv=True)
    devs = [(d, a) for d, a in found.values() if (a.local_name or d.name or "").startswith(mh.NAME_PREFIX)]
    if not devs:
        print("Kein Gerät gefunden.")
        return 1
    for dev, adv in devs:
        name = adv.local_name or dev.name or ""
        ident = mh.parse_name(name)
        print(f"\n== {name}  RSSI {adv.rssi} dBm  →  {ident.kind if ident else 'unbekanntes Modell'}")
        try:
            async with BleakClient(dev, timeout=20) as client:
                for service in client.services:
                    for ch in service.characteristics:
                        print(f"   {service.uuid}  {ch.uuid}  {','.join(ch.properties)}")
                start = time.monotonic()
                lines = mh.LineBuffer()

                def on_data(_ch: Any, data: bytearray) -> None:
                    for line in lines.feed(bytes(data)):
                        print(f"   {time.monotonic() - start:6.1f} s  {mh.redact(line)}")

                await client.start_notify(mh.NOTIFY_UUID, on_data)
                print(f"   höre {seconds} s mit …")
                await asyncio.sleep(seconds)
        except Exception as e:
            print(f"   Fehler: {type(e).__name__}: {e}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="GrowBuddy-Bridge")
    ap.add_argument("--pair", action="store_true", help="neuen Kopplungscode anzeigen")
    ap.add_argument("--probe", nargs="?", type=int, const=30, metavar="SEKUNDEN", help="Geräte suchen und mitlesen")
    ap.add_argument("--debug", action="store_true", help="jede Statusmeldung (geschwärzt) protokollieren")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO, format="%(levelname)s %(message)s")
    for noisy in ("httpx", "httpcore", "bleak", "dbus_fast"):
        logging.getLogger(noisy).setLevel(logging.WARNING)  # bleak würde im Debug-Modus rohe Meldungen zeigen
    if args.probe is not None:
        return asyncio.run(probe(args.probe))
    cfg = Config.load(STATE_DIR / "config.json")
    if not cfg.supabase_url or not cfg.anon_key:
        print(f"Konfiguration unvollständig: {cfg.path} (install.sh mit --url und --anon-key ausführen)")
        return 2
    if args.pair:
        return asyncio.run(pair(cfg))
    return asyncio.run(serve(cfg))


if __name__ == "__main__":
    raise SystemExit(main())
