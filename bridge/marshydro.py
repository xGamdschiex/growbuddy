"""Mars-Hydro-BLE-Protokoll der Altgeräte („Mars Legacy"-App) – reiner Codec, ohne Bluetooth.

Belegt durch Mitschnitt der Original-App und Gegenprobe vom Raspberry Pi (FC-E 4000 + iFresh DF100-M):

- GATT: ein Service, Schreiben mit Response, Statusmeldungen als Notification. Kein Pairing.
- Werbename `MZ_<Modell>_<Produktcode>_<12-Hex-ID>`.
- Befehle sind ASCII: `<Befehl>|<Flag>|<Produktcode>|<ID>|<Wert…>`.
- Statusmeldung alle ~3 s, eine Zeile mit `|`-Feldern, endet mit Zeilenumbruch:
    0|<ID>||<Modell>|<Firmware>|<Produkt>|1|1|<WLAN-Name>|<WLAN-Passwort>|-1|<auto|cmd>|<an>|<Stufe>|?|?|<Gerätezeit UTC>|?|…
  Lüfter zusätzlich: …|<Automatik "1,0">|<°C>|<% rF>|<U/min>|…

ACHTUNG: Die Geräte senden WLAN-Name und WLAN-Passwort im Klartext mit. Diese Felder werden
hier nie ausgewertet, nie gespeichert und in Protokollausgaben geschwärzt (siehe redact()).

Nebenwirkungen, die der Mitschnitt gezeigt hat:
- Lüfterstufe (Befehl 2): Automatik bleibt an → freigegeben.
- Lüfter an/aus (Befehl 1): schaltet die Automatik ab → gesperrt.
- Lampe dimmen (Befehl 2): schaltet die Zeitschaltung ab (Modus "cmd") → gesperrt, bis die Bridge
  die Zeitschaltung direkt danach wieder setzen kann.
- Lüfter-Automatik (Befehl 55): `55|0|<Produkt>|<ID>|1|<Tmin°F>,<Tmax°F>|<rF min>,<rF max>|0`.
  Getestet 2026-11-14: rF-Max 60→70 stoppt den laufenden Lüfter sofort, zurück auf 60 → läuft ab 61 %
  wieder (Hysterese ±1). Modus bleibt "auto". Das Gerät meldet die Grenzen NICHT zurück → die Bridge
  merkt sich den zuletzt gesetzten Stand. Werkseinstellung der Original-App: −18…38 °C, 40…60 % rF.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

SERVICE_UUID = "83677baa-3eb8-4866-b6b6-96e5ed5cc48d"
WRITE_UUID = "f5d2b3fe-e6b5-49b5-aa5f-a00bb4156d1d"
NOTIFY_UUID = "6f588463-f8f1-44f8-bdae-a1272a1b0f6e"

NAME_PREFIX = "MZ_"
LEVEL_MIN = {"lamp": 10, "fan": 25}
LEVEL_MAX = 100

# Bekannte Modelle. Unbekannte werden ignoriert statt geraten.
MODELS: dict[str, str] = {"MARS": "lamp", "MZF002": "fan"}

# Modell → Aktionen, die am echten Gerät ohne schädliche Nebenwirkung bestätigt sind.
VERIFIED: dict[str, frozenset[str]] = {"MZF002": frozenset({"level", "auto", "vpd"}), "MARS": frozenset({"timer", "ramp"})}

# Sonnenauf-/-untergang (macht die Bridge): Dauer je 0–120 min (0 = aus), Ziel-Helligkeit 10–100 %.
# Dimmen (Befehl 2) schaltet die Zeitschaltung ab → die Bridge setzt sie nach jeder Rampe wieder (Befehl 60).
RAMP_DEFAULT = {"rise": 0, "set": 0, "level": 36}

# Lüfter-Automatik: erlaubte Bereiche und Ausgangswerte. T-Max 45 °C (113 °F) nimmt das Gerät an (2026-11-14);
# die Original-App bot nur bis 38 °C an.
AUTO_DEFAULT = {"t_min": -18, "t_max": 38, "rh_min": 40, "rh_max": 60}
AUTO_T_RANGE = (-18, 45)
AUTO_RH_RANGE = (20, 95)

# VPD-Steuerung (macht die Bridge): Ziel-VPD-Minimum → rF-Max wird laufend aus der Temperatur berechnet
VPD_RANGE = (0.4, 1.6)
VPD_RH_RANGE = (40, 90)

# Lampen-Zeitschaltung (Befehl 60): Start in UTC + Dauer in Minuten. Die Lampe meldet sie nicht zurück.
# Ausgangswert laut Nutzer: 14:00–10:00 Ortszeit (= 13:00 UTC im Winter, 1200 min).
TIMER_DEFAULT = {"start": "14:00", "minutes": 1200}
_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

_NAME_RE = re.compile(r"^MZ_([A-Za-z0-9]+)_(\d+)_([0-9A-Fa-f]{12})$")
_ID_RE = re.compile(r"^[0-9A-F]{12}$")
# "adc": meldet die Lampe nach einem Stromausfall (2026-12-02 beobachtet, Bedeutung unbekannt) –
# wird nur gelesen; die Bridge schickt in diesem Modus keine Befehle (siehe ramp_step).
_MODES = ("auto", "cmd", "adc")
CONTROL_MODES = ("auto", "cmd")  # nur in diesen Modi greift die Bridge ein


@dataclass(frozen=True)
class Ident:
    """Aus dem Werbenamen, z. B. MZ_MZF002_32527_<ID>."""

    name: str
    model: str
    product: str
    dev_id: str
    kind: str  # "lamp" | "fan"


@dataclass(frozen=True)
class Status:
    dev_id: str
    model: str
    firmware: str
    product: str
    mode: str  # "auto" = Zeitschaltung/Automatik aktiv, "cmd" = von Hand
    on: bool  # Lampe: an. Lüfter: läuft gerade.
    level: int
    device_time: int | None  # Unix UTC
    automation: bool | None = None  # nur Lüfter
    temp_c: float | None = None
    rh: float | None = None
    rpm: int | None = None


def parse_name(name: str | None) -> Ident | None:
    m = _NAME_RE.match((name or "").strip())
    if not m:
        return None
    model = m.group(1).upper()
    kind = MODELS.get(model)
    if kind is None:
        return None
    return Ident(name=m.group(0), model=model, product=m.group(2), dev_id=m.group(3).upper(), kind=kind)


def caps(model: str) -> dict[str, bool]:
    """Was die App für dieses Modell anbieten darf."""
    ok = VERIFIED.get(model.upper(), frozenset())
    return {"power": "power" in ok, "level": "level" in ok, "auto": "auto" in ok, "vpd": "vpd" in ok,
            "timer": "timer" in ok, "ramp": "ramp" in ok,
            # Lüfterregelung der Bridge nutzt nur Stufe + Automatik-Grenzen (beide am Gerät bestätigt)
            "fanreg": "level" in ok and "auto" in ok}


def check_ramp(cfg: object) -> dict[str, int] | None:
    if not isinstance(cfg, dict):
        return None
    try:
        out = {k: int(cfg[k]) for k in ("rise", "set", "level")}
    except (KeyError, TypeError, ValueError):
        return None
    if not (0 <= out["rise"] <= 120 and 0 <= out["set"] <= 120 and LEVEL_MIN["lamp"] <= out["level"] <= LEVEL_MAX):
        return None
    return out


def ramp_target(minute: float, light_min: int, cfg: dict[str, int]) -> tuple[int, bool]:
    """Soll-Helligkeit `minute` Minuten nach Lichtbeginn. Rückgabe: (Prozent, in einer Rampe?)."""
    lo, hi = LEVEL_MIN["lamp"], cfg["level"]
    if light_min >= 1440 or hi <= lo:
        return hi, False
    rise, sset = min(cfg["rise"], light_min // 2), min(cfg["set"], light_min // 2)
    if rise and minute < rise:
        return round(lo + (hi - lo) * minute / rise), True
    if sset and minute >= light_min - sset:
        return max(lo, round(lo + (hi - lo) * (light_min - minute) / sset)), True
    return hi, False


def check_timer(cfg: object) -> dict | None:
    """Zeitschaltung prüfen: Start "HH:MM" (Ortszeit), Lichtdauer 1–24 h in 15-min-Schritten."""
    if not isinstance(cfg, dict) or not isinstance(cfg.get("start"), str) or not _HHMM_RE.match(cfg["start"]):
        return None
    try:
        minutes = int(cfg["minutes"])
    except (KeyError, TypeError, ValueError):
        return None
    if not 60 <= minutes <= 1440 or minutes % 15:
        return None
    return {"start": cfg["start"], "minutes": minutes}


def cmd_timer(product: str, dev_id: str, start_utc: str, minutes: int) -> bytes:
    """Lampen-Zeitschaltung setzen – Format wie die Original-App (Start in UTC)."""
    return f"60|0|{product}|{dev_id}|1|{start_utc},{minutes}|0".encode("ascii")


def check_vpd(v: object) -> float | None:
    try:
        x = round(float(v), 2)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return x if VPD_RANGE[0] <= x <= VPD_RANGE[1] else None


def _svp(t: float) -> float:
    return 0.6108 * 2.718281828459045 ** (17.27 * t / (t + 237.3))


LEAF_DAY, LEAF_NIGHT = -2.0, -0.5  # Blatt gegen Luft in °C; im Dunkeln kaum Verdunstung → fast Lufttemperatur (Annahme)


def leaf_offset(light: bool | None) -> float:
    """Wie roomVPD in der App: ohne Lampen-Info gilt der Tag-Wert."""
    return LEAF_NIGHT if light is False else LEAF_DAY


def vpd(temp_c: float, rh: float, leaf_offset: float = LEAF_DAY) -> float:
    """Wie calcVPD in der App (Blatt 2 °C kühler als Luft, nachts siehe leaf_offset)."""
    return _svp(temp_c + leaf_offset) - _svp(temp_c) * rh / 100


def rh_for_vpd(temp_c: float, vpd_min: float, leaf_offset: float = LEAF_DAY) -> int:
    """Höchste rF, bei der der VPD (Blatt 2 °C kühler, wie in der App) noch ≥ vpd_min ist."""
    rh = (_svp(temp_c + leaf_offset) - vpd_min) / _svp(temp_c) * 100
    return max(VPD_RH_RANGE[0], min(VPD_RH_RANGE[1], int(rh)))


def check_auto(cfg: object) -> dict[str, int] | None:
    """Grenzen prüfen: ganze Zahlen, im erlaubten Bereich, Minimum mindestens 2 unter Maximum."""
    if not isinstance(cfg, dict):
        return None
    try:
        out = {k: int(cfg[k]) for k in ("t_min", "t_max", "rh_min", "rh_max")}
    except (KeyError, TypeError, ValueError):
        return None
    lo, hi = AUTO_T_RANGE
    if not (lo <= out["t_min"] <= out["t_max"] - 2 and out["t_max"] <= hi):
        return None
    lo, hi = AUTO_RH_RANGE
    if not (lo <= out["rh_min"] <= out["rh_max"] - 2 and out["rh_max"] <= hi):
        return None
    return out


def c_to_f(c: int) -> int:
    return round(c * 9 / 5 + 32)


def cmd_automation(product: str, dev_id: str, cfg: dict[str, int]) -> bytes:
    """Lüfter-Automatik setzen (Strategie an, Standby-Flag wie die Original-App 0)."""
    return (f"55|0|{product}|{dev_id}|1|{c_to_f(cfg['t_min'])},{c_to_f(cfg['t_max'])}"
            f"|{cfg['rh_min']},{cfg['rh_max']}|0").encode("ascii")


def clamp_level(kind: str, pct: int) -> int:
    return max(LEVEL_MIN.get(kind, 10), min(LEVEL_MAX, int(pct)))


def cmd_level(kind: str, product: str, dev_id: str, pct: int) -> bytes:
    return f"2|0|{product}|{dev_id}|{clamp_level(kind, pct)}".encode("ascii")


def cmd_power(product: str, dev_id: str, on: bool) -> bytes:
    return f"1|0|{product}|{dev_id}|{1 if on else 0}".encode("ascii")


def cmd_set_time(product: str, unix_utc: float) -> bytes:
    """Geräteuhr stellen – die Original-App sendet das bei jedem Verbinden."""
    return f"6|1|{product}|ALL|{int(unix_utc)}".encode("ascii")


def _mode_index(fields: list[str]) -> int | None:
    """Position des Modus-Felds. Davor stehen die WLAN-Zugangsdaten (können selbst `|` enthalten)."""
    for i in range(11, len(fields)):
        if fields[i] in _MODES and re.fullmatch(r"-?\d+", fields[i - 1] or ""):
            return i
    return None


def redact(line: str) -> str:
    """Statuszeile für Protokollausgaben: WLAN-Zugangsdaten entfernt. Unbekanntes wird gar nicht gezeigt."""
    fields = line.strip().split("|")
    m = _mode_index(fields)
    if m is None:
        return f"<{len(line)} Zeichen, nicht erkannt>"
    return "|".join(fields[:8] + ["***", "***"] + fields[m - 1 :])


def _float_in(text: str, low: float, high: float) -> float | None:
    try:
        v = float(text)
    except ValueError:
        return None
    return v if low <= v <= high else None


def parse_status(line: str) -> Status | None:
    """Eine vollständige Statuszeile → Status. None bei allem, was nicht sicher erkannt wird."""
    fields = line.strip().split("|")
    m = _mode_index(fields)
    if m is None or len(fields) < m + 6:
        return None
    dev_id, model, firmware, product = fields[1].upper(), fields[3].upper(), fields[4], fields[5]
    kind = MODELS.get(model)
    if kind is None or not _ID_RE.match(dev_id) or not product.isdigit():
        return None
    on, level = fields[m + 1], fields[m + 2]
    if on not in ("0", "1") or not level.isdigit() or not 0 <= int(level) <= 100:
        return None
    time_txt = fields[m + 5]
    device_time = int(time_txt) if time_txt.isdigit() and int(time_txt) > 1_600_000_000 else None
    extra: dict = {}
    if kind == "fan" and len(fields) >= m + 11:
        rpm = fields[m + 10]
        extra = {
            "automation": fields[m + 7].startswith("1"),
            "temp_c": _float_in(fields[m + 8], -20.0, 60.0),
            "rh": _float_in(fields[m + 9], 0.0, 100.0),
            "rpm": int(rpm) if rpm.isdigit() and int(rpm) <= 20000 else None,
        }
    return Status(
        dev_id=dev_id,
        model=model,
        firmware=firmware,
        product=product,
        mode=fields[m],
        on=on == "1",
        level=int(level),
        device_time=device_time,
        **extra,
    )


class LineBuffer:
    """Setzt Statuszeilen zusammen, falls eine Meldung über mehrere Notifications verteilt ankommt."""

    def __init__(self, limit: int = 2048):
        self._buf = ""
        self._limit = limit

    def feed(self, data: bytes) -> list[str]:
        self._buf += bytes(data).decode("ascii", errors="replace")
        if "\n" not in self._buf:
            if len(self._buf) > self._limit:
                self._buf = ""  # nie endlos sammeln
            return []
        *lines, self._buf = self._buf.split("\n")
        return [ln.strip("\r\x00 ") for ln in lines if ln.strip("\r\x00 ")]
