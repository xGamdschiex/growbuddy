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
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

STATUS = Path(os.environ.get("GB_STATUS_FILE", "/run/growbuddy-bridge/status.json"))
HISTORY = Path(os.environ.get("GB_DISPLAY_HISTORY", str(Path.home() / ".cache" / "gb-display-history.json")))
CALIB = Path(os.environ.get("GB_TOUCH_CALIB", str(Path.home() / ".config" / "gb-display" / "touch.json")))
LOCAL = ("127.0.0.1", int(os.environ.get("GB_LOCAL_PORT", "8765")))
WINDOW_S = 24 * 3600
SAMPLE_S = 60
GAP_S = 6 * SAMPLE_S
W, H = 480, 320
TOP, TABS = 30, 46  # Kopfzeile, Reiterleiste unten
ROW, STEP = 40, 44  # Einstellungszeilen
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_B = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

C = {"bg": (14, 21, 18), "card": (23, 34, 29), "card2": (32, 46, 39), "grid": (38, 54, 46), "fg": (232, 241, 236),
     "mut": (142, 166, 154), "ok": (61, 220, 132), "warn": (255, 176, 32), "bad": (255, 93, 93), "light": (52, 48, 22),
     "temp": (255, 157, 92), "rh": (92, 200, 255), "vpd": (190, 140, 255), "ec": (255, 120, 200), "btn": (44, 62, 53), "dis": (60, 70, 65)}


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_B if bold else FONT, size)


F = {"xs": font(12), "s": font(14), "sb": font(14, True), "m": font(17), "mb": font(17, True), "hb": font(18, True),
     "l": font(22, True), "val": font(24, True)}


def vpd(temp: float, rh: float, leaf_offset: float = -2.0) -> float:
    """Wie calcVPD in der App (Blatt 2 °C kühler als Luft)."""
    leaf = temp + leaf_offset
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
    """Punkte [t, temp, rh, licht] – licht: 1 = Lampe an, 0 = aus, None = unbekannt."""

    def __init__(self, path: Path):
        self.path = path
        self.points: list[list] = []
        self.saved_at = 0.0
        try:
            self.points = [p for p in json.loads(path.read_text(encoding="utf-8")) if isinstance(p, list) and len(p) == 4]
        except (OSError, ValueError):
            pass

    def add(self, st: dict | None, now: float) -> None:
        if self.points and now - self.points[-1][0] < SAMPLE_S:
            return
        lamp, fan, _, _ = devices(st)
        if not st or st["age"] > 30 or fan.get("online") is not True or fan.get("temp_c") is None:
            return
        light = (1 if lamp.get("on") else 0) if lamp.get("online") is True else None
        self.points.append([int(now), fan["temp_c"], fan["rh"], light])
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

    def vpd_avg(self, now: float, span: float = 24 * 3600) -> float | None:
        vals = [vpd(p[1], p[2]) for p in self.points if p[0] > now - span and p[1] is not None and p[2] is not None]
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
        return int(a * rx + b * ry + c), int(d * rx + e * ry + f)

    def solve(self, raws: list[tuple[int, int]]) -> bool:
        """Affine Abbildung aus 3 Punkten (deckt Drehen, Spiegeln, Vertauschen ab)."""
        import numpy as np

        A = np.array([[r[0], r[1], 1.0] for r in raws])
        try:
            sx = np.linalg.solve(A, np.array([t[0] for t in CAL_TARGETS], dtype=float))
            sy = np.linalg.solve(A, np.array([t[1] for t in CAL_TARGETS], dtype=float))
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


class App:
    def __init__(self, hist: History, calib: Calibration):
        self.hist, self.calib = hist, calib
        self.tab = "klima"
        self.range_h = 12
        self.metric = "vpd"  # großer Verlauf der Übersicht: temp/rh/vpd/ec
        self.cursor: tuple[float, float] | None = None  # (Anteil 0..1, Ablauf-Zeitpunkt)
        self.draft: dict[str, dict] = {}  # "fan"/"lamp" → Entwurf der Einstellungen
        self.draft_at = 0.0
        self.msg: tuple[str, tuple, float] | None = None
        self.busy = False
        self.buttons: list[tuple[tuple[int, int, int, int], callable]] = []
        self.cal_raws: list[tuple[int, int]] | None = None if calib.m else []
        self._ip = ("–", 0.0)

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
        if self.cal_raws is not None:
            self.cal_raws.append(raw)
            if len(self.cal_raws) == 3:
                ok = self.calib.solve(self.cal_raws)
                self.cal_raws = None if ok else []
                self.msg = ("Touch eingemessen ✓" if ok else "Einmessen fehlgeschlagen – nochmal", C["ok"] if ok else C["bad"], time.time() + 5)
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
        self.draw_header(d, st, now)
        lamp, fan, lk, fk = devices(st)
        getattr(self, f"draw_{self.tab}")(d, st, lamp, fan, lk, fk, now)
        self.draw_tabs(d)
        if self.msg and self.msg[2] > now:
            text, col, _ = self.msg
            w = d.textlength(text, font=F["sb"]) + 24
            d.rounded_rectangle(((W - w) / 2, H - TABS - 34, (W + w) / 2, H - TABS - 6), radius=8, fill=C["card2"])
            d.text((W / 2, H - TABS - 20), text, font=F["sb"], fill=col, anchor="mm")
        return img

    def draw_calibration(self, d: ImageDraw.ImageDraw) -> None:
        i = len(self.cal_raws or [])
        tx, ty = CAL_TARGETS[i]
        d.text((W / 2, 150), "Touch einmessen", font=F["l"], fill=C["fg"], anchor="mm")
        d.text((W / 2, 180), f"Tippe genau auf das Kreuz ({i + 1}/3)", font=F["m"], fill=C["mut"], anchor="mm")
        d.line((tx - 16, ty, tx + 16, ty), fill=C["ok"], width=3)
        d.line((tx, ty - 16, tx, ty + 16), fill=C["ok"], width=3)
        d.ellipse((tx - 5, ty - 5, tx + 5, ty + 5), outline=C["ok"], width=2)

    def draw_header(self, d: ImageDraw.ImageDraw, st: dict | None, now: float) -> None:
        d.text((10, 6), "GrowBuddy", font=F["hb"], fill=C["fg"])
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
        x = 10 + int(d.textlength("GrowBuddy", font=F["hb"])) + 10
        d.ellipse((x, 11, x + 10, 21), fill=dot)
        d.text((x + 16, 8), msg, font=F["s"], fill=C["mut"])
        d.text((W - 10, 6), time.strftime("%H:%M", time.localtime(now)), font=F["hb"], fill=C["fg"], anchor="ra")

    def draw_tabs(self, d: ImageDraw.ImageDraw) -> None:
        tabs = [("klima", "Übersicht"), ("luefter", "Lüfter"), ("lampe", "Lampe"), ("system", "System")]
        w = W / len(tabs)
        y0 = H - TABS
        d.rectangle((0, y0, W, H), fill=C["card"])
        for i, (key, label) in enumerate(tabs):
            box = (int(i * w) + 4, y0 + 4, int((i + 1) * w) - 4, H - 4)
            sel = self.tab == key
            if sel:
                d.rounded_rectangle(box, radius=9, fill=C["card2"])
                d.line((box[0] + 16, H - 6, box[2] - 16, H - 6), fill=C["ok"], width=3)
            d.text(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2 - 1), label, font=F["mb"], fill=C["fg"] if sel else C["mut"], anchor="mm")

            def go(_x, _y, k=key):
                self.tab, self.cursor = k, None

            self.buttons.append((box, go))

    # ─── Reiter Übersicht ──
    # Kopf: Phase + letztes Gießen · rechts Zeitraum. Groß: Verlauf der gewählten Messgröße (Standard VPD).
    # Rechts 4 Kacheln (Temp, rF, VPD, EC) mit aktuellem Wert + Ø – Tippen wechselt den großen Verlauf.
    def draw_klima(self, d, st, lamp, fan, lk, fk, now) -> None:
        fan_on = fan.get("online") is True and st is not None and st["age"] <= 30
        t_cur, rh_cur = (fan.get("temp_c"), fan.get("rh")) if fan_on else (None, None)
        v_cur = vpd(t_cur, rh_cur) if t_cur is not None and rh_cur is not None else None
        card = (st or {}).get("grow")
        span = self.range_h * 3600
        pts = [p for p in self.hist.points if p[0] > now - span]
        lights = [(p[0], p[3]) for p in pts]
        series = {
            "temp": [(p[0], p[1]) for p in pts if p[1] is not None],
            "rh": [(p[0], p[2]) for p in pts if p[2] is not None],
            "vpd": [(p[0], vpd(p[1], p[2])) for p in pts if p[1] is not None and p[2] is not None],
            "ec": [(p[0], p[1]) for p in (card or {}).get("ec", [])],
        }
        unit_ec = ec_unit_label((card or {}).get("unit"))
        ec_digits = 2 if (card or {}).get("unit", "mS/cm") == "mS/cm" else 0
        meta = {  # Titel, Einheit, Stellen, Farbe, aktueller Wert
            "temp": ("Temperatur", "°C", 1, C["temp"], t_cur),
            "rh": ("Luftfeuchte", "%", 1, C["rh"], rh_cur),
            "vpd": ("VPD", "kPa", 2, C["vpd"], v_cur),
            "ec": ("EC", unit_ec, ec_digits, C["ec"], series["ec"][-1][1] if series["ec"] else None),
        }

        # Kopfzeile: Phase + letztes Gießen
        title, detail = grow_line(card, now)
        tw = (W - 10 - 3 * 50 - 6 if self.metric != "ec" else W - 10) - 10
        d.text((10, TOP + 1), fit(d, title, F["sb"], tw), font=F["sb"], fill=C["fg"] if card else C["mut"])
        d.text((10, TOP + 18), fit(d, detail, F["xs"], tw), font=F["xs"], fill=C["mut"])
        if self.metric != "ec":
            for i, hrs in enumerate((6, 12, 24)):
                box = (W - 10 - (3 - i) * 50, TOP + 2, W - 10 - (3 - i) * 50 + 44, TOP + 30)
                self.button(d, box, f"{hrs} h", lambda _x, _y, h=hrs: setattr(self, "range_h", h) or setattr(self, "cursor", None),
                            fill=C["card2"] if self.range_h == hrs else C["btn"], f="sb", color=C["ok"] if self.range_h == hrs else C["fg"])

        top, bottom = TOP + 36, H - TABS - 6
        side_x = W - 142
        # Kacheln
        gap = 4
        th = (bottom - top - 3 * gap) // 4
        for i, key in enumerate(("temp", "rh", "vpd", "ec")):
            label, unit, digits, color, cur = meta[key]
            y = top + i * (th + gap)
            box = (side_x, y, W - 6, y + th)
            sel = self.metric == key
            d.rounded_rectangle(box, radius=9, fill=C["card2"] if sel else C["card"])
            if sel:
                d.rounded_rectangle((box[0], box[1] + 6, box[0] + 4, box[3] - 6), radius=2, fill=color)
            d.text((box[0] + 10, y + 5), label, font=F["xs"], fill=C["mut"])
            vals = [v for _, v in series[key]]
            if key == "ec":
                sub = f"vor {ago(series['ec'][-1][0], now)}" if series["ec"] else ""
            else:
                sub = f"Ø {sum(vals) / len(vals):.{digits}f}" if vals else ""
            d.text((box[2] - 8, y + 5), sub, font=F["xs"], fill=C["mut"], anchor="ra")
            d.text((box[0] + 10, box[3] - 5), "–" if cur is None else f"{cur:.{digits}f}", font=F["mb"], fill=color, anchor="ls")
            d.text((box[2] - 8, box[3] - 6), unit, font=F["xs"], fill=C["mut"], anchor="rs")

            def choose(_x, _y, k=key):
                self.metric, self.cursor = k, None

            self.buttons.append((box, choose))

        # Großer Verlauf
        label, unit, digits, color, _cur = meta[self.metric]
        box = (6, top, side_x - 6, bottom)
        cur = self.cursor if self.cursor and self.cursor[1] > now else None
        if self.metric == "ec":
            pts_ec = series["ec"]
            t0 = pts_ec[0][0] if pts_ec else now - 7 * 86400
            ec_span = max(now - t0, 86400) * 1.04
            empty = ("Keine EC-Messungen im Grow" if card else "Kein Grow zugeordnet (App → Geräte)")
            self.big_chart(d, box, pts_ec, [], now, ec_span, color, f"EC ({unit}) · Check-ins", digits, cur,
                           dots=True, gap_s=None, empty=empty, date_axis=True)
        else:
            vals = [v for _, v in series[self.metric]]
            avg = f" · Ø {sum(vals) / len(vals):.{digits}f} {unit}" if vals else ""
            self.big_chart(d, box, series[self.metric], lights, now, span, color, f"{label}{avg}", digits, cur)

    def big_chart(self, d, box, pts, lights, now, span, color, title, digits, cursor, *, dots=False, gap_s=GAP_S,
                  empty="Verlauf wird gesammelt …", date_axis=False) -> None:
        x0, y0, x1, y1 = box
        d.rounded_rectangle(box, radius=9, fill=C["card"])
        d.text((x0 + 8, y0 + 5), title, font=F["sb"], fill=color)
        gx0, gx1, gy0, gy1 = x0 + 8, x1 - 40, y0 + 26, y1 - 20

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
        pad = max((hi - lo) * 0.1, 0.5 * 10 ** -digits * 5, abs(hi) * 0.02)
        lo, hi = lo - pad, hi + pad

        def gy(v):
            return gy1 - (v - lo) / (hi - lo) * (gy1 - gy0)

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
        d.text((x1 - 6, gy0), f"{max(vals):.{digits}f}", font=F["xs"], fill=C["mut"], anchor="ra")
        d.text((x1 - 6, gy1), f"{min(vals):.{digits}f}", font=F["xs"], fill=C["mut"], anchor="rd")

        def pick(x, _y):
            self.cursor = (min(1, max(0, (x - gx0) / (gx1 - gx0))), time.time() + 15)

        self.buttons.append(((gx0, gy0, gx1, gy1), pick))
        if cursor:
            t_at = now - span + cursor[0] * span
            near = min(pts, key=lambda p: abs(p[0] - t_at))
            if dots or abs(near[0] - t_at) < GAP_S:
                cx = gx(near[0])
                d.line((cx, gy0, cx, gy1), fill=C["fg"], width=1)
                d.ellipse((cx - 5, gy(near[1]) - 5, cx + 5, gy(near[1]) + 5), fill=color)
                txt = f"{near[1]:.{digits}f} · {fmt(near[0]) if date_axis else time.strftime('%H:%M', time.localtime(near[0]))}"
                tw = d.textlength(txt, font=F["sb"])
                tx = min(max(cx - tw / 2, gx0), gx1 - tw)
                d.rectangle((tx - 3, gy0, tx + tw + 3, gy0 + 17), fill=C["card2"])
                d.text((tx, gy0 + 1), txt, font=F["sb"], fill=C["fg"])

    # ─── Einstellungs-Zeilen ──
    def stepper(self, d, y, label, value_txt, minus, plus, *, enabled=True, note=None) -> None:
        d.rounded_rectangle((8, y, W - 8, y + ROW), radius=9, fill=C["card"])
        if note:
            d.text((18, y + 3), label, font=F["m"], fill=C["fg"] if enabled else C["mut"], anchor="la")
            d.text((18, y + 23), note, font=F["xs"], fill=C["warn"], anchor="la")
        else:
            d.text((18, y + ROW / 2), label, font=F["m"], fill=C["fg"] if enabled else C["mut"], anchor="lm")
        self.button(d, (W - 186, y + 3, W - 140, y + ROW - 3), "−", minus, active=enabled and minus is not None, f="l")
        d.text((W - 95, y + ROW / 2), value_txt, font=F["mb"], fill=C["fg"] if enabled else C["mut"], anchor="mm")
        self.button(d, (W - 54, y + 3, W - 10, y + ROW - 3), "+", plus, active=enabled and plus is not None, f="l")

    def edit(self, kind: str, base: dict, key: str, delta: float, lo: float, hi: float, digits: int = 0) -> callable:
        def fn(_x, _y):
            cur = dict(self.draft.get(kind) or base)
            v = round(min(hi, max(lo, cur[key] + delta)), digits) if digits else int(min(hi, max(lo, cur[key] + delta)))
            cur[key] = v
            self.draft[kind] = cur
            self.draft_at = time.time()

        return fn

    def apply_row(self, d, kind: str, changed: bool, send) -> None:
        if not changed:
            return
        y = H - TABS - 41
        self.button(d, (8, y, 160, y + 36), "Verwerfen", lambda _x, _y: self.draft.pop(kind, None), f="sb")
        self.button(d, (W - 200, y, W - 8, y + 36), "Übernehmen", lambda _x, _y: send(), fill=C["ok"], color=C["bg"],
                    active=not self.busy, f="mb")

    # ─── Reiter Lüfter ──
    def draw_luefter(self, d, st, lamp, fan, lk, fk, now) -> None:
        if fan.get("online") is not True:
            d.text((W / 2, 140), "Abluft nicht erreichbar", font=F["l"], fill=C["bad"], anchor="mm")
            return
        auto = fan.get("auto_cfg") or {"t_min": -18, "t_max": 38, "rh_min": 40, "rh_max": 60}
        base = {"level": fan.get("level") or 25, **auto, "vpd_on": fan.get("vpd_min") is not None,
                "vpd": fan.get("vpd_min") if fan.get("vpd_min") is not None else 0.8}
        dr = self.draft.get("fan") or base
        run = f"läuft {fan.get('rpm') or 0} U/min" if fan.get("on") else "Standby"
        d.text((12, TOP + 6), f"Abluft: {run} · {fan.get('temp_c', '–')} °C · {fan.get('rh', '–')} %", font=F["sb"], fill=C["mut"])
        if fan.get("mode") == "cmd":
            d.text((W - 12, TOP + 6), "HANDBETRIEB", font=F["sb"], fill=C["warn"], anchor="ra")
        y = TOP + 24
        self.stepper(d, y, "Stufe", f"{dr['level']} %", self.edit("fan", base, "level", -5, 25, 100),
                     self.edit("fan", base, "level", 5, 25, 100))
        self.stepper(d, y + STEP, "Feuchte max.", f"{dr['rh_max']} %", self.edit("fan", base, "rh_max", -1, dr["rh_min"] + 2, 95),
                     self.edit("fan", base, "rh_max", 1, dr["rh_min"] + 2, 95), enabled=not dr["vpd_on"],
                     note="von VPD geführt" if dr["vpd_on"] else None)
        self.stepper(d, y + 2 * STEP, "Temperatur max.", f"{dr['t_max']} °C", self.edit("fan", base, "t_max", -1, dr["t_min"] + 2, 45),
                     self.edit("fan", base, "t_max", 1, dr["t_min"] + 2, 45))
        # VPD-Zeile mit Schalter
        yv = y + 3 * STEP
        d.rounded_rectangle((8, yv, W - 8, yv + ROW), radius=9, fill=C["card"])

        def toggle(_x, _y):
            cur = dict(self.draft.get("fan") or base)
            cur["vpd_on"] = not cur["vpd_on"]
            self.draft["fan"] = cur

        sw = (18, yv + 8, 66, yv + 32)
        d.rounded_rectangle(sw, radius=12, fill=C["ok"] if dr["vpd_on"] else C["dis"])
        kx = sw[2] - 22 if dr["vpd_on"] else sw[0] + 2
        d.ellipse((kx, sw[1] + 2, kx + 20, sw[3] - 2), fill=C["fg"])
        self.buttons.append(((8, yv, 190, yv + ROW), toggle))
        d.text((76, yv + ROW / 2), "VPD-Steuerung", font=F["m"], fill=C["fg"], anchor="lm")
        if dr["vpd_on"]:
            self.button(d, (W - 186, yv + 3, W - 140, yv + ROW - 3), "−", self.edit("fan", base, "vpd", -0.05, 0.4, 1.6, 2), f="l")
            d.text((W - 95, yv + ROW / 2), f"≥ {dr['vpd']:.2f}", font=F["mb"], fill=C["fg"], anchor="mm")
            self.button(d, (W - 54, yv + 3, W - 10, yv + ROW - 3), "+", self.edit("fan", base, "vpd", 0.05, 0.4, 1.6, 2), f="l")

        changed = dr != base

        def send():
            reqs = []
            if dr["level"] != base["level"]:
                reqs.append({"action": "level", "device_key": fk, "value": dr["level"]})
            lim = {**auto, "t_max": dr["t_max"]}
            if not dr["vpd_on"]:
                lim["rh_max"] = dr["rh_max"]  # bei VPD-Steuerung führt die Bridge rF-Max selbst
            if lim != auto:
                reqs.append({"action": "auto", "device_key": fk, "params": lim})
            if dr["vpd_on"] != base["vpd_on"] or (dr["vpd_on"] and dr["vpd"] != base["vpd"]):
                reqs.append({"action": "vpd", "device_key": fk, "params": {"vpd_min": dr["vpd"] if dr["vpd_on"] else None}})
            self.draft.pop("fan", None)
            self.submit("Abluft", reqs)

        if changed:
            self.apply_row(d, "fan", True, send)

    # ─── Reiter Lampe ──
    def draw_lampe(self, d, st, lamp, fan, lk, fk, now) -> None:
        if lamp.get("online") is not True:
            d.text((W / 2, 140), "Lampe nicht erreichbar", font=F["l"], fill=C["bad"], anchor="mm")
            return
        timer = lamp.get("timer_cfg") or {"start": "14:00", "minutes": 1200}
        ramp = lamp.get("ramp_cfg") or {"rise": 0, "set": 0, "level": 36}
        h, m = (int(x) for x in timer["start"].split(":"))
        end = (h * 60 + m + timer["minutes"]) % 1440
        state = f"{'AN' if lamp.get('on') else 'AUS'} · {lamp.get('level', '–')} %"
        mode = "Zeitschaltung aktiv" if lamp.get("mode") == "auto" else "Handbetrieb (Rampe läuft?)"
        d.text((12, TOP + 6), f"Lampe: {state} · {mode}", font=F["sb"], fill=C["ok"] if lamp.get("on") else C["mut"])
        d.text((12, TOP + 26), f"Licht {timer['start']}–{end // 60:02d}:{end % 60:02d} · {timer['minutes'] / 60:g} h an / "
                               f"{(1440 - timer['minutes']) / 60:g} h aus (Zeitplan am Handy)", font=F["xs"], fill=C["mut"])
        dr = self.draft.get("lamp") or ramp
        y = TOP + 44
        self.stepper(d, y, "Helligkeit (Ziel)", f"{dr['level']} %", self.edit("lamp", ramp, "level", -2, 10, 100),
                     self.edit("lamp", ramp, "level", 2, 10, 100))
        self.stepper(d, y + STEP, "Sonnenaufgang", f"{dr['rise']} min" if dr["rise"] else "aus",
                     self.edit("lamp", ramp, "rise", -5, 0, 120), self.edit("lamp", ramp, "rise", 5, 0, 120))
        self.stepper(d, y + 2 * STEP, "Sonnenuntergang", f"{dr['set']} min" if dr["set"] else "aus",
                     self.edit("lamp", ramp, "set", -5, 0, 120), self.edit("lamp", ramp, "set", 5, 0, 120))

        def send():
            self.draft.pop("lamp", None)
            self.submit("Lampe", [{"action": "ramp", "device_key": lk, "params": dr}])

        self.apply_row(d, "lamp", dr != ramp, send)

    # ─── Reiter System ──
    def draw_system(self, d, st, lamp, fan, lk, fk, now) -> None:
        if now - self._ip[1] > 60:
            try:
                self._ip = (subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=2).stdout.split()[0], now)
            except Exception:  # noqa: BLE001
                self._ip = ("–", now)

        def ip() -> str:
            return self._ip[0]

        rows = [
            ("Bridge", "läuft" if st and st["age"] < 30 else "keine Daten"),
            ("Cloud-Abgleich", f"vor {st['cloud_age_s']} s" if st and st.get("cloud_age_s") is not None else "–"),
            ("Gekoppelt", "ja" if st and st.get("claimed") else "nein"),
            ("Lampe", "verbunden" if lamp.get("linked") else "nicht verbunden"),
            ("Abluft", "verbunden" if fan.get("linked") else "nicht verbunden"),
            ("Adresse", ip()),
            ("ntfy", (st or {}).get("ntfy") or "aus"),
        ]
        y = TOP + 8
        for k, v in rows:
            d.text((16, y), k, font=F["m"], fill=C["mut"])
            d.text((W - 16, y + 2), v, font=F["sb"] if len(v) > 20 else F["mb"], fill=C["fg"], anchor="ra")
            y += 26

        def recal(_x, _y):
            self.cal_raws = []

        self.button(d, (W - 210, H - TABS - 46, W - 8, H - TABS - 8), "Touch einmessen", recal, f="sb")
        if (st or {}).get("ntfy"):
            self.button(d, (8, H - TABS - 46, 200, H - TABS - 8), "Test-Alarm",
                        lambda _x, _y: self.submit("Test-Alarm", [{"action": "ntfy_test"}]), active=not self.busy, f="sb")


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

    def show(self, img: Image.Image) -> None:
        import numpy as np

        if (img.width, img.height) != (self.w, self.h):
            img = img.rotate(90, expand=True) if (img.height, img.width) == (self.w, self.h) else img.resize((self.w, self.h))
        a = np.asarray(img, dtype=np.uint16)
        if self.bpp == 16:
            v = ((a[..., 0] & 0xF8) << 8) | ((a[..., 1] & 0xFC) << 3) | (a[..., 2] >> 3)
            raw = v.astype("<u2").tobytes()
        else:
            raw = np.dstack([a[..., 2], a[..., 1], a[..., 0], np.zeros_like(a[..., 0])]).astype(np.uint8).tobytes()
        row = len(raw) // self.h
        with open(self.dev, "r+b") as f:
            if row == self.stride:
                f.write(raw)
            else:
                for y in range(self.h):
                    f.seek(y * self.stride)
                    f.write(raw[y * row:(y + 1) * row])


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
