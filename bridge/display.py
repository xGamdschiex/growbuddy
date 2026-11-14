#!/usr/bin/env python3
"""GrowBuddy Zelt-Display: zeigt den Status der Bridge auf einem kleinen SPI-Display (z. B. 3,5" ILI9486, 480×320).

Liest nur /run/growbuddy-bridge/status.json (schreibt die Bridge alle 2 s) und malt direkt in den Framebuffer.
Sendet nie Befehle an Geräte oder Cloud. Lampe aus → gedimmte Anzeige (Dunkelphase).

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
W, H = 480, 320
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_B = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

DAY = {"bg": (14, 21, 18), "card": (23, 34, 29), "fg": (232, 241, 236), "mut": (142, 166, 154),
       "ok": (61, 220, 132), "warn": (255, 176, 32), "bad": (255, 93, 93), "temp": (255, 157, 92), "rh": (92, 200, 255)}
# Dunkelphase: alles stark abgedunkelt, damit möglichst wenig Licht abstrahlt
NIGHT = {k: tuple(max(0, c // 6) for c in v) for k, v in DAY.items()}
NIGHT["bg"] = (0, 0, 0)
NIGHT["card"] = (6, 8, 7)


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_B if bold else FONT, size)


F = {"s": font(16), "m": font(20), "mb": font(22, True), "big": font(46, True)}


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


def render(st: dict | None) -> Image.Image:
    devs = {d.get("kind"): d.get("state", {}) for d in (st or {}).get("devices", [])} if st else {}
    lamp, fan = devs.get("lamp", {}), devs.get("fan", {})
    lamp_online = lamp.get("online") is True
    night = lamp_online and lamp.get("on") is False
    c = NIGHT if night else DAY
    img = Image.new("RGB", (W, H), c["bg"])
    d = ImageDraw.Draw(img)

    # Kopfzeile
    d.text((14, 10), "GrowBuddy Zelt", font=F["mb"], fill=c["fg"])
    d.text((W - 14, 12), time.strftime("%H:%M"), font=F["mb"], fill=c["fg"], anchor="ra")
    if st is None or st["age"] > 30:
        dot, msg = c["bad"], "Bridge läuft nicht"
    elif st.get("paused"):
        dot, msg = c["warn"], "Bluetooth pausiert"
    elif st.get("claimed") is False:
        dot, msg = c["warn"], "Nicht gekoppelt"
    elif st.get("cloud_age_s") is None or st["cloud_age_s"] > 120:
        dot, msg = c["warn"], "Cloud offline – lokal ok"
    else:
        dot, msg = c["ok"], "Verbunden"
    d.ellipse((14, 44, 26, 56), fill=dot)
    d.text((34, 41), msg, font=F["s"], fill=c["mut"])

    # Klima
    fan_online = fan.get("online") is True
    t, rh = (fan.get("temp_c"), fan.get("rh")) if fan_online else (None, None)
    v = vpd(t, rh) if t is not None and rh is not None else None
    cols = [("Temperatur", t, "°C", 1, c["temp"]), ("Luftfeuchte", rh, "%", 0, c["rh"]), ("VPD", v, "kPa", 2, c["fg"])]
    cw = (W - 28 - 16) // 3
    for i, (label, val, unit, digits, col) in enumerate(cols):
        x = 14 + i * (cw + 8)
        d.rounded_rectangle((x, 70, x + cw, 196), radius=12, fill=c["card"])
        d.text((x + 10, 78), label, font=F["s"], fill=c["mut"])
        txt = "–" if val is None else f"{val:.{digits}f}"
        d.text((x + 10, 165), txt, font=F["big"], fill=col, anchor="ls")
        d.text((x + 10, 170), unit, font=F["s"], fill=c["mut"], anchor="lt")

    # Lampe + Abluft
    def card(x: int, title: str, lines: list[tuple[str, tuple]], warn: str | None) -> None:
        d.rounded_rectangle((x, 206, x + 222, H - 8), radius=12, fill=c["card"])
        d.text((x + 10, 212), title, font=F["mb"], fill=c["fg"])
        y = 240
        for text, col in lines:
            d.text((x + 10, y), text, font=F["m"], fill=col)
            y += 24
        if warn:
            d.text((x + 10, y), warn, font=F["s"], fill=c["warn"])

    if lamp_online:
        on = lamp.get("on")
        card(14, "Lampe", [(f"{'AN' if on else 'AUS'} · {lamp.get('level', '–')} %", c["ok"] if on else c["mut"]),
                           ("Zeitschaltung aktiv" if lamp.get("mode") == "auto" else "", c["mut"])],
             "⚠ Handbetrieb" if lamp.get("mode") == "cmd" else None)
    else:
        card(14, "Lampe", [("nicht erreichbar", c["mut"])], None)
    if fan_online:
        run = fan.get("on")
        rpm = fan.get("rpm")
        card(244, "Abluft", [(f"{fan.get('level', '–')} % · {rpm if rpm is not None else '–'} U/min", c["ok"] if run else c["mut"]),
                             ("Automatik" + ("" if run else " · Standby") if fan.get("mode") == "auto" else "", c["mut"])],
             "⚠ Handbetrieb" if fan.get("mode") == "cmd" else None)
    else:
        card(244, "Abluft", [("nicht erreichbar", c["mut"])], None)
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
    if args.png:
        render(read_status()).save(args.png)
        return 0
    name = args.fb or find_fb()
    if not name:
        print("Kein Framebuffer gefunden – ist das Display angeschlossen und dtoverlay gesetzt?", flush=True)
        return 1
    fb = Framebuffer(name)
    print(f"Display {name}: {fb.w}x{fb.h} {fb.bpp} bpp", flush=True)
    last = None
    while True:
        img = render(read_status())
        data = img.tobytes()
        if data != last:  # nur neu malen, wenn sich etwas geändert hat (SPI ist langsam)
            fb.show(img)
            last = data
        time.sleep(2)


if __name__ == "__main__":
    raise SystemExit(main())
