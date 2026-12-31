#!/usr/bin/env python3
"""GrowBuddy Zelt-Display: Touch-Oberfläche für ein 3,5"-SPI-Display (ILI9486 + ADS7846, 480×320).

- Liest /run/growbuddy-bridge/status.json (schreibt die Bridge alle 2 s).
- Bedienung: Befehle gehen an die lokale Steuer-Schnittstelle der Bridge (127.0.0.1:8765) – dort gelten
  dieselben Freigaben und Prüfungen wie für Befehle aus der App.
- Verlauf (24 h, 1 Punkt/min) sammelt das Display selbst und sichert ihn alle 5 min.
- Touch wird per 3-Punkt-Einmessung auf das Bild abgebildet (beim ersten Start oder unter System).

Test ohne Display:  python3 display.py --png /tmp/display.png [--tab klima|luefter|lampe|system]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import queue
import socket
import subprocess
import threading
import time
from functools import lru_cache
from pathlib import Path
from statistics import median

from PIL import Image, ImageDraw, ImageFont

import targets as tg

STATUS = Path(os.environ.get("GB_STATUS_FILE", "/run/growbuddy-bridge/status.json"))
HISTORY = Path(os.environ.get("GB_DISPLAY_HISTORY", str(Path.home() / ".cache" / "gb-display-history.json")))
CALIB = Path(os.environ.get("GB_TOUCH_CALIB", str(Path.home() / ".config" / "gb-display" / "touch.json")))
LOCAL = ("127.0.0.1", int(os.environ.get("GB_LOCAL_PORT", "8765")))
WINDOW_S = 24 * 3600
SAMPLE_S = 60
GAP_S = 6 * SAMPLE_S
SPIKE = {1: 2.0, 2: 6.0, 5: 2.0, 6: 6.0}  # Spalte (°C, rF innen/außen): so weit neben dem Median der Nachbarn = Sensor-Ausreißer
W, H = 480, 320
FLIP = True  # Display steht auf dem Kopf (seit 31.12.2026): Bild und Touch um 180° drehen; Einmessung bleibt gültig
TOP, TABS = 22, 46  # Kopfzeile (schmal), Reiterleiste unten
ROW, STEP = 40, 44  # Einstellungszeilen
NO_STATUS_S = 120  # so lange kein Status der Bridge → Alarm
IDLE_S = 120  # ohne Berührung → Ruhebild (Zelt); nächste Berührung → Übersicht
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_B = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

# Bewusst hell (hängt außerhalb des Zelts, Nutzerwunsch 23.12.): Flächen und Schrift deutlich über Schwarz
C = {"bg": (34, 50, 43), "card": (52, 74, 64), "card2": (72, 100, 87), "grid": (82, 110, 97), "fg": (255, 255, 255),
     "mut": (200, 218, 209), "ok": (84, 240, 152), "warn": (255, 190, 60), "bad": (255, 100, 100), "light": (104, 94, 44),
     "temp": (255, 178, 122), "rh": (125, 214, 255), "vpd": (214, 178, 255), "ec": (255, 156, 216), "btn": (84, 116, 101), "dis": (104, 124, 114), "band": (58, 118, 84),
     "out": (226, 234, 242)}  # Außenluft / Schätzung (wie in der App)


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_B if bold else FONT, size)


F = {"xs": font(12), "s": font(14), "sb": font(14, True), "m": font(17), "mb": font(17, True), "hb": font(18, True),
     "l": font(22, True), "val": font(24, True)}


def leaf_offset(light) -> float:
    """Blatt gegen Luft in °C, wie in marshydro.py: im Dunkeln −0,5, sonst −2 (light: 0/False = aus, None = unbekannt)."""
    return -0.5 if light is not None and not light else -2.0


def vpd(temp: float, rh: float, offset: float = -2.0) -> float:
    """Wie calcVPD in der App (Blatt 2 °C kühler als Luft, nachts siehe leaf_offset)."""
    leaf = temp + offset
    svp_air = 0.6108 * math.exp(17.27 * temp / (temp + 237.3))
    svp_leaf = 0.6108 * math.exp(17.27 * leaf / (leaf + 237.3))
    return svp_leaf - svp_air * rh / 100


def read_status() -> dict | None:
    try:
        data = json.loads(STATUS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    data["age"] = time.time() - float(data.get("t", 0))
    return data


def devices(st: dict | None) -> tuple[dict, dict, str, str]:
    lamp = fan = {}
    lk = fk = ""
    for d in (st or {}).get("devices", []):
        if d.get("kind") == "lamp":
            lamp, lk = d.get("state", {}), d.get("device_key", "")
        elif d.get("kind") == "fan":
            fan, fk = d.get("state", {}), d.get("device_key", "")
    return lamp, fan, lk, fk


def plausible(temp, rh) -> bool:
    """Sensor-Aussetzer des Lüfters (z. B. 100 % rF oder −10 °C für eine Meldung) nicht in den Verlauf nehmen."""
    return isinstance(temp, (int, float)) and isinstance(rh, (int, float)) and tg.climate_ok(temp, rh)


def ago(t: float, now: float) -> str:
    s = max(0, now - t)
    if s < 3600:
        return f"{int(s // 60)} min"
    if s < 48 * 3600:
        return f"{int(s // 3600)} h"
    return f"{int(s // 86400)} T"


def ec_unit_label(unit: str | None) -> str:
    return {"mS/cm": "mS/cm", "µS/cm": "µS/cm", "ppm500": "ppm", "ppm700": "ppm700"}.get(unit or "mS/cm", "mS/cm")


def grow_line(card: dict | None, now: float) -> tuple[str, str]:
    """Kopf der Übersicht: (Phase/Woche, letztes Gießen) aus der App."""
    if not card:
        return "Keine Grow-Info", "Zelt in der App einem Grow zuordnen"
    title = ""
    if card.get("phase"):
        wk = f" · Woche {card['week']} Tag {card['day']}" if card.get("week") and card.get("day") else ""
        title = f"{card['phase']}{wk}"
    parts = []
    w = card.get("water")
    if w:
        txt = f"Gegossen vor {ago(w['t'], now)}"
        ml = w.get("ml")
        if ml:
            vol = f"{ml / 1000:.1f} L".replace(".", ",") if ml >= 1000 else f"{int(ml)} mL"
            txt += f" · {'Tank ' if w.get('mode') == 'reservoir' else ''}{vol}"
        if w.get("nutrients"):
            txt += " · gedüngt"
        if w.get("ec") is not None:
            txt += f" · EC {w['ec']:g}"
        if w.get("ph") is not None:
            txt += f" · pH {w['ph']:g}"
        parts.append(txt)
    else:
        parts.append("Noch nicht gegossen")
    return title, " · ".join(parts)


def fit(d, text: str, font, width: float) -> str:
    """Text auf Pixelbreite kürzen (mit …)."""
    if d.textlength(text, font=font) <= width:
        return text
    while text and d.textlength(text + "…", font=font) > width:
        text = text[:-1]
    return text.rstrip(" ·") + "…"


# ─── Verlauf ────────────────────────────────────────────────────────────
class History:
    """Punkte [t, temp, rh, licht, vpd_ziel, außen °C, außen %, vpd_best] – licht: 1 = an, 0 = aus, None = unbekannt.
    Ältere Punkte haben nur die ersten 4 bzw. 5 Felder."""

    def __init__(self, path: Path):
        self.path = path
        self.points: list[list] = []
        self._shown: tuple[tuple, list[list]] | None = None
        self.saved_at = 0.0
        try:
            self.points = [p for p in json.loads(path.read_text(encoding="utf-8"))
                           if isinstance(p, list) and 4 <= len(p) <= 8 and plausible(p[1], p[2])]
        except (OSError, ValueError):
            pass

    def add(self, st: dict | None, now: float) -> None:
        if self.points and now - self.points[-1][0] < SAMPLE_S:
            return
        lamp, fan, _, _ = devices(st)
        if not st or st["age"] > 30 or fan.get("online") is not True or not plausible(fan.get("temp_c"), fan.get("rh")):
            return
        light = (1 if lamp.get("on") else 0) if lamp.get("online") is True else None
        # 5. Feld: gültiges VPD-Ziel (Graph zeigt, welches Ziel wann galt); ältere Punkte haben nur 4 Felder
        out = st.get("outdoor") if isinstance(st.get("outdoor"), dict) else {}
        fr = fan.get("fanreg") if isinstance(fan.get("fanreg"), dict) else {}
        best = fr.get("best") if fr.get("on") and isinstance(fr.get("best"), dict) else {}
        self.points.append([int(now), fan["temp_c"], fan["rh"], light, fan.get("vpd_min"),
                            out.get("temp"), out.get("rh"), best.get("vpd")])
        self.points = [p for p in self.points if p[0] > now - WINDOW_S]
        if now - self.saved_at > 300:
            self.save()
            self.saved_at = now

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.points), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    def shown(self) -> list[list]:
        """Punkte für die Graphen ohne einzelne Sensor-Ausreißer (Median über ±3 Minutenwerte). Echte Änderungen wie Lüften
        halten länger an und bleiben. Die gespeicherten Rohwerte werden nicht verändert."""
        key = (len(self.points), self.points[0][0], self.points[-1][0]) if self.points else (0,)
        if self._shown is None or self._shown[0] != key:
            pts = [list(p) for p in self.points]
            for col, limit in SPIKE.items():
                rows = [p for p in pts if len(p) > col and p[col] is not None]
                vals = [p[col] for p in rows]
                for i, p in enumerate(rows):
                    near = vals[max(0, i - 3):i + 4]
                    if len(near) >= 5 and abs(vals[i] - median(near)) > limit:
                        p[col] = None
            self._shown = (key, pts)
        return self._shown[1]

    def vpd_avg(self, now: float, span: float = 24 * 3600) -> float | None:
        vals = [vpd(p[1], p[2], leaf_offset(p[3])) for p in self.shown() if p[0] > now - span and p[1] is not None and p[2] is not None]
        return sum(vals) / len(vals) if vals else None


# ─── Touch ──────────────────────────────────────────────────────────────
CAL_TARGETS = [(40, 40), (440, 40), (240, 290)]


class Touch:
    """Liest den ADS7846 (evdev) in einem Thread; liefert Tipp-Positionen (roh) über eine Queue."""

    def __init__(self):
        self.taps: queue.Queue[tuple[int, int]] = queue.Queue()
        self.dev = None
        try:
            import evdev

            for path in evdev.list_devices():
                d = evdev.InputDevice(path)
                if "ADS7846" in d.name or "Touch" in d.name:
                    self.dev = d
                    break
        except Exception:  # noqa: BLE001
            self.dev = None
        if self.dev is not None:
            threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        from evdev import ecodes as e

        x = y = None
        samples: list[tuple[int, int]] = []
        down = False
        for ev in self.dev.read_loop():
            if ev.type == e.EV_ABS:
                if ev.code == e.ABS_X:
                    x = ev.value
                elif ev.code == e.ABS_Y:
                    y = ev.value
            elif ev.type == e.EV_KEY and ev.code == e.BTN_TOUCH:
                down = ev.value == 1
                if down:
                    samples = []
                elif samples:
                    # Mittel der ersten Hälfte: beim Loslassen werden ADS7846-Werte unsauber
                    use = samples[: max(1, len(samples) // 2 + 1)]
                    self.taps.put((sum(s[0] for s in use) // len(use), sum(s[1] for s in use) // len(use)))
            elif ev.type == e.EV_SYN and down and x is not None and y is not None:
                samples.append((x, y))


class Calibration:
    def __init__(self, path: Path):
        self.path = path
        self.m: list[float] | None = None
        try:
            m = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(m, list) and len(m) == 6:
                self.m = [float(v) for v in m]
        except (OSError, ValueError):
            pass

    def map(self, raw: tuple[int, int]) -> tuple[int, int]:
        a, b, c, d, e, f = self.m  # type: ignore[misc]
        rx, ry = raw
        x, y = int(a * rx + b * ry + c), int(d * rx + e * ry + f)
        return (W - 1 - x, H - 1 - y) if FLIP else (x, y)

    def solve(self, raws: list[tuple[int, int]]) -> bool:
        """Affine Abbildung aus 3 Punkten (deckt Drehen, Spiegeln, Vertauschen ab)."""
        import numpy as np

        A = np.array([[r[0], r[1], 1.0] for r in raws])
        targets = [(W - 1 - x, H - 1 - y) for x, y in CAL_TARGETS] if FLIP else CAL_TARGETS  # gespeichert wird ungedreht
        try:
            sx = np.linalg.solve(A, np.array([t[0] for t in targets], dtype=float))
            sy = np.linalg.solve(A, np.array([t[1] for t in targets], dtype=float))
        except np.linalg.LinAlgError:
            return False
        self.m = [*map(float, sx), *map(float, sy)]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.m), encoding="utf-8")
        return True


# ─── Bedienung ──────────────────────────────────────────────────────────
def send_local(req: dict) -> dict:
    try:
        with socket.create_connection(LOCAL, timeout=3) as s:
            s.settimeout(25)
            s.sendall((json.dumps(req) + "\n").encode())
            data = b""
            while not data.endswith(b"\n"):
                chunk = s.recv(4096)
                if not chunk:
                    break
                data += chunk
        return json.loads(data or b"{}")
    except (OSError, ValueError) as e:
        return {"ok": False, "error": type(e).__name__}


LAMP_FPS = 6  # Bilder/s der Animationen (Lampe, Ventilator)


class App:
    def __init__(self, hist: History, calib: Calibration):
        self.hist, self.calib = hist, calib
        self.tab = "klima"
        self.range_h = 12
        self.metric = "vpd"  # großer Verlauf der Übersicht: temp/rh/vpd/ec
        self.last_touch = time.time()
        self.cursor: tuple[float, float] | None = None  # (Anteil 0..1, Ablauf-Zeitpunkt)
        self.draft: dict[str, dict] = {}  # "fan"/"lamp" → Entwurf der Einstellungen
        self.draft_at = 0.0
        self.msg: tuple[str, tuple, float] | None = None
        self.busy = False
        self.buttons: list[tuple[tuple[int, int, int, int], callable]] = []
        self.cal_raws: list[tuple[int, int]] | None = None if calib.m else []
        self._ip = ("–", 0.0)
        self.fan_angle, self.fan_t = 0.0, 0.0
        self.detail = False  # Übersicht: False = alle Graphen, True = ein großer Verlauf (Tipp auf eine Zeile)
        self.asleep = False  # Ruhebild (Zelt)
        self.status_at = time.time()  # letzter frischer Status der Bridge
        self._charts: dict[str, tuple[tuple, Image.Image]] = {}  # fertige Graphen, neu nur bei neuem Messwert

    # Befehle laufen im Hintergrund, die Oberfläche bleibt bedienbar
    def submit(self, label: str, reqs: list[dict]) -> None:
        if self.busy:
            return
        self.busy = True
        self.msg = (f"{label} wird gesendet …", C["mut"], time.time() + 30)

        def run():
            res = {"ok": True}
            for r in reqs:
                res = send_local(r)
                if not res.get("ok"):
                    break
            self.msg = (f"{label} ✓" if res.get("ok") else f"{label}: Fehler ({res.get('error')})",
                        C["ok"] if res.get("ok") else C["bad"], time.time() + 6)
            self.busy = False

        threading.Thread(target=run, daemon=True).start()

    def tap(self, raw: tuple[int, int], st: dict | None) -> None:
        self.last_touch = time.time()
        if self.cal_raws is not None:
            self.cal_raws.append(raw)
            if len(self.cal_raws) == 3:
                ok = self.calib.solve(self.cal_raws)
                self.cal_raws = None if ok else []
                self.msg = ("Touch eingemessen ✓" if ok else "Einmessen fehlgeschlagen – nochmal", C["ok"] if ok else C["bad"], time.time() + 5)
            return
        if self.asleep:  # erste Berührung weckt nur auf, löst nichts aus
            self.asleep = False
            return
        x, y = self.calib.map(raw)
        for (x0, y0, x1, y1), fn in reversed(self.buttons):
            if x0 - 6 <= x <= x1 + 6 and y0 - 6 <= y <= y1 + 6:
                fn(x, y)
                return

    # ─── Zeichnen ──
    def button(self, d: ImageDraw.ImageDraw, box, text: str, fn, *, active=True, fill=None, f="mb", color=None) -> None:
        d.rounded_rectangle(box, radius=9, fill=(fill or C["btn"]) if active else C["dis"])
        d.text(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), text, font=F[f], fill=(color or C["fg"]) if active else C["mut"], anchor="mm")
        if active:
            self.buttons.append((box, fn))

    def render(self, st: dict | None, now: float | None = None) -> Image.Image:
        now = now or time.time()
        self.buttons = []
        img = Image.new("RGB", (W, H), C["bg"])
        d = ImageDraw.Draw(img)
        if self.cal_raws is not None:
            self.draw_calibration(d)
            return img
        # 2 min ohne Berührung → Ruhebild, nicht übernommene Änderungen verwerfen
        if now - self.last_touch > IDLE_S and not self.busy and not self.asleep:
            self.sleep()
        self.draw_header(d, st, now)
        lamp, fan, lk, fk = devices(st)
        self.spin(fan, now)
        if self.asleep:
            self.draw_zelt(d, st, lamp, fan, now)
            self.draw_alarm(d, st, now)
            return img
        getattr(self, f"draw_{self.tab}")(d, st, lamp, fan, lk, fk, now)
        self.draw_tabs(d)
        if self.msg and self.msg[2] > now:
            text, col, _ = self.msg
            w = d.textlength(text, font=F["sb"]) + 24
            d.rounded_rectangle(((W - w) / 2, H - TABS - 34, (W + w) / 2, H - TABS - 6), radius=8, fill=C["card2"])
            d.text((W / 2, H - TABS - 20), text, font=F["sb"], fill=col, anchor="mm")
        self.draw_alarm(d, st, now)
        return img

    def alarms(self, st: dict | None, now: float) -> list[str]:
        """Dieselben Probleme wie per Push (Gerät weg, zu heiß/kalt, Lampe falsch) + Bridge liefert nichts mehr."""
        if st is not None and st.get("age", 0) <= 30:
            self.status_at = now
        elif now - self.status_at > NO_STATUS_S:
            return ["Bridge läuft nicht"]
        return [str(a["title"]) for a in (st or {}).get("alerts") or [] if isinstance(a, dict) and a.get("title")]

    def draw_alarm(self, d: ImageDraw.ImageDraw, st: dict | None, now: float) -> None:
        """Roter Rand (blinkt langsam) und Alarmtext in der Kopfzeile – auch im Ruhebild.
        Ohne Alarm: Lüftungshinweis in der Kopfzeile (gelb, ohne Rand)."""
        al = self.alarms(st, now)
        hint = (st or {}).get("air_hint") if st is not None and st.get("age", 0) <= 30 else None
        if not al:
            if isinstance(hint, dict):
                d.rectangle((0, 0, W, 20), fill=C["warn"])
                d.text((10, 3), fit(d, "Raumluft zu feucht – bitte lüften", F["sb"], W - 125), font=F["sb"], fill=(40, 26, 0))
                d.text((W - 10, 3), time.strftime("%H:%M", time.localtime(now)), font=F["sb"], fill=(40, 26, 0), anchor="ra")
                if not self.asleep:
                    icon(d, "plant", W - 78, 10, (40, 26, 0))
            return
        col = C["bad"] if int(now) % 2 else (150, 40, 40)
        d.rectangle((0, 0, W, 20), fill=(110, 24, 24))
        d.text((10, 3), fit(d, "Alarm: " + " · ".join(al), F["sb"], W - 80), font=F["sb"], fill=C["fg"])
        d.text((W - 10, 3), time.strftime("%H:%M", time.localtime(now)), font=F["sb"], fill=C["fg"], anchor="ra")
        d.rectangle((0, 0, W - 1, H - 1), outline=col, width=4)

    def spin(self, fan: dict, now: float) -> None:
        """Drehwinkel weiterführen: schneller bei mehr U/min, aber höchstens 30° je Bild (sonst scheint er rückwärts zu laufen)."""
        t = int(now * LAMP_FPS) / LAMP_FPS
        dt, self.fan_t = max(0.0, min(0.5, t - self.fan_t)), t
        rpm = fan.get("rpm") or 0
        if fan.get("online") is True and rpm > 0:
            self.fan_angle = (self.fan_angle + dt * (40 + 140 * min(1.0, rpm / 3000))) % 360

    def sleep(self, _x=0, _y=0) -> None:
        """Ruhebild zeigen (nach 2 min, Pflanze in der Kopfzeile oder nochmal „Übersicht“)."""
        self.tab, self.cursor, self.detail, self.asleep = "klima", None, False, True
        self.draft.clear()

    def draw_calibration(self, d: ImageDraw.ImageDraw) -> None:
        i = len(self.cal_raws or [])
        tx, ty = CAL_TARGETS[i]
        d.text((W / 2, 150), "Touch einmessen", font=F["l"], fill=C["fg"], anchor="mm")
        d.text((W / 2, 180), f"Tippe genau auf das Kreuz ({i + 1}/3)", font=F["m"], fill=C["mut"], anchor="mm")
        d.line((tx - 16, ty, tx + 16, ty), fill=C["ok"], width=3)
        d.line((tx, ty - 16, tx, ty + 16), fill=C["ok"], width=3)
        d.ellipse((tx - 5, ty - 5, tx + 5, ty + 5), outline=C["ok"], width=2)

    def draw_header(self, d: ImageDraw.ImageDraw, st: dict | None, now: float) -> None:
        d.text((10, 3), "GrowBuddy", font=F["sb"], fill=C["mut"])
        if st is None or st["age"] > 30:
            dot, msg = C["bad"], "Bridge läuft nicht"
        elif st.get("paused"):
            dot, msg = C["warn"], "Bluetooth pausiert"
        elif st.get("claimed") is False:
            dot, msg = C["warn"], "nicht gekoppelt"
        elif st.get("cloud_age_s") is None or st["cloud_age_s"] > 120:
            dot, msg = C["warn"], "Cloud offline"
        else:
            dot, msg = C["ok"], "online"
            issue = devices(st)[1].get("vpd_issue")
            if issue:  # VPD-Steuerung hält ihr Ziel seit ≥ 20 min nicht
                mins = max(1, int((time.time() - issue.get("since", time.time())) / 60))
                dot, msg = C["warn"], f"VPD {'zu feucht' if issue.get('kind') == 'humid' else 'sehr trocken'} seit {mins} min"
        x = 10 + int(d.textlength("GrowBuddy", font=F["sb"])) + 8
        d.ellipse((x, 7, x + 8, 15), fill=dot)
        d.text((x + 13, 4), fit(d, msg, F["xs"], W - x - 125), font=F["xs"], fill=C["mut"])
        d.text((W - 10, 3), time.strftime("%H:%M", time.localtime(now)), font=F["sb"], fill=C["fg"], anchor="ra")
        if not self.asleep:  # Knopf zum Ruhebild
            icon(d, "plant", W - 78, 10, C["ok"])
            self.buttons.append(((W - 104, 0, W - 52, 20), self.sleep))

    def draw_tabs(self, d: ImageDraw.ImageDraw) -> None:
        tabs = [("klima", "Übersicht", "chart"), ("luefter", "Abluft", "fan"), ("lampe", "Lampe", "bulb"), ("system", "System", "gear")]
        w = W / len(tabs)
        y0 = H - TABS
        d.rectangle((0, y0, W, H), fill=C["card"])
        for i, (key, label, ic) in enumerate(tabs):
            box = (int(i * w) + 4, y0 + 4, int((i + 1) * w) - 4, H - 4)
            sel = self.tab == key
            if sel:
                d.rounded_rectangle(box, radius=9, fill=C["card2"])
                d.line((box[0] + 16, H - 6, box[2] - 16, H - 6), fill=C["ok"], width=3)
            col = C["fg"] if sel else C["mut"]
            tw = d.textlength(label, font=F["sb"])
            cx = (box[0] + box[2]) / 2
            x_ic = cx - (tw + 24) / 2 + 9
            icon(d, ic, x_ic, (box[1] + box[3]) / 2 - 1, C["ok"] if sel else C["mut"])
            d.text((x_ic + 15, (box[1] + box[3]) / 2 - 1), label, font=F["sb"], fill=col, anchor="lm")

            def go(_x, _y, k=key):
                if k == "klima" == self.tab and not self.detail:
                    self.sleep()
                    return
                self.tab, self.cursor, self.detail = k, None, False

            self.buttons.append((box, go))

    # ─── Bausteine ──
    def panel(self, d, box, title: str | None = None) -> None:
        d.rounded_rectangle(box, radius=10, fill=C["card"])
        if title:
            d.text((box[0] + 10, box[1] + 6), title, font=F["xs"], fill=C["mut"])

    def gauge(self, d, cx, cy, r, frac: float | None, color, big: str, small: str) -> None:
        """Halbkreis-Anzeige (270°) mit Wert in der Mitte."""
        bb = (cx - r, cy - r, cx + r, cy + r)
        d.arc(bb, 135, 405, fill=C["grid"], width=10)
        if frac is not None and frac > 0:
            d.arc(bb, 135, 135 + 270 * min(1.0, frac), fill=color, width=10)
        d.text((cx, cy - 4), big, font=F["l"], fill=C["fg"], anchor="mm")
        d.text((cx, cy + 18), small, font=F["xs"], fill=C["mut"], anchor="mm")

    def stepper(self, d, x0, y, label, value_txt, minus, plus, *, enabled=True, note=None) -> None:
        r = W - 6
        d.rounded_rectangle((x0, y, r, y + ROW), radius=9, fill=C["card"])
        col = C["fg"] if enabled else C["mut"]
        if note:
            d.text((x0 + 10, y + 4), label, font=F["s"], fill=col, anchor="la")
            d.text((x0 + 10, y + 23), note, font=F["xs"], fill=C["warn"], anchor="la")
        else:
            d.text((x0 + 10, y + ROW / 2), label, font=F["s"], fill=col, anchor="lm")
        self.button(d, (r - 158, y + 3, r - 116, y + ROW - 3), "−", minus, active=enabled and minus is not None, f="l")
        d.text((r - 79, y + ROW / 2), value_txt, font=F["mb"], fill=col, anchor="mm")
        self.button(d, (r - 43, y + 3, r - 3, y + ROW - 3), "+", plus, active=enabled and plus is not None, f="l")

    def edit(self, kind: str, base: dict, key: str, delta: float, lo: float, hi: float, digits: int = 0) -> callable:
        def fn(_x, _y):
            cur = dict(self.draft.get(kind) or base)
            v = round(min(hi, max(lo, cur[key] + delta)), digits) if digits else int(min(hi, max(lo, cur[key] + delta)))
            cur[key] = v
            self.draft[kind] = cur
            self.draft_at = time.time()

        return fn

    def bottom_row(self, d, x0, kind: str, changed: bool, send, hint: str) -> None:
        """Unten rechts: bei Änderungen Verwerfen/Übernehmen, sonst ein Hinweis."""
        y = H - TABS - 42
        if not changed:
            d.text((x0 + 4, y + 18), fit(d, hint, F["xs"], W - 10 - x0), font=F["xs"], fill=C["mut"], anchor="lm")
            return
        mid = x0 + (W - 6 - x0) * 0.42
        self.button(d, (x0, y, mid - 3, y + 36), "Verwerfen", lambda _x, _y: self.draft.pop(kind, None), f="sb")
        self.button(d, (mid + 3, y, W - 6, y + 36), "Übernehmen", lambda _x, _y: send(), fill=C["ok"], color=C["bg"],
                    active=not self.busy, f="mb")

    def offline(self, d, text: str) -> None:
        d.rounded_rectangle((40, 100, W - 40, 190), radius=12, fill=C["card"])
        d.text((W / 2, 132), text, font=F["l"], fill=C["bad"], anchor="mm")
        d.text((W / 2, 162), "Bridge verbindet sich neu …", font=F["s"], fill=C["mut"], anchor="mm")

    # ─── Reiter Übersicht ──
    # Kopf: Phase + letztes Gießen. Groß: Verlauf der gewählten Messgröße (Standard VPD), Zeitraum im Verlauf.
    # Rechts 4 Kacheln (Temp, rF, VPD, EC) mit aktuellem Wert + Ø – Tippen wechselt den großen Verlauf.
    def draw_klima(self, d, st, lamp, fan, lk, fk, now) -> None:
        (self.draw_verlauf if self.detail else self.draw_graphen)(d, st, lamp, fan, lk, fk, now)

    def cached(self, d, name: str, box, bg, now: float, paint, extra=None) -> None:
        """Graph nur neu zeichnen, wenn ein Messwert dazukam (die Animation daneben läuft mit 6 Bildern/s)."""
        pts = self.hist.points
        key = (len(pts), pts[-1][0] if pts else 0, int(now // 60), box, extra)
        hit = self._charts.get(name)
        if hit is None or hit[0] != key:
            img = Image.new("RGB", (W, H), bg)
            paint(ImageDraw.Draw(img))
            hit = self._charts[name] = (key, img.crop(box))
        d._image.paste(hit[1], (box[0], box[1]))

    @staticmethod
    def climate(st, fan, lamp) -> tuple:
        """(°C, rF, VPD, außen °C, außen rF) – None, wo gerade nichts vorliegt."""
        ok = fan.get("online") is True
        t, rh = (fan.get("temp_c"), fan.get("rh")) if ok else (None, None)
        out = (st or {}).get("outdoor") if isinstance((st or {}).get("outdoor"), dict) else {}
        return t, rh, vpd(t, rh, leaf_offset(lamp.get("on") if lamp.get("online") is True else None)) if t is not None and rh is not None else None, out.get("temp"), out.get("rh")

    @staticmethod
    def ec_text(card: dict | None) -> tuple[str, str, float | None]:
        """EC vom letzten Gießen: (Wert, Einheit, Zeitpunkt)."""
        ec = (card or {}).get("ec") or []
        unit = (card or {}).get("unit") or "mS/cm"
        if not ec:
            return "–", ec_unit_label(unit), None
        return f"{ec[-1][1]:.{2 if unit == 'mS/cm' else 0}f}", ec_unit_label(unit), ec[-1][0]

    def draw_graphen(self, d, st, lamp, fan, lk, fk, now) -> None:
        """Übersicht: Temperatur, Feuchte und VPD der letzten 24 h untereinander. Tipp auf eine Zeile → großer Verlauf."""
        card = (st or {}).get("grow")
        title, detail = grow_line(card, now)
        d.text((10, TOP), fit(d, f"{title}  ·  {detail}" if title else detail, F["xs"], W - 20), font=F["xs"],
               fill=C["fg"] if card else C["mut"])
        t, rh, v, out_t, out_rh = self.climate(st, fan, lamp)
        target = fan.get("vpd_min")
        rows = (("temp", "Temperatur", "°C", 1, t, f"außen {out_t:.1f}" if out_t is not None else ""),
                ("rh", "Luftfeuchte", "%", 1, rh, f"außen {out_rh:.0f}" if out_rh is not None else ""),
                ("vpd", "VPD", "kPa", 2, v, f"Ziel {target:.2f}" if target is not None else ""))
        y0, rh_px, gap = TOP + 18, 61, 2
        y_axis = y0 + 3 * (rh_px + gap)
        self.cached(d, "rows", (0, y0, W, y_axis + 13), C["bg"], now, lambda c: self.paint_rows(c, y0, rh_px, gap, now))
        for i, (key, label, unit, digits, val, sub) in enumerate(rows):
            y = y0 + i * (rh_px + gap)
            txt = "–" if val is None else f"{val:.{digits}f}"
            d.text((16, y + 4), label, font=F["xs"], fill=C["mut"])
            d.text((16, y + 41), txt, font=F["l"], fill=C[key], anchor="ls")
            d.text((19 + d.textlength(txt, font=F["l"]), y + 41), unit, font=F["xs"], fill=C[key], anchor="ls")
            d.text((16, y + 44), sub, font=F["xs"], fill=C["out"])
            self.buttons.append(((6, y, W - 6, y + rh_px), self.opener(key)))
        # Unten: Ventilator, EC, Lampe
        y = H - TABS - 28
        if fan.get("online") is True:
            grow_fan(d, 20, y + 14, 12, self.fan_angle, (fan.get("rpm") or 0) > 0, fan.get("level"), C["bg"])
            fr = fan.get("fanreg") if isinstance(fan.get("fanreg"), dict) and fan["fanreg"].get("on") else {}
            ph = {"measure": "misst", "search": "sucht", "hold": "hält", "dusk": "Licht geht aus", "dawn": "Licht geht an"}.get(fr.get("phase") or "")
            d.text((38, y + 14), f"{fan.get('level', '–')} %" + (f" · {ph}" if ph else ""), font=F["xs"], fill=C["fg"], anchor="lm")
        else:
            d.text((10, y + 14), "Abluft offline", font=F["xs"], fill=C["bad"], anchor="lm")
        ec, unit, ec_t = self.ec_text(card)
        d.text((W / 2 + 6, y + 14), f"EC {ec} {unit}" + (f" · vor {ago(ec_t, now)}" if ec_t else ""), font=F["xs"], fill=C["ec"], anchor="mm")
        self.buttons.append(((W // 2 - 90, y + 6, W // 2 + 100, y + 26), self.opener("ec")))
        if lamp.get("online") is True:
            on = lamp.get("on") is True
            grow_lamp(d, (W - 70, y + 1, W - 8, y + 27), on, lamp.get("level"), now, C["bg"])
            d.text((W - 74, y + 14), f"{lamp.get('level', '–')} %" if on else "aus", font=F["xs"], fill=C["warn"] if on else C["mut"], anchor="rm")
        else:
            d.text((W - 10, y + 14), "Lampe offline", font=F["xs"], fill=C["bad"], anchor="rm")

    def opener(self, key: str) -> callable:
        def fn(_x, _y):
            self.metric, self.cursor, self.detail = key, None, True

        return fn

    def paint_rows(self, d, y0: int, rh_px: int, gap: int, now: float) -> None:
        span = 24 * 3600
        pts = [p for p in self.hist.shown() if now - span < p[0] <= now]
        gx0, gx1 = 122, 438
        gx = lambda t: gx0 + (t - now + span) / span * (gx1 - gx0)  # noqa: E731
        col = lambda i: [(p[0], p[i]) for p in pts if len(p) > i and p[i] is not None]  # noqa: E731
        vp = [(p[0], vpd(p[1], p[2], leaf_offset(p[3]))) for p in pts if p[1] is not None and p[2] is not None]
        lt = time.localtime(now)
        midnight = now - (lt.tm_hour * 3600 + lt.tm_min * 60 + lt.tm_sec)
        ticks = [t for t in (midnight + h * 3600 for h in range(-24, 25, 6)) if now - span < t < now]
        # (Hauptlinie, Farbe, zweite Linie: außen bzw. VPD-Ziel, Stellen)
        for i, (main, color, sec, digits) in enumerate(((col(1), C["temp"], col(5), 0), (col(2), C["rh"], col(6), 0), (vp, C["vpd"], col(4), 2))):
            y = y0 + i * (rh_px + gap)
            d.rounded_rectangle((6, y, W - 6, y + rh_px), radius=9, fill=C["card"])
            g0, g1 = y + 5, y + rh_px - 5
            for a, b in zip(pts, pts[1:]):
                if a[3] and b[0] - a[0] < GAP_S:
                    d.rectangle((gx(a[0]), g0, gx(b[0]), g1), fill=C["light"])
            for t in ticks:
                d.line((gx(t), g0, gx(t), g1), fill=C["grid"])
            if len(main) < 2:
                d.text(((gx0 + gx1) / 2, (g0 + g1) / 2), "Verlauf wird gesammelt …", font=F["xs"], fill=C["mut"], anchor="mm")
                continue
            vals = [v for _, v in main + sec]
            lo, hi = min(vals), max(vals)
            gy = lambda v: g1 - 1 - (v - lo) / ((hi - lo) or 1) * (g1 - g0 - 2)  # noqa: B023, E731
            for ser, c, wd in ((sec, C["out"] if i < 2 else C["mut"], 1), (main, color, 2)):
                for (ta, va), (tb, vb) in zip(ser, ser[1:]):
                    if tb - ta < GAP_S:
                        d.line((gx(ta), gy(va), gx(tb), gy(vb)), fill=c, width=wd)
            d.text((W - 11, g0 + 6), f"{hi:.{digits}f}", font=F["xs"], fill=C["mut"], anchor="rm")
            d.text((W - 11, g1 - 6), f"{lo:.{digits}f}", font=F["xs"], fill=C["mut"], anchor="rm")
        y = y0 + 3 * (rh_px + gap)
        for t in ticks:
            if gx0 + 12 < gx(t) < gx1 - 62:
                d.text((gx(t), y - 1), time.strftime("%H Uhr", time.localtime(t)), font=F["xs"], fill=C["mut"], anchor="ma")
        d.text((gx1, y - 1), "jetzt", font=F["xs"], fill=C["mut"], anchor="ra")

    def draw_zelt(self, d, st, lamp, fan, now) -> None:
        """Ruhebild: das Zelt mit Lampe, Pflanze, Ventilator und Luftstrom, daneben VPD, EC und die Verläufe von °C und VPD (12 h)."""
        card = (st or {}).get("grow")
        title, detail = grow_line(card, now)
        d.text((10, TOP), fit(d, f"{title}  ·  {detail}" if title else detail, F["xs"], W - 20), font=F["xs"],
               fill=C["fg"] if card else C["mut"])
        t, rh, v, out_t, out_rh = self.climate(st, fan, lamp)
        x0, y0, x1, y1 = 6, TOP + 20, 238, H - 6
        d.rounded_rectangle((x0, y0, x1, y1), radius=9, fill=C["card"])
        tx0, ty0, tx1, ty1 = x0 + 32, y0 + 10, x1 - 42, y1 - 28
        cx, inn = (tx0 + tx1) / 2, (36, 52, 46)
        on = lamp.get("online") is True and lamp.get("on") is True
        spinning = fan.get("online") is True and (fan.get("rpm") or 0) > 0
        d.rectangle((tx0, ty0, tx1, ty1), fill=inn)
        grow_lamp(d, (tx0 + 6, ty0 + 2, tx1 - 6, ty1 - 40), on, lamp.get("level"), now, inn)
        kind = tg.phase_kind((card or {}).get("phase"))
        days = tg.days_in_phase(card, now)
        grow_plant(d, cx, ty1 - 20, 108, now, on, kind, 6.0 if days is None else days / 7)
        if spinning:  # Luftstrom: unten links rein, oben rechts zum Ventilator raus
            ta = int(now * LAMP_FPS) / LAMP_FPS
            for k in range(8):
                p = (ta * (0.12 + 0.2 * min(1.0, fan["rpm"] / 3000)) + k / 8) % 1
                ax, ay = tx0 - 26 + (tx1 - tx0 + 40) * p, ty1 - 14 - (ty1 - ty0 - 32) * p ** 1.7
                d.ellipse((ax - 1.5, ay - 1.5, ax + 1.5, ay + 1.5), fill=C["rh"] if p < 0.5 else C["temp"])
        d.rectangle((tx0, ty0, tx1, ty1), outline=C["mut"], width=2)
        fx, fy = tx1 + 20, ty0 + 20
        grow_fan(d, fx, fy, 17, self.fan_angle, spinning, fan.get("level"), C["card"])
        d.text((fx, fy + 27), f"{fan.get('level', '–')} %" if fan.get("online") is True else "offline", font=F["xs"],
               fill=C["ok"] if spinning else C["mut"], anchor="mm")
        d.text((cx, ty0 + 60), f"{t:.1f} °C" if t is not None else "– °C", font=F["val"], fill=C["temp"], anchor="mm", stroke_width=2, stroke_fill=inn)
        d.text((cx, ty0 + 84), f"{rh:.1f} %" if rh is not None else "– %", font=F["hb"], fill=C["rh"], anchor="mm", stroke_width=2, stroke_fill=inn)
        # Raumluft unter dem Ventilator, also außerhalb des Zelts: innen/außen auf einen Blick
        if out_t is not None or out_rh is not None:
            d.text((fx, fy + 52), "Raum", font=F["xs"], fill=C["mut"], anchor="mm")
            for i, (txt, col) in enumerate(([(f"{out_t:.1f}°", C["temp"])] if out_t is not None else [])
                                           + ([(f"{out_rh:.0f} %", C["rh"])] if out_rh is not None else [])):
                d.text((fx, fy + 69 + 17 * i), txt, font=F["s"], fill=col, anchor="mm")
        d.text((cx, y1 - 13), "Lampe offline" if lamp.get("online") is not True else f"Lampe {lamp.get('level', '–')} %" if on else "Lampe aus",
               font=F["xs"], fill=C["out"], anchor="mm")
        # Rechts: VPD + EC groß, darunter der Verlauf
        target = fan.get("vpd_min")
        ec, unit, ec_t = self.ec_text(card)
        rx = x1 + 6
        cw = (W - 6 - rx - 4) // 2
        for i, (big, u, sub, color) in enumerate((("–" if v is None else f"{v:.2f}", "kPa", f"VPD · Ziel {target:.2f}" if target is not None else "VPD", C["vpd"]),
                                                  (ec, unit, "EC" + (f" · vor {ago(ec_t, now)}" if ec_t else ""), C["ec"]))):
            b = (rx + i * (cw + 4), y0, rx + i * (cw + 4) + cw, y0 + 52)
            d.rounded_rectangle(b, radius=9, fill=C["card"])
            bw, uw = d.textlength(big, font=F["l"]), d.textlength(u, font=F["xs"])
            bx = (b[0] + b[2]) / 2 - (bw + 2 + uw) / 2
            d.text((bx, y0 + 26), big, font=F["l"], fill=color, anchor="ls")
            d.text((bx + bw + 2, y0 + 26), u, font=F["xs"], fill=color, anchor="ls")
            d.text(((b[0] + b[2]) / 2, y0 + 40), fit(d, sub, F["xs"], cw - 6), font=F["xs"], fill=C["mut"], anchor="mm")
        box = (rx, y0 + 56, W - 6, y1)
        mid = (box[1] + box[3]) // 2
        span = 12 * 3600

        def paint(c) -> None:
            pts = [p for p in self.hist.shown() if now - span < p[0] <= now]
            lights = [(p[0], p[3]) for p in pts]
            self.big_chart(c, (box[0], box[1], box[2], mid - 2), [(p[0], p[1]) for p in pts if p[1] is not None],
                           lights, now, span, C["temp"], "Temp 12 h", 1, None,
                           second=[(p[0], p[5]) for p in pts if len(p) > 5 and p[5] is not None])
            c.text((box[2] - 8, box[1] + 9), "weiß: außen", font=F["xs"], fill=C["out"], anchor="ra")
            self.big_chart(c, (box[0], mid + 2, box[2], box[3]),
                           [(p[0], vpd(p[1], p[2], leaf_offset(p[3]))) for p in pts if p[1] is not None and p[2] is not None],
                           lights, now, span, C["vpd"], "VPD 12 h", 2, None,
                           target=[(p[0], p[4]) for p in pts if len(p) > 4 and p[4] is not None])

        self.cached(d, "zelt", (box[0], box[1], box[2] + 1, box[3] + 1), C["bg"], now, paint)

    def draw_verlauf(self, d, st, lamp, fan, lk, fk, now) -> None:
        fan_on = fan.get("online") is True and st is not None and st["age"] <= 30
        t_cur, rh_cur = (fan.get("temp_c"), fan.get("rh")) if fan_on else (None, None)
        v_cur = vpd(t_cur, rh_cur, leaf_offset(lamp.get("on") if lamp.get("online") is True else None)) if t_cur is not None and rh_cur is not None else None
        card = (st or {}).get("grow")
        span = self.range_h * 3600
        pts = [p for p in self.hist.shown() if now - span < p[0] <= now]
        lights = [(p[0], p[3]) for p in pts]
        series = {
            "temp": [(p[0], p[1]) for p in pts if p[1] is not None],
            "rh": [(p[0], p[2]) for p in pts if p[2] is not None],
            "vpd": [(p[0], vpd(p[1], p[2], leaf_offset(p[3]))) for p in pts if p[1] is not None and p[2] is not None],
            "ec": [(p[0], p[1]) for p in (card or {}).get("ec", [])],
        }
        # Zweite Linie (hellgrau): Außenluft bei °C/%rF, beim VPD die Schätzung der besten Lüfterstufe
        second = {
            "temp": [(p[0], p[5]) for p in pts if len(p) > 5 and p[5] is not None],
            "rh": [(p[0], p[6]) for p in pts if len(p) > 6 and p[6] is not None],
            "vpd": [(p[0], p[7]) for p in pts if len(p) > 7 and p[7] is not None],
        }
        out_now = (st or {}).get("outdoor") if isinstance((st or {}).get("outdoor"), dict) else {}
        fr = fan.get("fanreg") if isinstance(fan.get("fanreg"), dict) and fan["fanreg"].get("on") else {}
        best = fr.get("best") if isinstance(fr.get("best"), dict) else {}
        sub2 = {  # Text unten rechts in der Kachel
            "temp": f"außen {out_now['temp']:.1f}" if out_now.get("temp") is not None else None,
            "rh": f"außen {out_now['rh']:.0f}" if out_now.get("rh") is not None else None,
            "vpd": f"best {best['vpd']:.2f}" if best.get("vpd") is not None else None,
        }
        unit_ec = ec_unit_label((card or {}).get("unit"))
        ec_digits = 2 if (card or {}).get("unit", "mS/cm") == "mS/cm" else 0
        meta = {  # Titel, Einheit, Stellen, Farbe, aktueller Wert
            "temp": ("Temperatur", "°C", 1, C["temp"], t_cur),
            "rh": ("Luftfeuchte", "%", 1, C["rh"], rh_cur),
            "vpd": ("VPD", "kPa", 2, C["vpd"], v_cur),
            "ec": ("EC Gießen", unit_ec, ec_digits, C["ec"], series["ec"][-1][1] if series["ec"] else None),
        }

        # Kopf wie die Handy-Übersicht: Grow-Zeile, darunter 4 Werte (innen groß, außen/Bestwert klein) – Tippen
        # wählt den großen Verlauf. Unten eine Zeile Abluft/Lampe.
        title, detail = grow_line(card, now)
        line = f"{title}  ·  {detail}" if title else detail
        d.text((10, TOP), fit(d, line, F["xs"], W - 20), font=F["xs"], fill=C["fg"] if card else C["mut"])
        vpd_label = "VPD"
        if best.get("vpd") is not None:
            sub2["vpd"] = f"{best['level']} % → {best['vpd']:.2f}"
            vpd_label = "VPD · gemessen" if best.get("src") == "measured" else "VPD · Schätzung"
        top = TOP + 18
        vh = 58
        cw = (W - 12 - 3 * 4) / 4
        for i, key in enumerate(("temp", "rh", "vpd", "ec")):
            label, unit, digits, color, cur = meta[key]
            x0 = 6 + i * (cw + 4)
            box = (int(x0), top, int(x0 + cw), top + vh)
            sel = self.metric == key
            d.rounded_rectangle(box, radius=9, fill=C["card2"] if sel else C["card"])
            if sel:
                d.rounded_rectangle((box[0] + 14, box[3] - 3, box[2] - 14, box[3]), radius=1, fill=color)
            cx = (box[0] + box[2]) / 2
            val = "–" if cur is None else f"{cur:.{digits}f}"
            vw = d.textlength(val, font=F["l"])
            uw = d.textlength(unit, font=F["xs"])
            vx = cx - (vw + 2 + uw) / 2
            d.text((vx, top + 21), val, font=F["l"], fill=color, anchor="ls")
            d.text((vx + vw + 2, top + 21), unit, font=F["xs"], fill=color, anchor="ls")
            if key == "ec":  # EC vom letzten Gießen: gemessen, sonst Soll aus dem Düngerrechner
                last_ec = ((card or {}).get("ec") or [[0, 0, 0]])[-1]
                kind_ec = "Soll" if len(last_ec) > 2 and last_ec[2] == 1 else "gemessen"
                sub = f"{kind_ec} · vor {ago(series['ec'][-1][0], now)}" if series["ec"] else "kein Gießen mit EC"
                sub_col = C["mut"]
            else:
                sub, sub_col = (sub2.get(key), C["out"]) if sub2.get(key) else ("", C["mut"])
            d.text((cx, top + 32), fit(d, vpd_label if key == "vpd" else label, F["xs"], cw - 6), font=F["xs"], fill=C["mut"], anchor="mm")
            if sub:
                d.text((cx, top + 45), fit(d, sub, F["xs"], cw - 6), font=F["xs"], fill=sub_col, anchor="mm")

            def choose(_x, _y, k=key):
                self.detail = k != self.metric  # nochmal auf die gewählte Kachel → zurück zu allen Graphen
                self.metric, self.cursor = k, None

            self.buttons.append((box, choose))

        # Unten: Abluft + Lampe in einer Zeile (wie Ventilator-Kachel/Lampenzeile der App)
        bottom = H - TABS - 28
        lamp_w = 0
        parts = []
        if fan.get("online") is True:
            grow_fan(d, 20, bottom + 14, 12, self.fan_angle, (fan.get("rpm") or 0) > 0, fan.get("level"), C["bg"])
            ftxt = f"{fan.get('level', '–')} %"
            if fan.get("rpm"):
                ftxt += f" · {fan['rpm']} U/min"
            if fr:
                ph = {"measure": "misst", "search": "sucht", "hold": "hält", "dusk": "Licht geht aus", "dawn": "Licht geht an"}.get(fr.get("phase") or "", "")
                ftxt += f" · Regelung {ph}".rstrip()
            parts.append((ftxt, C["fg"]))
        if lamp.get("online") is True:
            parts.append((f"Lampe {'an ' + str(lamp.get('level', '–')) + ' %' if lamp.get('on') else 'aus'}",
                          C["warn"] if lamp.get("on") else C["mut"]))
            lamp_w = 62
            grow_lamp(d, (W - 8 - lamp_w, bottom + 1, W - 8, H - TABS - 1), lamp.get("on") is True, lamp.get("level"), now, C["bg"])
        x = 38 if fan.get("online") is True else 10
        for i, (txt, col) in enumerate(parts):
            if i:
                d.text((x, bottom + 14), "·", font=F["xs"], fill=C["mut"], anchor="lm")
                x += 12
            txt = fit(d, txt, F["xs"], W - 14 - lamp_w - x)
            d.text((x, bottom + 14), txt, font=F["xs"], fill=col, anchor="lm")
            x += d.textlength(txt, font=F["xs"]) + 6
        bottom -= 3
        top += vh + 4

        label, unit, digits, color, _cur = meta[self.metric]
        box = (6, top, W - 6, bottom)
        cur = self.cursor if self.cursor and self.cursor[1] > now else None
        if self.metric == "ec":
            pts_ec = series["ec"]
            t0 = pts_ec[0][0] if pts_ec else now - 7 * 86400
            ec_span = max(now - t0, 86400) * 1.04
            empty = "Noch kein Gießen mit EC (App: Düngerrechner)" if card else "Kein Grow zugeordnet"
            self.big_chart(d, box, pts_ec, [], now, ec_span, color, f"EC beim Gießen ({unit})", digits, cur,
                           dots=True, gap_s=None, empty=empty, date_axis=True)
        else:
            vals = [v for _, v in series[self.metric]]
            avg = f" Ø {sum(vals) / len(vals):.{digits}f}" if vals else ""
            kind = tg.phase_kind((card or {}).get("phase"))
            va = fan.get("vpd_auto") or {}
            vt = va.get("target") if va.get("on") else None
            if vt is None:
                vt = tg.vpd_curve(kind, tg.days_in_phase(card, now))
            band = tg.climate_band(kind, self.metric, vt)
            # Aktuelles VPD-Ziel (danach regelt die Abluft rF-Max) als gestrichelte Linie + im Titel
            target = fan.get("vpd_min") if self.metric == "vpd" else None
            title = f"{label}{avg}" + (f" · Ziel {target:.2f}" if target is not None else "")
            # Ziel-Verlauf: aus den Punkten (was wann galt); ohne gespeichertes Ziel nur die letzten Minuten = aktuelles Ziel
            tline = [(p[0], p[4]) for p in pts if len(p) > 4 and p[4] is not None] if self.metric == "vpd" else []
            if target is not None:
                tline = tline or [(now - span * 0.08, target)]
                tline.append((now, target))
            sec = second.get(self.metric) or []
            self.big_chart(d, box, series[self.metric], lights, now, span, color, title, digits, cur, band=band, target=tline,
                           second=sec, second_label=("grau: beste Stufe" if self.metric == "vpd" else "grau: außen"))
            # Zeitraum oben rechts im Verlauf
            for i, hrs in enumerate((24, 12, 6)):
                bx1 = box[2] - 6 - i * 42
                b = (bx1 - 38, box[1] + 4, bx1, box[1] + 28)
                sel = self.range_h == hrs
                self.button(d, b, f"{hrs}h", lambda _x, _y, h=hrs: setattr(self, "range_h", h) or setattr(self, "cursor", None),
                            fill=C["card2"] if sel else C["btn"], f="xs" if not sel else "sb", color=C["ok"] if sel else C["fg"])

    def big_chart(self, d, box, pts, lights, now, span, color, title, digits, cursor, *, dots=False, gap_s=GAP_S,
                  empty="Verlauf wird gesammelt …", date_axis=False, band=None, target=None, second=None, second_label="") -> None:
        x0, y0, x1, y1 = box
        d.rounded_rectangle(box, radius=9, fill=C["card"])
        d.text((x0 + 8, y0 + 8), fit(d, title, F["sb"], x1 - x0 - 146), font=F["sb"], fill=color)  # rechts: Zeitraum-Knöpfe
        gx0, gx1, gy0, gy1 = x0 + 8, x1 - 40, y0 + 34, y1 - 20

        def gx(t):
            return gx0 + (t - (now - span)) / span * (gx1 - gx0)

        for (t, on), (t2, _) in zip(lights, lights[1:] + [(now, None)]):
            if on == 1 and t2 - t < GAP_S:
                d.rectangle((gx(t), gy0, gx(t2), gy1), fill=C["light"])
        for frac in (0.25, 0.5, 0.75):
            x = gx0 + frac * (gx1 - gx0)
            d.line((x, gy0, x, gy1), fill=C["grid"])
        fmt = (lambda t: time.strftime("%d.%m.", time.localtime(t))) if date_axis else (lambda t: time.strftime("%H:%M", time.localtime(t)))
        for frac, anchor in ((0, "la"), (0.5, "ma"), (1, "ra")):
            d.text((gx0 + frac * (gx1 - gx0), gy1 + 4), fmt(now - span + frac * span), font=F["xs"], fill=C["mut"], anchor=anchor)
        if len(pts) < (1 if dots else 2):
            d.text(((gx0 + gx1) / 2, (gy0 + gy1) / 2), empty, font=F["s"], fill=C["mut"], anchor="mm")
            return
        vals = [v for _, v in pts]
        lo, hi = min(vals), max(vals)
        if band:  # Optimalband sichtbar halten
            lo, hi = min(lo, band[0]), max(hi, band[1])
        if target:
            lo, hi = min(lo, min(v for _, v in target)), max(hi, max(v for _, v in target))
        if second:
            lo, hi = min(lo, min(v for _, v in second)), max(hi, max(v for _, v in second))
        pad = max((hi - lo) * 0.1, 0.5 * 10 ** -digits * 5, abs(hi) * 0.02)
        lo, hi = lo - pad, hi + pad

        def gy(v):
            return gy1 - (v - lo) / (hi - lo) * (gy1 - gy0)

        if band:  # Optimalband nur in der Lichtphase (die Zielwerte gelten bei Licht)
            for (t, on), (t2, _) in zip(lights, lights[1:] + [(now, None)]):
                if on == 1 and t2 - t < GAP_S:
                    d.rectangle((gx(t), gy(band[1]), gx(t2), gy(band[0])), fill=C["band"])

        if target:  # Ziellinie gestrichelt, als Treppe über die Zeit
            for (t, v), (t2, _v2) in zip(target, target[1:] + [(now, None)]):
                if t2 - t > GAP_S and t2 != now:
                    continue  # Lücke im Verlauf
                ty = gy(v)
                x, xe = max(gx0, gx(t)), min(gx1, gx(t2))
                while x < xe:
                    d.line((x, ty, min(x + 6, xe), ty), fill=C["fg"], width=2)
                    x += 10
            # aktueller Zielwert am rechten Ende der Linie
            d.text((gx1 + 3, gy(target[-1][1])), f"{target[-1][1]:.2f}", font=F["xs"], fill=C["fg"], anchor="lm")
        if second:  # zweite Linie (außen / Schätzung) dünn, hinter der Hauptlinie
            seg2, prev2 = [], None
            for t, v in second:
                if prev2 is not None and t - prev2 > GAP_S:
                    if len(seg2) > 1:
                        d.line(seg2, fill=C["out"], width=2)
                    seg2 = []
                seg2.append((gx(t), gy(v)))
                prev2 = t
            if len(seg2) > 1:
                d.line(seg2, fill=C["out"], width=2)
            if second_label:
                d.text((gx0 + 2, gy1 - 2), second_label, font=F["xs"], fill=C["out"], anchor="ld")
        seg, prev = [], None
        for t, v in pts:
            if gap_s is not None and prev is not None and t - prev > gap_s:
                if len(seg) > 1:
                    d.line(seg, fill=color, width=3)
                seg = []
            seg.append((gx(t), gy(v)))
            prev = t
        if len(seg) > 1:
            d.line(seg, fill=color, width=3 if not dots else 2)
        if dots:
            for t, v in pts:
                d.ellipse((gx(t) - 3, gy(v) - 3, gx(t) + 3, gy(v) + 3), fill=color)
        ty = gy(target[-1][1]) if target else None  # Zielbeschriftung hat Vorrang vor Max/Min
        if ty is None or ty - gy0 > 20:
            d.text((x1 - 6, gy0), f"{max(vals):.{digits}f}", font=F["xs"], fill=C["mut"], anchor="ra")
        if ty is None or gy1 - ty > 20:
            d.text((x1 - 6, gy1), f"{min(vals):.{digits}f}", font=F["xs"], fill=C["mut"], anchor="rd")

        def pick(x, _y):
            self.cursor = (min(1, max(0, (x - gx0) / (gx1 - gx0))), time.time() + 15)

        self.buttons.insert(0, ((gx0, gy0, gx1, gy1), pick))  # hinter den Zeitraum-Knöpfen
        if cursor:
            t_at = now - span + cursor[0] * span
            near = min(pts, key=lambda p: abs(p[0] - t_at))
            if dots or abs(near[0] - t_at) < GAP_S:
                cx = gx(near[0])
                d.line((cx, gy0, cx, gy1), fill=C["fg"], width=1)
                d.ellipse((cx - 5, gy(near[1]) - 5, cx + 5, gy(near[1]) + 5), fill=color)
                txt = f"{near[1]:.{digits}f} · {fmt(near[0])}"
                tw = d.textlength(txt, font=F["sb"])
                tx = min(max(cx - tw / 2, gx0), gx1 - tw)
                d.rectangle((tx - 3, gy0, tx + tw + 3, gy0 + 17), fill=C["card2"])
                d.text((tx, gy0 + 1), txt, font=F["sb"], fill=C["fg"])

    # ─── Reiter Abluft ──
    def draw_luefter(self, d, st, lamp, fan, lk, fk, now) -> None:
        if fan.get("online") is not True:
            self.offline(d, "Abluft nicht erreichbar")
            return
        auto = fan.get("auto_cfg") or {"t_min": -18, "t_max": 38, "rh_min": 40, "rh_max": 60}
        va = fan.get("vpd_auto") or {}
        kind = va.get("phase")
        base = {"level": fan.get("level") or 25, **auto, "vpd_on": fan.get("vpd_min") is not None,
                "vpd": fan.get("vpd_min") if fan.get("vpd_min") is not None else 0.8,
                "auto_on": va.get("on") is True, "ramp": dict(va.get("ramp") or tg.RAMP_DEFAULT)}
        dr = self.draft.get("fan") or base
        # Links: Zustand
        lp = (6, TOP + 6, 150, H - TABS - 6)
        self.panel(d, lp)
        cx = (lp[0] + lp[2]) / 2
        lvl = fan.get("level")
        fr = fan.get("fanreg") if isinstance(fan.get("fanreg"), dict) and fan["fanreg"].get("on") else None
        mode = "Handbetrieb" if fan.get("mode") == "cmd" else ("Automatik" if fan.get("on") else "Standby")
        if fr and mode != "Handbetrieb":
            mode = {"search": "Regelung: sucht", "hold": "Regelung: hält"}.get(fr.get("phase"), "Regelung: misst")
        spinning = (fan.get("rpm") or 0) > 0
        grow_fan(d, cx, lp[1] + 52, 44, self.fan_angle, spinning, lvl, C["card"], (fr["min"], fr["max"]) if fr and "min" in fr and "max" in fr else None)
        d.text((cx, lp[1] + 111), f"{lvl} %" if lvl is not None else "–", font=F["l"], fill=C["ok"] if spinning else C["mut"], anchor="mm")
        d.text((cx, lp[1] + 131), f"{fan.get('rpm') or 0} U/min", font=F["s"], fill=C["fg"], anchor="mm")
        d.text((cx, lp[1] + 150), mode, font=F["sb"], fill=C["warn"] if mode == "Handbetrieb" else C["ok"], anchor="mm")
        t, rh = fan.get("temp_c"), fan.get("rh")
        d.text((cx, lp[1] + 180), f"{t:.1f} °C" if t is not None else "– °C", font=F["sb"], fill=C["temp"], anchor="mm")
        d.text((cx, lp[1] + 200), f"{rh:.1f} % rF" if rh is not None else "– % rF", font=F["sb"], fill=C["rh"], anchor="mm")
        # Rechts: Einstellungen
        x0 = 156
        y = TOP + 6
        self.stepper(d, x0, y, "Stufe", f"{dr['level']} %", self.edit("fan", base, "level", -5, 25, 100),
                     self.edit("fan", base, "level", 5, 25, 100))
        if dr["vpd_on"]:
            self.auto_row(d, x0, y + STEP, base, dr, kind)
        else:
            self.stepper(d, x0, y + STEP, "Feuchte max.", f"{dr['rh_max']} %", self.edit("fan", base, "rh_max", -1, dr["rh_min"] + 2, 95),
                         self.edit("fan", base, "rh_max", 1, dr["rh_min"] + 2, 95))
        self.stepper(d, x0, y + 2 * STEP, "Temp. max.", f"{dr['t_max']} °C", self.edit("fan", base, "t_max", -1, dr["t_min"] + 2, 45),
                     self.edit("fan", base, "t_max", 1, dr["t_min"] + 2, 45))
        yv = y + 3 * STEP
        r = W - 6
        d.rounded_rectangle((x0, yv, r, yv + ROW), radius=9, fill=C["card"])

        def toggle(_x, _y):
            cur = dict(self.draft.get("fan") or base)
            cur["vpd_on"] = not cur["vpd_on"]
            self.draft["fan"] = cur
            self.draft_at = time.time()

        sw = (x0 + 8, yv + 9, x0 + 52, yv + 31)
        d.rounded_rectangle(sw, radius=11, fill=C["ok"] if dr["vpd_on"] else C["dis"])
        kx = sw[2] - 20 if dr["vpd_on"] else sw[0] + 2
        d.ellipse((kx, sw[1] + 2, kx + 18, sw[3] - 2), fill=C["fg"])
        self.buttons.append(((x0, yv, r - 162, yv + ROW), toggle))
        d.text((x0 + 60, yv + ROW / 2), "VPD", font=F["s"], fill=C["fg"], anchor="lm")
        if dr["vpd_on"]:
            manual = not dr["auto_on"]
            shown = dr["vpd"] if manual or va.get("target") is None else va["target"]
            self.button(d, (r - 158, yv + 3, r - 116, yv + ROW - 3), "−", self.edit("fan", base, "vpd", -0.05, 0.4, 1.6, 2),
                        active=manual, f="l")
            d.text((r - 79, yv + ROW / 2), f"≥ {shown:.2f}", font=F["mb"], fill=C["vpd"], anchor="mm")
            self.button(d, (r - 43, yv + 3, r - 3, yv + ROW - 3), "+", self.edit("fan", base, "vpd", 0.05, 0.4, 1.6, 2),
                        active=manual, f="l")
        else:
            d.text((r - 79, yv + ROW / 2), "aus", font=F["mb"], fill=C["mut"], anchor="mm")

        def send():
            reqs = []
            if dr["level"] != base["level"]:
                reqs.append({"action": "level", "device_key": fk, "value": dr["level"]})
            lim = {**auto, "t_max": dr["t_max"]}
            if not dr["vpd_on"]:
                lim["rh_max"] = dr["rh_max"]  # bei VPD-Steuerung führt die Bridge rF-Max selbst
            if lim != auto:
                reqs.append({"action": "auto", "device_key": fk, "params": lim})
            if dr["vpd_on"] != base["vpd_on"] or (dr["vpd_on"] and not dr["auto_on"] and dr["vpd"] != base["vpd"]):
                reqs.append({"action": "vpd", "device_key": fk, "params": {"vpd_min": dr["vpd"] if dr["vpd_on"] else None}})
            if dr["auto_on"] != base["auto_on"] or dr["ramp"] != base["ramp"] or (dr["auto_on"] and reqs and reqs[-1]["action"] == "vpd"):
                reqs.append({"action": "vpd_auto", "device_key": fk, "params": {"on": dr["auto_on"], "ramp": dr["ramp"]}})
            self.draft.pop("fan", None)
            self.submit("Abluft", reqs)

        hint = f"Hochschalten ab {auto['rh_max']} % rF oder {auto['t_max']} °C"
        if base["vpd_on"] and base["auto_on"]:
            if va.get("target") is None:
                hint = "Automatik: keine Phase aus der App – Ziel bleibt"
            elif va.get("end") is not None:
                hint = (f"Auto {va['target']:.2f} kPa · steigt bis {time.strftime('%d.%m.', time.localtime(va['end_t']))} "
                        f"auf {va['end']:.2f}")
            else:
                hint = f"Auto {va['target']:.2f} kPa · Ziel der Phase erreicht"
            if va.get("floor") is not None and va.get("target") is not None:
                hint += f" · mind. {va['floor']:.2f}"
        if fr:
            hint = f"Regelung {fr.get('min')}–{fr.get('max')} % · {fr.get('reason') or 'startet'}"
            last = fr.get("last") if isinstance(fr.get("last"), dict) else None
            if last and isinstance(last.get("t"), (int, float)):
                hint += f" · zuletzt {time.strftime('%H:%M', time.localtime(last['t']))} {last.get('from')}→{last.get('to')} %"
        self.bottom_row(d, x0, "fan", dr != base, send, hint)

    def auto_row(self, d, x0, y, base, dr, kind) -> None:
        """VPD-Ziel automatisch nach Phase: Schalter + Rampenlänge der aktuellen Phase (Tage)."""
        r = W - 6
        d.rounded_rectangle((x0, y, r, y + ROW), radius=9, fill=C["card"])

        def toggle(_x, _y):
            cur = dict(self.draft.get("fan") or base)
            cur["auto_on"] = not cur["auto_on"]
            self.draft["fan"] = cur
            self.draft_at = time.time()

        sw = (x0 + 8, y + 9, x0 + 52, y + 31)
        d.rounded_rectangle(sw, radius=11, fill=C["ok"] if dr["auto_on"] else C["dis"])
        kx = sw[2] - 20 if dr["auto_on"] else sw[0] + 2
        d.ellipse((kx, sw[1] + 2, kx + 18, sw[3] - 2), fill=C["fg"])
        self.buttons.append(((x0, y, r - 162, y + ROW), toggle))
        d.text((x0 + 60, y + 4), "Nach Phase", font=F["s"], fill=C["fg"])
        has_ramp = kind in tg.VPD_CURVES
        d.text((x0 + 60, y + 23), f"Rampe {tg.KIND_LABEL.get(kind, '–')}" if has_ramp else "Phase unbekannt",
               font=F["xs"], fill=C["mut"])

        def ramp(delta):
            def fn(_x, _y):
                cur = dict(self.draft.get("fan") or base)
                cur["ramp"] = tg.clamp_ramp({**cur["ramp"], kind: cur["ramp"][kind] + delta})
                self.draft["fan"] = cur
                self.draft_at = time.time()
            return fn

        on = dr["auto_on"] and has_ramp
        self.button(d, (r - 158, y + 3, r - 116, y + ROW - 3), "−", ramp(-7) if on else None, active=on, f="l")
        d.text((r - 79, y + ROW / 2), f"{dr['ramp'][kind]} T" if has_ramp else "–", font=F["mb"],
               fill=C["fg"] if on else C["mut"], anchor="mm")
        self.button(d, (r - 43, y + 3, r - 3, y + ROW - 3), "+", ramp(7) if on else None, active=on, f="l")

    # ─── Reiter Lampe ──
    def draw_lampe(self, d, st, lamp, fan, lk, fk, now) -> None:
        if lamp.get("online") is not True:
            self.offline(d, "Lampe nicht erreichbar")
            return
        timer = lamp.get("timer_cfg") or {"start": "14:00", "minutes": 1200}
        ramp = lamp.get("ramp_cfg") or {"rise": 0, "set": 0, "level": 36}
        h, m = (int(x) for x in timer["start"].split(":"))
        start = h * 60 + m
        end = (start + timer["minutes"]) % 1440
        dr = self.draft.get("lamp") or ramp
        # Links: Zustand
        lp = (6, TOP + 6, 150, H - TABS - 6)
        self.panel(d, lp)
        cx = (lp[0] + lp[2]) / 2
        on = lamp.get("on") is True
        lvl = lamp.get("level")
        grow_lamp(d, (lp[0] + 10, lp[1] + 6, lp[2] - 10, lp[1] + 94), on, lvl, now, C["card"])
        d.text((cx, lp[1] + 108), f"{lvl} %" if on and lvl is not None else "AUS", font=F["l"],
               fill=C["warn"] if on else C["mut"], anchor="mm")
        d.text((cx, lp[1] + 128), "Helligkeit" if on else "Dunkelphase", font=F["xs"], fill=C["mut"], anchor="mm")
        manual = lamp.get("mode") != "auto"
        d.text((cx, lp[1] + 150), "Handbetrieb" if manual else "Zeitschaltung", font=F["sb"],
               fill=C["warn"] if manual else C["ok"], anchor="mm")
        d.text((cx, lp[1] + 172), f"{timer['start']}–{end // 60:02d}:{end % 60:02d} · {timer['minutes'] / 60:g} h",
               font=F["xs"], fill=C["mut"], anchor="mm")
        # DLI (Schätzung wie in der App; folgt dem Entwurf, damit man die Wirkung vor dem Übernehmen sieht)
        card = (st or {}).get("grow") or {}
        kind = tg.phase_kind(card.get("phase"))
        dli = tg.dli_estimate(card.get("ppf") or 0, card.get("area_m2") or 0, timer["minutes"], dr["level"], dr["rise"], dr["set"])
        goal = tg.DLI_TARGET.get(kind or "")
        if dli is None:
            d.text((cx, lp[1] + 194), "DLI: –", font=F["sb"], fill=C["mut"], anchor="mm")
            d.text((cx, lp[1] + 212), "Zeltgröße im Grow fehlt", font=F["xs"], fill=C["mut"], anchor="mm")
        else:
            ok = goal is None or goal[0] <= dli <= goal[1]
            d.text((cx, lp[1] + 194), f"DLI ≈ {dli:.1f}".replace(".", ","), font=F["mb"], fill=C["ok"] if ok else C["warn"], anchor="mm")
            d.text((cx, lp[1] + 212), (f"Ziel {goal[0]}–{goal[1]} · " if goal else "") + "geschätzt", font=F["xs"],
                   fill=C["mut"], anchor="mm")
        # Rechts: Einstellungen + 24-h-Lichtband
        x0 = 156
        y = TOP + 6
        self.stepper(d, x0, y, "Ziel-Helligkeit", f"{dr['level']} %", self.edit("lamp", ramp, "level", -2, 10, 100),
                     self.edit("lamp", ramp, "level", 2, 10, 100))
        self.stepper(d, x0, y + STEP, "Sonnenaufgang", f"{dr['rise']} min" if dr["rise"] else "aus",
                     self.edit("lamp", ramp, "rise", -5, 0, 120), self.edit("lamp", ramp, "rise", 5, 0, 120))
        self.stepper(d, x0, y + 2 * STEP, "Sonnenunterg.", f"{dr['set']} min" if dr["set"] else "aus",
                     self.edit("lamp", ramp, "set", -5, 0, 120), self.edit("lamp", ramp, "set", 5, 0, 120))
        self.light_band(d, (x0, y + 3 * STEP, W - 6, y + 3 * STEP + ROW + 8), start, timer["minutes"], dr, now)

        def send():
            self.draft.pop("lamp", None)
            self.submit("Lampe", [{"action": "ramp", "device_key": lk, "params": dr}])

        self.bottom_row(d, x0, "lamp", dr != ramp, send, "Zeitplan (Licht an/aus) wird in der App eingestellt")

    def light_band(self, d, box, start: int, minutes: int, ramp: dict, now: float) -> None:
        """24 h als Band: Licht (gelb, mit Rampen), Dunkel, Strich = jetzt."""
        x0, y0, x1, y1 = box
        d.rounded_rectangle(box, radius=9, fill=C["card"])
        bx0, bx1, by0, by1 = x0 + 10, x1 - 10, y0 + 8, y0 + 26
        dark, lit = C["card2"], C["warn"]
        n = int(bx1 - bx0)
        for i in range(n):
            minute = i / n * 1440
            rel = (minute - start) % 1440
            if rel >= minutes:
                f = 0.0
            else:
                f = 1.0
                if ramp.get("rise") and rel < ramp["rise"]:
                    f = rel / ramp["rise"]
                if ramp.get("set") and rel > minutes - ramp["set"]:
                    f = min(f, (minutes - rel) / ramp["set"])
                f = 0.25 + 0.75 * f
            col = tuple(int(dark[k] + (lit[k] - dark[k]) * f) for k in range(3))
            d.line((bx0 + i, by0, bx0 + i, by1), fill=col)
        lt = time.localtime(now)
        xn = bx0 + (lt.tm_hour * 60 + lt.tm_min) / 1440 * n
        d.line((xn, by0 - 3, xn, by1 + 3), fill=C["fg"], width=2)
        for hh in (0, 6, 12, 18, 24):
            d.text((bx0 + hh / 24 * n, by1 + 3), f"{hh}", font=F["xs"], fill=C["mut"], anchor="ma" if 0 < hh < 24 else ("la" if hh == 0 else "ra"))

    # ─── Reiter System ──
    def draw_system(self, d, st, lamp, fan, lk, fk, now) -> None:
        if now - self._ip[1] > 60:
            try:
                self._ip = (subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=2).stdout.split()[0], now)
            except Exception:  # noqa: BLE001
                self._ip = ("–", now)

        def dev_txt(x: dict) -> tuple[str, tuple]:
            if not x.get("linked"):
                return "getrennt", C["bad"]
            rssi = x.get("rssi")
            return (f"ok · {rssi} dBm" if rssi is not None else "ok"), C["ok"]

        alive = st is not None and st["age"] < 30
        cloud = st.get("cloud_age_s") if st else None
        left = [
            ("Bridge", ("läuft", C["ok"]) if alive else ("keine Daten", C["bad"])),
            ("Cloud", (f"vor {cloud} s", C["ok"] if cloud < 120 else C["warn"]) if cloud is not None else ("–", C["mut"])),
            ("Gekoppelt", ("ja", C["ok"]) if st and st.get("claimed") else ("nein", C["warn"])),
            ("Lampe", dev_txt(lamp)),
            ("Abluft", dev_txt(fan)),
        ]
        right = [
            ("Adresse", (self._ip[0], C["fg"])),
            ("CPU", (pi_temp(), C["fg"])),
            ("Laufzeit", (uptime(), C["fg"])),
            ("Alarme", ("ntfy an", C["ok"]) if (st or {}).get("ntfy") else ("aus", C["mut"])),
            ("Pause", ("Bluetooth frei", C["warn"]) if (st or {}).get("paused") else ("nein", C["fg"])),
        ]
        half = (W - 18) / 2
        for i, (title, rows) in enumerate((("Verbindung", left), ("Pi", right))):
            bx0 = 6 + i * (half + 6)
            box = (bx0, TOP + 6, bx0 + half, TOP + 152)
            self.panel(d, box, title)
            yy = TOP + 30
            for k, (v, col) in rows:
                d.text((bx0 + 10, yy), k, font=F["s"], fill=C["mut"])
                d.text((bx0 + half - 10, yy), fit(d, v, F["sb"], half - 90), font=F["sb"], fill=col, anchor="ra")
                yy += 24
        if (st or {}).get("ntfy"):
            d.text((10, TOP + 160), f"ntfy-Thema: {st['ntfy']}", font=F["xs"], fill=C["mut"])

        def recal(_x, _y):
            self.cal_raws = []

        y = H - TABS - 44
        self.button(d, (W / 2 + 3, y, W - 6, y + 38), "Touch einmessen", recal, f="sb")
        if (st or {}).get("ntfy"):
            self.button(d, (6, y, W / 2 - 3, y + 38), "Test-Alarm",
                        lambda _x, _y: self.submit("Test-Alarm", [{"action": "ntfy_test"}]), active=not self.busy, f="sb")


def grow_lamp(d, box, on: bool, level: float | None, now: float, bg) -> None:
    """Pflanzenlampe: Leuchtbalken mit LEDs. An → Lichtkegel (Helligkeit nach Stufe), sanftes Pulsieren und
    fallende Lichtpunkte; aus → nur das dunkle Gehäuse, keine Bewegung."""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    cx = (x0 + x1) / 2
    now = int(now * LAMP_FPS) / LAMP_FPS
    mix = lambda a, b, f: tuple(int(a[k] + (b[k] - a[k]) * max(0.0, min(1.0, f))) for k in range(3))  # noqa: E731
    bar = max(4, min(12, int(h * 0.13)))  # Gehäusehöhe
    cord = max(2, min(12, int(h * 0.1)))
    by = y0 + cord
    half = w * 0.32
    top = by + bar + 1
    lvl = max(0.0, min(1.0, (level or 0) / 100))
    if on:
        power = (0.3 + 0.35 * lvl) * (1 + 0.12 * math.sin(now * 2.2))
        n = max(1, int(y1 - top))
        for i in range(n):  # Lichtkegel: nach unten breiter und schwächer
            f = i / n
            hw = half + (w / 2 - half) * f
            d.line((cx - hw, top + i, cx + hw, top + i), fill=mix(bg, C["warn"], power * (1 - f) ** 1.3))
        count = max(3, int(w / 11))
        for k in range(count):  # Lichtpunkte
            p = (now * (0.35 + 0.05 * (k % 3)) + k * 0.618) % 1
            spread = (k + 0.5) / count * 2 - 1
            px = cx + spread * (half + (w / 2 - half) * p) * 0.92
            py = top + p * (n - 2)
            rad = 1 if h > 50 else 0.5
            d.ellipse((px - rad, py - rad, px + rad, py + rad), fill=mix(bg, (255, 244, 200), (1 - p) * (0.5 + 0.5 * lvl)))
    metal = (150, 160, 155) if on else C["dis"]
    d.line((cx - half * 0.6, y0, cx - half * 0.6, by), fill=metal)
    d.line((cx + half * 0.6, y0, cx + half * 0.6, by), fill=metal)
    d.rounded_rectangle((cx - half, by, cx + half, by + bar), radius=2, fill=metal)
    leds = max(5, int(half * 2 / 7))
    for k in range(leds):
        lx = cx - half + (k + 0.5) * 2 * half / leds
        d.rectangle((lx - 1, by + bar - 1, lx + 1, by + bar), fill=(255, 244, 200) if on else C["card"])


@lru_cache(maxsize=128)
def fan_blades(size: int, step: int, col: tuple, hub: tuple, bg: tuple) -> Image.Image:
    """Laufrad mit 5 Flügeln, 3-fach gezeichnet und verkleinert (glatte Kanten). step: Drehung in 3°-Schritten."""
    n = size * 3
    img = Image.new("RGB", (n, n), bg)
    d = ImageDraw.Draw(img)
    c, rr = n / 2, n / 2
    # Flügelform (Radius, Winkel in °): vorne rund, hinten schmal – wie das Rad in der App
    shape = [(0.12, -20), (0.45, -24), (0.8, -14), (0.97, 4), (0.96, 22), (0.75, 24), (0.45, 16), (0.12, 30)]
    for b in range(5):
        a0 = b * 72 + step * 3
        d.polygon([(c + rr * f * math.cos(math.radians(a0 + a)), c + rr * f * math.sin(math.radians(a0 + a))) for f, a in shape], fill=col)
    h = rr * 0.2
    d.ellipse((c - h, c - h, c + h, c + h), fill=hub)
    return img.resize((size, size), Image.LANCZOS)


def grow_fan(d, cx: float, cy: float, r: int, angle: float, on: bool, level: float | None, bg, span: tuple | None = None) -> None:
    """Ventilator im Stufen-Ring; span = Regelbereich (min, max) als blasser Bogen."""
    size = int(r * 1.62)
    img = fan_blades(size, int(angle % 72 / 3), C["out"] if on else C["dis"], C["fg"] if on else C["mut"], bg)
    d._image.paste(img, (int(cx - size / 2), int(cy - size / 2)))
    box = (cx - r, cy - r, cx + r, cy + r)
    wd = max(2, r // 7)
    d.arc(box, 0, 360, fill=C["grid"], width=wd)
    if span:
        d.arc(box, -90 + 3.6 * span[0], -90 + 3.6 * span[1], fill=C["dis"], width=wd)
    if on and level:
        d.arc(box, -90, -90 + 3.6 * min(100, level), fill=C["ok"], width=wd)


def plant_stage(kind: str | None, weeks: float) -> tuple[float, float]:
    """(Größe 0..1, Reife der Buds 0..1) nach Phase und Wochen in der Phase."""
    if kind == "seedling":
        return min(0.4, 0.2 + 0.08 * weeks), 0.0
    if kind == "bloom":  # streckt sich noch, Buds bis Woche 8 voll
        return min(1.0, 0.86 + 0.05 * weeks), min(1.0, max(0.1, weeks / 8))
    if kind == "flush":
        return 1.0, 1.0
    return min(0.86, 0.4 + 0.075 * weeks), 0.0


def grow_plant(d, cx: float, gy: float, h: float, now: float, lit: bool, kind: str | None = None, weeks: float = 6.0) -> None:
    """Pflanze im Topf, wächst mit Phase und Woche, bekommt in der Blüte Buds; wiegt sich leicht, im Dunkeln gedämpft."""
    size, bud = plant_stage(kind, weeks)
    ripe = kind == "flush"
    dim = 1.0 if lit else 0.5
    shade = lambda c, f=1.0: tuple(min(255, int(v * f * dim)) for v in c)  # noqa: E731
    leaf = (150, 160, 70) if ripe else (70, 170, 95)
    sway = math.sin(int(now * LAMP_FPS) / LAMP_FPS * 1.3) * 2 * size
    lw = 0.45 + 0.55 * size  # Blattgröße
    stems = ((0, 1.0),) if size < 0.38 else ((0, 1.0), (-28, 0.72), (28, 0.75)) if size < 0.55 else (
        (-28, 0.72), (28, 0.75), (-14, 0.88), (15, 0.9), (0, 1.0))
    for n, (off0, s) in enumerate(stems):
        off, hs = off0 * (0.35 + 0.65 * size), h * size * s
        top, x = gy - hs, cx + off + sway * s
        d.line((cx + off * 0.35, gy, x, top), fill=shade((60, 120, 70)), width=2)
        for j in range(4):
            f = 0.3 + 0.2 * j
            y, w, xx = gy - hs * f, (17 - 2.8 * j) * s * lw, cx + off * (0.35 + 0.65 * f) + sway * s * f
            for sg in (-1, 1):
                d.polygon([(xx, y), (xx + sg * w * 0.55, y - 6 * lw), (xx + sg * w, y - 1), (xx + sg * w * 0.5, y + 3 * lw)],
                          fill=shade(leaf, 0.72 + 0.09 * j))
        if not bud:
            d.ellipse((x - 3 * lw, top - 5 * lw, x + 3 * lw, top + 4 * lw), fill=shade((120, 205, 125)))
            continue
        # Bud: von der Spitze nach unten, wird mit der Reife länger und dicker; helle Härchen, reif bernsteinfarben
        length, wide = (8 + 24 * bud) * s, (3 + 4.5 * bud) * s
        body = (190, 190, 105) if ripe else (150, 215, 130)
        k = max(2, int(length / 5))
        for i in range(k, -1, -1):
            q = i / k
            r, by = wide * (0.5 + 0.5 * math.sin(math.pi * (0.2 + 0.65 * q))), top - 4 + length * q
            d.ellipse((x - r, by - 4, x + r, by + 4), fill=shade(body, 0.8 + 0.2 * (i % 2)))
        for i in range(k + 1):  # feste Lage, nur mit der Pflanze bewegt
            hx, hy = x + wide * 0.75 * math.sin(i * 2.4 + n), top - 4 + length * i / k
            d.line((hx, hy, hx + 2 * math.cos(i * 1.7), hy - 2), fill=shade((235, 150, 60) if ripe or bud > 0.7 else (255, 245, 225)))
    d.polygon([(cx - 26, gy - 2), (cx + 26, gy - 2), (cx + 21, gy + 17), (cx - 21, gy + 17)], fill=shade((92, 74, 60)))


def icon(d, name: str, cx: float, cy: float, col) -> None:
    """Kleine Reiter-Symbole (ohne Symbol-Schrift)."""
    if name == "chart":
        for i, hgt in enumerate((6, 11, 15)):
            x = cx - 7 + i * 6
            d.rectangle((x, cy + 7 - hgt, x + 3, cy + 7), fill=col)
    elif name == "fan":
        d.ellipse((cx - 8, cy - 8, cx + 8, cy + 8), outline=col, width=2)
        for a in (90, 210, 330):
            r = math.radians(a)
            d.line((cx, cy, cx + 6 * math.cos(r), cy - 6 * math.sin(r)), fill=col, width=3)
    elif name == "bulb":
        d.ellipse((cx - 6, cy - 9, cx + 6, cy + 3), outline=col, width=2)
        d.rectangle((cx - 3, cy + 4, cx + 3, cy + 8), fill=col)
    elif name == "plant":
        d.line((cx, cy + 8, cx, cy - 4), fill=col, width=2)
        for sg in (-1, 1):
            d.polygon([(cx, cy + 4), (cx + sg * 5, cy - 2), (cx + sg * 9, cy - 1), (cx + sg * 6, cy + 4)], fill=col)
        d.polygon([(cx, cy - 1), (cx - 3, cy - 5), (cx, cy - 9), (cx + 3, cy - 5)], fill=col)
    elif name == "gear":
        for a in range(0, 360, 45):
            r = math.radians(a)
            d.line((cx + 5 * math.cos(r), cy + 5 * math.sin(r), cx + 9 * math.cos(r), cy + 9 * math.sin(r)), fill=col, width=3)
        d.ellipse((cx - 6, cy - 6, cx + 6, cy + 6), outline=col, width=3)


def pi_temp() -> str:
    try:
        return f"{int(Path('/sys/class/thermal/thermal_zone0/temp').read_text()) / 1000:.1f} °C"
    except (OSError, ValueError):
        return "–"


def uptime() -> str:
    try:
        s = float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return "–"
    return f"{int(s // 86400)} T {int(s % 86400 // 3600)} h" if s >= 86400 else f"{int(s // 3600)} h {int(s % 3600 // 60)} min"


# ─── Framebuffer ────────────────────────────────────────────────────────
def find_fb() -> str | None:
    for p in sorted(Path("/sys/class/graphics").glob("fb*")):
        name = (p / "name").read_text().strip().lower() if (p / "name").exists() else ""
        if any(k in name for k in ("ili", "piscreen", "fbtft", "mipi", "panel")):
            return p.name
    fbs = sorted(Path("/sys/class/graphics").glob("fb*"))
    return fbs[-1].name if fbs else None


class Framebuffer:
    def __init__(self, name: str):
        sysfs = Path("/sys/class/graphics") / name
        self.w, self.h = (int(x) for x in (sysfs / "virtual_size").read_text().strip().split(","))
        self.bpp = int((sysfs / "bits_per_pixel").read_text().strip())
        stride = sysfs / "stride"
        self.stride = int(stride.read_text().strip()) if stride.exists() else self.w * self.bpp // 8
        self.dev = f"/dev/{name}"
        self.last: bytes | None = None

    def show(self, img: Image.Image) -> None:
        import numpy as np

        if (img.width, img.height) != (self.w, self.h):
            img = img.rotate(90, expand=True) if (img.height, img.width) == (self.w, self.h) else img.resize((self.w, self.h))
        if FLIP:
            img = img.transpose(Image.Transpose.ROTATE_180)
        a = np.asarray(img, dtype=np.uint16)
        if self.bpp == 16:
            v = ((a[..., 0] & 0xF8) << 8) | ((a[..., 1] & 0xFC) << 3) | (a[..., 2] >> 3)
            raw = v.astype("<u2").tobytes()
        else:
            raw = np.dstack([a[..., 2], a[..., 1], a[..., 0], np.zeros_like(a[..., 0])]).astype(np.uint8).tobytes()
        # Nur geänderte Zeilen schreiben: der SPI-Treiber überträgt auch nur diese (Animation bleibt flüssig)
        row = len(raw) // self.h
        old, self.last = self.last, None  # bei einem Schreibfehler nächstes Mal alles
        with open(self.dev, "r+b") as f:
            for y in range(self.h):
                line = raw[y * row:(y + 1) * row]
                if old is None or old[y * row:(y + 1) * row] != line:
                    f.seek(y * self.stride)
                    f.write(line)
        self.last = raw


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--png", help="einmal in eine PNG-Datei rendern statt aufs Display")
    ap.add_argument("--tab", default="klima", choices=["klima", "luefter", "lampe", "system", "kalib"])
    ap.add_argument("--fb", help="Framebuffer, z. B. fb0 (Standard: automatisch)")
    args = ap.parse_args()
    hist = History(HISTORY)
    app = App(hist, Calibration(CALIB))
    if args.png:
        if args.tab == "kalib":
            app.cal_raws = []
        else:
            app.cal_raws = None
            app.tab = args.tab
        app.render(read_status()).save(args.png)
        return 0
    name = args.fb or find_fb()
    if not name:
        print("Kein Framebuffer gefunden – ist das Display angeschlossen und dtoverlay gesetzt?", flush=True)
        return 1
    fb = Framebuffer(name)
    touch = Touch()
    print(f"Display {name}: {fb.w}x{fb.h} {fb.bpp} bpp, Touch {'ok' if touch.dev else 'fehlt'}, "
          f"Einmessung {'vorhanden' if app.calib.m else 'nötig'}, Verlauf {len(hist.points)} Punkte", flush=True)
    last = None
    next_status = 0.0
    st = None
    try:
        while True:
            now = time.time()
            if now >= next_status:
                st = read_status()
                hist.add(st, now)
                next_status = now + 2
            tapped = False
            while True:
                try:
                    raw = touch.taps.get_nowait()
                except queue.Empty:
                    break
                app.tap(raw, st)
                tapped = True
            img = app.render(st, now)
            data = img.tobytes()
            if data != last:  # nur neu malen, wenn sich etwas geändert hat (SPI ist langsam)
                fb.show(img)
                last = data
            time.sleep(0.05 if tapped else 0.1)
    finally:
        hist.save()


if __name__ == "__main__":
    raise SystemExit(main())
