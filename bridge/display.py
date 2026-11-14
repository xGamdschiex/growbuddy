#!/usr/bin/env python3
"""GrowBuddy Zelt-Display: Klima-Verlauf + Gerätestatus auf einem kleinen SPI-Display (z. B. 3,5" ILI9486, 480×320).

Liest nur /run/growbuddy-bridge/status.json (schreibt die Bridge alle 2 s) und malt direkt in den Framebuffer.
Den Verlauf (12 h, 1 Punkt/min) sammelt das Display selbst und sichert ihn alle 5 min auf die SD-Karte.
Sendet nie Befehle an Geräte oder Cloud.

Test ohne Display:  python3 display.py --png /tmp/display.png
"""
from __future__ import annotations

import argparse
import json
import math
import os
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

STATUS = Path(os.environ.get("GB_STATUS_FILE", "/run/growbuddy-bridge/status.json"))
HISTORY = Path(os.environ.get("GB_DISPLAY_HISTORY", str(Path.home() / ".cache" / "gb-display-history.json")))
WINDOW_S = 12 * 3600
SAMPLE_S = 60
GAP_S = 6 * SAMPLE_S  # größere Lücke = Linie unterbrechen
W, H = 480, 320
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_B = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

C = {"bg": (14, 21, 18), "card": (23, 34, 29), "grid": (38, 54, 46), "fg": (232, 241, 236), "mut": (142, 166, 154),
     "ok": (61, 220, 132), "warn": (255, 176, 32), "bad": (255, 93, 93), "light": (52, 48, 22),
     "temp": (255, 157, 92), "rh": (92, 200, 255), "vpd": (190, 140, 255)}


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_B if bold else FONT, size)


F = {"xs": font(12), "s": font(14), "sb": font(14, True), "hb": font(18, True), "val": font(26, True)}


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


def devices(st: dict | None) -> tuple[dict, dict]:
    devs = {d.get("kind"): d.get("state", {}) for d in (st or {}).get("devices", [])}
    return devs.get("lamp", {}), devs.get("fan", {})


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
        lamp, fan = devices(st)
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


def chart(d: ImageDraw.ImageDraw, box: tuple[int, int, int, int], pts: list[tuple[float, float]],
          lights: list[tuple[float, int | None]], now: float, color: tuple, label: str, cur: float | None,
          digits: int, unit: str) -> None:
    x0, y0, x1, y1 = box
    d.rounded_rectangle(box, radius=10, fill=C["card"])
    # Beschriftung links
    d.text((x0 + 10, y0 + 8), label, font=F["s"], fill=C["mut"])
    d.text((x0 + 10, y1 - 10), "–" if cur is None else f"{cur:.{digits}f}", font=F["val"], fill=color, anchor="ls")
    d.text((x0 + 10, y0 + 26), unit, font=F["xs"], fill=C["mut"])
    gx0, gx1, gy0, gy1 = x0 + 104, x1 - 44, y0 + 8, y1 - 8

    def gx(t: float) -> float:
        return gx0 + (t - (now - WINDOW_S)) / WINDOW_S * (gx1 - gx0)

    # Lichtphase als Hintergrund
    for (t, on), (t2, _) in zip(lights, lights[1:] + [(now, None)]):
        if on == 1 and t2 - t < GAP_S:
            d.rectangle((gx(t), gy0, gx(t2), gy1), fill=C["light"])
    for frac in (0.25, 0.5, 0.75):
        x = gx0 + frac * (gx1 - gx0)
        d.line((x, gy0, x, gy1), fill=C["grid"])
    if len(pts) < 2:
        d.text(((gx0 + gx1) / 2, (gy0 + gy1) / 2), "Verlauf wird gesammelt …", font=F["xs"], fill=C["mut"], anchor="mm")
        return
    vals = [v for _, v in pts]
    lo, hi = min(vals), max(vals)
    pad = max((hi - lo) * 0.1, 0.5 * 10 ** -digits * 5)
    lo, hi = lo - pad, hi + pad

    def gy(v: float) -> float:
        return gy1 - (v - lo) / (hi - lo) * (gy1 - gy0)

    # Linie, bei Lücken unterbrochen
    seg: list[tuple[float, float]] = []
    prev_t = None
    for t, v in pts:
        if prev_t is not None and t - prev_t > GAP_S and len(seg) > 1:
            d.line(seg, fill=color, width=2)
            seg = []
        elif prev_t is not None and t - prev_t > GAP_S:
            seg = []
        seg.append((gx(t), gy(v)))
        prev_t = t
    if len(seg) > 1:
        d.line(seg, fill=color, width=2)
    d.text((x1 - 8, gy0), f"{max(vals):.{digits}f}", font=F["xs"], fill=C["mut"], anchor="ra")
    d.text((x1 - 8, gy1), f"{min(vals):.{digits}f}", font=F["xs"], fill=C["mut"], anchor="rd")


def render(st: dict | None, hist: History, now: float | None = None) -> Image.Image:
    now = now or time.time()
    lamp, fan = devices(st)
    img = Image.new("RGB", (W, H), C["bg"])
    d = ImageDraw.Draw(img)

    # Kopfzeile: Titel, Verbindung, Uhrzeit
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
    x = 10 + int(d.textlength("GrowBuddy", font=F["hb"])) + 10
    d.ellipse((x, 12, x + 10, 22), fill=dot)
    d.text((x + 16, 9), msg, font=F["s"], fill=C["mut"])
    d.text((W - 10, 6), time.strftime("%H:%M", time.localtime(now)), font=F["hb"], fill=C["fg"], anchor="ra")

    # Geräte klein in einer Zeile
    def dev_text(x: int, name: str, st_: dict, body: str) -> None:
        d.text((x, 32), name, font=F["sb"], fill=C["fg"])
        x += int(d.textlength(name, font=F["sb"])) + 6
        if st_.get("online") is not True:
            d.text((x, 32), "nicht erreichbar", font=F["s"], fill=C["bad"])
        elif st_.get("mode") == "cmd":
            d.text((x, 32), body + " · HANDBETRIEB", font=F["s"], fill=C["warn"])
        else:
            d.text((x, 32), body, font=F["s"], fill=C["mut"])

    dev_text(10, "Lampe", lamp, f"{'an' if lamp.get('on') else 'aus'} {lamp.get('level', '–')} %")
    rpm = fan.get("rpm")
    dev_text(196, "Abluft", fan, f"{fan.get('level', '–')} % · {rpm if rpm is not None else '–'} U/min"
             + ("" if fan.get("on") else " · Standby"))

    # Verläufe
    pts = hist.points
    lights = [(p[0], p[3]) for p in pts]
    fan_on = fan.get("online") is True and st is not None and st["age"] <= 30
    t_cur = fan.get("temp_c") if fan_on else None
    rh_cur = fan.get("rh") if fan_on else None
    v_cur = vpd(t_cur, rh_cur) if t_cur is not None and rh_cur is not None else None
    rows = [
        ("Temperatur", "°C", 1, C["temp"], [(p[0], p[1]) for p in pts if p[1] is not None], t_cur),
        ("Luftfeuchte", "% rF", 0, C["rh"], [(p[0], p[2]) for p in pts if p[2] is not None], rh_cur),
        ("VPD", "kPa", 2, C["vpd"], [(p[0], vpd(p[1], p[2])) for p in pts if p[1] is not None and p[2] is not None], v_cur),
    ]
    top, gap, ch = 54, 5, 80
    for i, (label, unit, digits, color, series, cur) in enumerate(rows):
        y = top + i * (ch + gap)
        chart(d, (6, y, W - 6, y + ch), series, lights, now, color, label, cur, digits, unit)
    # Zeitachse
    gx0, gx1 = 6 + 104, W - 6 - 44
    for frac, txt in ((0.0, "-12 h"), (0.5, "-6 h"), (1.0, "jetzt")):
        d.text((gx0 + frac * (gx1 - gx0), H - 2), txt, font=F["xs"], fill=C["mut"],
               anchor="ld" if frac == 0 else "rd" if frac == 1 else "md")
    return img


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
        if (img.width, img.height) != (self.w, self.h):
            img = img.rotate(90, expand=True) if (img.height, img.width) == (self.w, self.h) else img.resize((self.w, self.h))
        if self.bpp == 16:
            r, g, b = (bytearray(ch.tobytes()) for ch in img.split())
            buf = bytearray(len(r) * 2)
            for i in range(len(r)):
                v = ((r[i] & 0xF8) << 8) | ((g[i] & 0xFC) << 3) | (b[i] >> 3)
                buf[2 * i] = v & 0xFF
                buf[2 * i + 1] = v >> 8
            raw = bytes(buf)
        else:
            raw = img.convert("RGBX").tobytes("raw", "BGRX")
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
    ap.add_argument("--fb", help="Framebuffer, z. B. fb0 (Standard: automatisch)")
    args = ap.parse_args()
    hist = History(HISTORY)
    if args.png:
        render(read_status(), hist).save(args.png)
        return 0
    name = args.fb or find_fb()
    if not name:
        print("Kein Framebuffer gefunden – ist das Display angeschlossen und dtoverlay gesetzt?", flush=True)
        return 1
    fb = Framebuffer(name)
    print(f"Display {name}: {fb.w}x{fb.h} {fb.bpp} bpp, Verlauf {len(hist.points)} Punkte", flush=True)
    last = None
    try:
        while True:
            st = read_status()
            hist.add(st, time.time())
            img = render(st, hist)
            data = img.tobytes()
            if data != last:  # nur neu malen, wenn sich etwas geändert hat (SPI ist langsam)
                fb.show(img)
                last = data
            time.sleep(2)
    finally:
        hist.save()


if __name__ == "__main__":
    raise SystemExit(main())
