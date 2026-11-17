"""Sollwerte nach Grow-Phase – rein, ohne Bluetooth/Display (Regelung + Display nutzen dasselbe).

Quellen = App (src/lib/utils/phase-targets.ts, src/lib/data/science.ts, src/lib/utils/lamp-dli.ts):
- VPD-Sollwert als Kurve: läuft linear vom Anfangs- zum Endwert der Phase, danach halten.
    Sämling/Klon 0,5 → 0,8 über 14 T · Veg 0,8 → 1,2 über 28 T (+0,1 kPa/Woche) · Blüte 1,2 → 1,5 über 42 T
    Flush: letzter Wert, höchstens 1,4 · Trocknen/Curing/unbekannt: kein Sollwert
- Sicherungen: Sollwert 0,4–1,6 kPa, höchstens 0,05 kPa Änderung pro Tag (kein Sprung bei Phasenwechsel/Neustart).
- Klima-Bänder (gelten für die Lichtphase): Sämling/Veg 22–28 °C / 55–70 % · Blüte 20–26 / 40–55 · Flush 18–24 / 35–50
- DLI wie lamp-dli.ts: PPFD = PPF × Helligkeit × 0,85 ÷ Fläche; Rampen zählen mit (10 % + Ziel)/2.
  Zielbereich: Sämling 10–20 · Veg 25–40 · Blüte 30–40 mol/m²/Tag.
"""
from __future__ import annotations

from typing import Any

DAY = 86400.0
VPD_CLAMP = (0.4, 1.6)
VPD_MAX_PER_DAY = 0.05
VPD_BAND = 0.15  # ± um den Sollwert fürs Optimalband im Graphen
FLUSH_MAX = 1.4
VPD_CURVES = {"seedling": (0.5, 0.8), "veg": (0.8, 1.2), "bloom": (1.2, 1.5)}
RAMP_DEFAULT = {"seedling": 14, "veg": 28, "bloom": 42}
RAMP_RANGE = (7, 120)  # Tage
PHASE_KIND = {"Keimung": "seedling", "Seedling": "seedling", "Clone": "seedling", "Veg": "veg", "Bloom": "bloom", "Flush": "flush"}
KIND_LABEL = {"seedling": "Sämling", "veg": "Veg", "bloom": "Blüte", "flush": "Flush"}
CLIMATE = {
    "seedling": {"temp": (22, 28), "rh": (55, 70)},
    "veg": {"temp": (22, 28), "rh": (55, 70)},
    "bloom": {"temp": (20, 26), "rh": (40, 55)},
    "flush": {"temp": (18, 24), "rh": (35, 50)},
}
DLI_TARGET = {"seedling": (10, 20), "veg": (25, 40), "bloom": (30, 40)}
DLI_USABLE = 0.85
DLI_MIN_LEVEL = 10


def phase_kind(phase: Any) -> str | None:
    return PHASE_KIND.get(phase) if isinstance(phase, str) else None


def days_in_phase(card: dict | None, now: float, seen_at: float | None = None) -> float | None:
    """Tage seit Phasenbeginn: aus phase_start der App, sonst Woche/Tag (+ Zeit seit Empfang der Info)."""
    if not card:
        return None
    start = card.get("phase_start")
    if isinstance(start, (int, float)) and not isinstance(start, bool) and 0 < start <= now:
        return (now - start) / DAY
    week, day = card.get("week"), card.get("day")
    if isinstance(week, (int, float)) and isinstance(day, (int, float)) and week >= 1 and day >= 1:
        extra = (now - seen_at) / DAY if seen_at is not None and seen_at <= now else 0.0
        return (week - 1) * 7 + day + extra
    return None


def clamp_ramp(ramp: Any) -> dict[str, int]:
    out = dict(RAMP_DEFAULT)
    if isinstance(ramp, dict):
        for k in RAMP_DEFAULT:
            v = ramp.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out[k] = int(min(RAMP_RANGE[1], max(RAMP_RANGE[0], round(v))))
    return out


def vpd_curve(kind: str | None, days: float | None, ramp: dict | None = None, last: float | None = None) -> float | None:
    """Sollwert der Kurve (ohne Ratenbegrenzung). None = kein Sollwert (dann bleibt der letzte)."""
    if kind == "flush":
        return min(last if last is not None else FLUSH_MAX, FLUSH_MAX)
    if kind not in VPD_CURVES or days is None:
        return None
    a, b = VPD_CURVES[kind]
    r = clamp_ramp(ramp)[kind]
    f = min(1.0, max(0.0, days / r))
    return _clamp(a + (b - a) * f)


def limit_step(last: float, last_t: float, target: float, now: float) -> float:
    """Höchstens VPD_MAX_PER_DAY pro Tag in Richtung Ziel bewegen, Ergebnis geklemmt."""
    allowed = VPD_MAX_PER_DAY * max(0.0, now - last_t) / DAY
    return _clamp(last + max(-allowed, min(allowed, _clamp(target) - last)))


def vpd_outlook(kind: str | None, days: float | None, ramp: dict | None, now: float) -> tuple[float, float] | None:
    """(Endwert, Zeitpunkt) der laufenden Rampe – None, wenn sie schon am Ende ist oder es keine gibt."""
    if kind not in VPD_CURVES or days is None:
        return None
    r = clamp_ramp(ramp)[kind]
    if days >= r:
        return None
    return VPD_CURVES[kind][1], now + (r - days) * DAY


def climate_band(kind: str | None, metric: str, vpd_target: float | None = None) -> tuple[float, float] | None:
    if metric == "vpd":
        return None if vpd_target is None else (vpd_target - VPD_BAND, vpd_target + VPD_BAND)
    band = CLIMATE.get(kind or "")
    return band.get(metric) if band else None


def dli_estimate(ppf100: float, area_m2: float, light_min: float, level: float, rise: float = 0, set_: float = 0) -> float | None:
    """Wie estimateDLI in der App (mol/m²/Tag)."""
    if not ppf100 or not area_m2 or area_m2 <= 0 or light_min <= 0:
        return None

    def ppfd(pct: float) -> float:
        return ppf100 * max(0.0, min(100.0, pct)) / 100 * DLI_USABLE / area_m2

    full = ppfd(level)
    ramp_avg = ppfd((max(DLI_MIN_LEVEL, min(level, 100)) + DLI_MIN_LEVEL) / 2)
    ramp_min = min(light_min, rise + set_)
    plateau = max(0.0, light_min - ramp_min)
    return (full * plateau * 60 + ramp_avg * ramp_min * 60) / 1_000_000


def climate_ok(temp: float, rh: float) -> bool:
    """Plausible Zeltwerte? Einzelne Sensor-Aussetzer melden z. B. 100 % rF oder −10 °C."""
    return 0.0 < temp < 50.0 and 5.0 < rh < 99.5


def _clamp(v: float) -> float:
    return max(VPD_CLAMP[0], min(VPD_CLAMP[1], v))
