"""Tests für Codec und Bridge-Logik – ohne Bluetooth, ohne Netz.

    python3 -m unittest discover -s bridge -p "test_*.py"

Die Statuszeilen entsprechen im Aufbau dem Mitschnitt der echten Geräte. Geräte-IDs und
WLAN-Zugangsdaten sind erfunden (das Repo ist öffentlich).
"""

import asyncio
import json
import logging
import tempfile
import time
import unittest
from datetime import timedelta
from unittest import mock

import bridge as br
import marshydro as mh

LAMP_ID, FAN_ID = "0123456789AB", "BA9876543210"
LAMP, FAN = f"MZ_MARS_32527_{LAMP_ID}", f"MZ_MZF002_32527_{FAN_ID}"
SSID, PASSWORD = "TestNetz", "kein|echtes|passwort"  # mit Trennzeichen: der Parser darf nicht verrutschen
T0 = 1_800_000_000.0


def status(dev_id: str, *, on: int = 1, level: int = 36, mode: str = "auto", t: int = 1_800_000_000,
           temp: str = "22", rh: str = "58.9", rpm: int = 1620, auto: str = "1,0") -> bytes:
    model, fw = ("MZF002", "1.8") if dev_id == FAN_ID else ("MARS", "3.4")
    head = f"0|{dev_id}||{model}|{fw}|32527|1|1|{SSID}|{PASSWORD}|-1|{mode}|{on}|{level}|42|0|{t}|92852"
    tail = f"|{auto}|{temp}|{rh}|{rpm}|0" if model == "MZF002" else "|0"
    return (head + tail + "\n").encode()


class FakeMono:
    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


class CodecTest(unittest.TestCase):
    def test_parse_name(self):
        lamp, fan = mh.parse_name(LAMP), mh.parse_name(FAN)
        self.assertEqual((lamp.model, lamp.product, lamp.dev_id, lamp.kind), ("MARS", "32527", LAMP_ID, "lamp"))
        self.assertEqual((fan.model, fan.kind), ("MZF002", "fan"))
        for bad in (None, "", "MZ_", "MZ_MZF002_32527_XYZ", "Other_MZF002_32527_BA9876543210",
                    "MZ_MZF002_BA9876543210", "MZ_HEATER9_32527_BA9876543210"):  # unbekanntes Modell: ignorieren
            self.assertIsNone(mh.parse_name(bad), bad)

    def test_commands_as_captured_from_the_app(self):
        self.assertEqual(mh.cmd_level("fan", "32527", FAN_ID, 45), f"2|0|32527|{FAN_ID}|45".encode())
        self.assertEqual(mh.cmd_power("32527", FAN_ID, False), f"1|0|32527|{FAN_ID}|0".encode())
        self.assertEqual(mh.cmd_set_time("32527", 1794583446.9), b"6|1|32527|ALL|1794583446")

    def test_automation_command_as_captured_from_the_app(self):
        self.assertEqual(mh.cmd_automation("32527", FAN_ID, mh.AUTO_DEFAULT), f"55|0|32527|{FAN_ID}|1|0,100|40,60|0".encode())
        self.assertEqual(mh.cmd_automation("32527", FAN_ID, {"t_min": 10, "t_max": 28, "rh_min": 45, "rh_max": 55}),
                         f"55|0|32527|{FAN_ID}|1|50,82|45,55|0".encode())

    def test_automation_limits_are_checked(self):
        ok = {"t_min": -18, "t_max": 30, "rh_min": 40, "rh_max": 58}
        self.assertEqual(mh.check_auto(ok), ok)
        self.assertEqual(mh.check_auto({**ok, "rh_max": "58"}), ok)
        for bad in (None, "x", {}, {**ok, "rh_max": 41}, {**ok, "rh_max": 99}, {**ok, "t_max": 46},
                    {**ok, "t_min": -30}, {**ok, "rh_min": "viel"}):
            self.assertIsNone(mh.check_auto(bad), bad)

    def test_timer_and_vpd_helpers(self):
        self.assertEqual(mh.cmd_timer("32527", LAMP_ID, "13:00", 1200), f"60|0|32527|{LAMP_ID}|1|13:00,1200|0".encode())
        self.assertEqual(mh.check_timer({"start": "06:30", "minutes": "720"}), {"start": "06:30", "minutes": 720})
        for bad in (None, {}, {"start": "6:30", "minutes": 720}, {"start": "24:00", "minutes": 720},
                    {"start": "06:30", "minutes": 30}, {"start": "06:30", "minutes": 1500}, {"start": "06:30", "minutes": 700}):
            self.assertIsNone(mh.check_timer(bad), bad)
        self.assertEqual(br.local_to_utc("14:00", "Europe/Berlin", br.datetime(2026, 11, 14, tzinfo=br.timezone.utc)), "13:00")
        self.assertEqual(br.local_to_utc("14:00", "Europe/Berlin", br.datetime(2026, 7, 1, tzinfo=br.timezone.utc)), "12:00")
        self.assertEqual(mh.rh_for_vpd(25.0, 1.0), 57)  # 25 °C Luft, Blatt 23 °C, VPD >= 1.0 kPa
        self.assertEqual(mh.rh_for_vpd(25.0, 0.4), 76)
        self.assertEqual(mh.rh_for_vpd(15.0, 1.6), 40)  # Untergrenze
        self.assertEqual((mh.check_vpd("0.8"), mh.check_vpd(0.2), mh.check_vpd("x")), (0.8, None, None))

    def test_ramp_curve(self):
        cfg = {"rise": 30, "set": 60, "level": 36}
        self.assertEqual(mh.ramp_target(0, 1200, cfg), (10, True))
        self.assertEqual(mh.ramp_target(15, 1200, cfg), (23, True))
        self.assertEqual(mh.ramp_target(30, 1200, cfg), (36, False))
        self.assertEqual(mh.ramp_target(600, 1200, cfg), (36, False))
        self.assertEqual(mh.ramp_target(1170, 1200, cfg), (23, True))
        self.assertEqual(mh.ramp_target(1199.9, 1200, cfg), (10, True))
        self.assertEqual(mh.ramp_target(5, 1200, {"rise": 0, "set": 0, "level": 50}), (50, False))
        self.assertEqual(mh.ramp_target(5, 1440, cfg), (36, False))  # Dauerlicht: keine Rampe
        self.assertIsNone(mh.check_ramp({"rise": 200, "set": 0, "level": 36}))
        self.assertIsNone(mh.check_ramp({"rise": 10, "set": 0, "level": 5}))
        self.assertEqual(mh.check_ramp({"rise": "10", "set": 0, "level": 36}), {"rise": 10, "set": 0, "level": 36})

    def test_level_is_clamped(self):
        self.assertEqual(mh.clamp_level("lamp", 3), 10)
        self.assertEqual(mh.clamp_level("fan", 3), 25)
        self.assertEqual(mh.clamp_level("fan", 250), 100)
        self.assertTrue(mh.cmd_level("fan", "32527", FAN_ID, 0).endswith(b"|25"))

    def test_only_side_effect_free_actions_are_enabled(self):
        self.assertEqual(mh.caps("MZF002"), {"power": False, "level": True, "auto": True, "vpd": True, "timer": False, "ramp": False, "fanreg": True})  # Stufe/Grenzen: Automatik bleibt an
        self.assertEqual(mh.caps("MARS"), {"power": False, "level": False, "auto": False, "vpd": False, "timer": True, "ramp": True, "fanreg": False})  # Dimmen würde die Zeitschaltung abschalten
        self.assertEqual(mh.caps("UNBEKANNT"), {"power": False, "level": False, "auto": False, "vpd": False, "timer": False, "ramp": False, "fanreg": False})

    def test_parse_fan_status(self):
        st = mh.parse_status(status(FAN_ID, on=0, level=35, temp="22", rh="58.9", rpm=0).decode())
        self.assertEqual((st.dev_id, st.model, st.firmware, st.product), (FAN_ID, "MZF002", "1.8", "32527"))
        self.assertEqual((st.mode, st.on, st.level, st.device_time), ("auto", False, 35, 1_800_000_000))
        self.assertEqual((st.automation, st.temp_c, st.rh, st.rpm), (True, 22.0, 58.9, 0))
        self.assertFalse(mh.parse_status(status(FAN_ID, auto="0,0", mode="cmd").decode()).automation)

    def test_parse_lamp_status(self):
        st = mh.parse_status(status(LAMP_ID, on=1, level=36).decode())
        self.assertEqual((st.dev_id, st.model, st.mode, st.on, st.level), (LAMP_ID, "MARS", "auto", True, 36))
        self.assertEqual((st.temp_c, st.rh, st.rpm, st.automation), (None, None, None, None))

    def test_implausible_values_are_dropped_not_guessed(self):
        st = mh.parse_status(status(FAN_ID, temp="250", rh="-3").decode())
        self.assertEqual((st.temp_c, st.rh), (None, None))
        for bad in ("", "hello", "0|x", status(FAN_ID).decode().replace("|auto|", "|turbo|"),
                    status(FAN_ID, level=250).decode(), status(FAN_ID).decode().replace(FAN_ID, "ZZZ"),
                    status(FAN_ID).decode().replace("MZF002", "HEATER9")):
            self.assertIsNone(mh.parse_status(bad), bad)

    def test_wifi_credentials_never_survive(self):
        line = status(FAN_ID).decode()
        st = mh.parse_status(line)
        self.assertNotIn(SSID, repr(st))
        self.assertNotIn("passwort", repr(st))
        red = mh.redact(line)
        self.assertNotIn(SSID, red)
        self.assertNotIn("passwort", red)
        self.assertIn(FAN_ID, red)
        self.assertIn("|auto|", red)
        self.assertNotIn(SSID, mh.redact(f"irgendwas|{SSID}|{PASSWORD}"))  # Unbekanntes wird gar nicht gezeigt

    def test_line_buffer_reassembles_split_notifications(self):
        buf, line = mh.LineBuffer(), status(FAN_ID)
        self.assertEqual(buf.feed(line[:20]), [])
        self.assertEqual(buf.feed(line[20:60]), [])
        self.assertEqual(buf.feed(line[60:] + status(LAMP_ID)[:10]), [line.decode().strip()])
        self.assertEqual(buf.feed(status(LAMP_ID)[10:]), [status(LAMP_ID).decode().strip()])
        buf.feed(b"x" * 5000)  # nie endlos sammeln
        self.assertEqual(buf.feed(line), [line.decode().strip()])


class ClockAggregatorTest(unittest.TestCase):
    def setUp(self):
        self.mono = FakeMono()
        self.clock = br.Clock(self.mono)
        self.agg = br.Aggregator(self.clock)

    def sample(self, **kw):
        base = {k: None for k in br.MEAN_KEYS + br.LAST_KEYS}
        base.update(kw)
        return base

    def test_no_rows_until_clock_known(self):
        self.agg.add(self.mono(), self.sample(temp_c=24.0))
        self.mono.t += 3600
        self.assertEqual(self.agg.flush(), [])  # ohne DB-Zeit keine Zeitstempel
        self.clock.set_server_now(T0)  # exakt auf 5-min-Raster
        rows = self.agg.flush()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["t"], "2027-01-15T07:00:00+00:00")  # eine Stunde vor "jetzt"

    def test_bucket_only_when_complete_and_values(self):
        self.clock.set_server_now(T0)
        for i, (temp, rh, lvl) in enumerate([(24.0, 60.0, 40), (25.0, 62.0, 45), (None, None, 50)]):
            self.agg.add(self.mono() + i * 60, self.sample(temp_c=temp, rh=rh, fan_pct=lvl, fan_rpm=1800 + i, lamp_on=True))
        self.mono.t += 200
        self.assertEqual(self.agg.flush(), [])  # 5-Minuten-Fenster läuft noch
        self.mono.t += 100
        (row,) = self.agg.flush()
        self.assertEqual(row["t"], "2027-01-15T08:00:00+00:00")
        self.assertEqual((row["temp_c"], row["rh"]), (24.5, 61.0))  # Mittel ohne Lücken
        self.assertEqual((row["fan_pct"], row["fan_rpm"], row["lamp_on"], row["lamp_pct"]), (50, 1801, True, None))
        self.assertEqual(self.agg.flush(), [])  # nichts doppelt

    def test_empty_samples_are_skipped(self):
        self.clock.set_server_now(T0)
        self.agg.add(self.mono(), self.sample())
        self.mono.t += 600
        self.assertEqual(self.agg.flush(), [])


class BufferTest(unittest.TestCase):
    def test_put_peek_drop_prune(self):
        buf = br.Buffer(":memory:", max_rows=3)
        buf.put([{"t": f"2027-01-15T08:{m:02d}:00+00:00", "temp_c": m} for m in (0, 5, 10)])
        buf.put([{"t": "2027-01-15T08:05:00+00:00", "temp_c": 99}])  # gleiche Zeit ersetzt
        self.assertEqual([r["temp_c"] for r in buf.peek(10)], [0, 99, 10])
        buf.put([{"t": "2027-01-15T08:15:00+00:00", "temp_c": 15}])  # Obergrenze: älteste fliegt raus
        self.assertEqual([r["temp_c"] for r in buf.peek(10)], [99, 10, 15])
        buf.drop(["2027-01-15T08:05:00+00:00"])
        self.assertEqual(buf.count(), 2)


class FakeConn:
    """Simuliertes Gerät: beantwortet einen Stufen-Befehl mit einer Statuszeile, wie das echte."""

    def __init__(self, on_data, reply=True):
        self.on_data, self.reply, self.connected, self.written = on_data, reply, True, []

    async def write(self, data: bytes):
        self.written.append(data)
        cmd, _flag, _product, dev_id, *value = data.decode().split("|")
        if self.reply and cmd == "2":
            self.on_data(status(dev_id, level=int(value[0])))
        if self.reply and cmd in ("55", "60"):  # Grenzen/Zeitplan kommen nicht zurück, nur die nächsten Statusmeldungen
            self.on_data(status(dev_id, level=40 if dev_id == FAN_ID else 36))
            asyncio.get_running_loop().call_later(0.01, lambda: self.on_data(status(dev_id, level=40 if dev_id == FAN_ID else 36)))

    async def close(self):
        self.connected = False


class FakeBackend:
    def __init__(self, names):
        self.names, self.scans, self.fail_connect = list(names), 0, False
        self.conns = {}

    async def scan(self, timeout):
        self.scans += 1
        return [br.Found(name=n, address=f"AA:{i}", rssi=-70) for i, n in enumerate(self.names)]

    async def connect(self, found, on_data, on_disconnect):
        if self.fail_connect:
            raise OSError("nicht erreichbar")
        conn = self.conns[found.name] = FakeConn(on_data)
        return conn


class FakeCloud:
    def __init__(self):
        self.calls, self.replies, self.fail = [], [], None

    async def rpc(self, fn, params):
        self.calls.append((fn, params))
        if self.fail:
            raise self.fail
        if fn == "bridge_register":
            return {"claimed": False, "pair_code": "ABCDEFGH"}
        return self.replies.pop(0) if self.replies else {"claimed": True, "now": T0, "fast": False, "pause_s": 0, "commands": []}


class LinkTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.mono = FakeMono()
        self.fan = br.DeviceLink(mh.parse_name(FAN), self.mono)
        self.fan.conn = FakeConn(self.fan.on_data)
        self.fan.on_data(status(FAN_ID, on=1, level=40))
        self.lamp = br.DeviceLink(mh.parse_name(LAMP), self.mono)
        self.lamp.conn = FakeConn(self.lamp.on_data)
        self.lamp.on_data(status(LAMP_ID, level=36))

    async def test_status_is_applied_and_goes_stale(self):
        self.assertEqual((self.fan.status.level, self.fan.status.temp_c, self.fan.fresh), (40, 22.0, True))
        self.mono.t += br.FRESH_S + 1
        self.assertFalse(self.fan.fresh)
        self.assertEqual(self.fan.snapshot()["state"]["online"], False)
        self.assertIsNone(self.fan.snapshot()["state"]["temp_c"])  # alte Werte nicht als aktuell ausgeben

    async def test_fan_level_is_written_clamped_and_confirmed(self):
        self.assertEqual(await self.fan.command("level", 3), (True, None))
        self.assertEqual(self.fan.conn.written, [f"2|0|32527|{FAN_ID}|25".encode()])
        self.assertEqual(self.fan.status.level, 25)

    async def test_fan_automation_limits_are_sent_and_remembered(self):
        saved = []
        self.fan.on_auto = lambda: saved.append(dict(self.fan.auto_cfg))
        self.assertEqual(self.fan.snapshot()["state"]["auto_cfg"], mh.AUTO_DEFAULT)
        cfg = {"t_min": -18, "t_max": 30, "rh_min": 40, "rh_max": 58}
        self.assertEqual(await self.fan.command("auto", 0, cfg), (True, None))
        self.assertEqual(self.fan.conn.written, [f"55|0|32527|{FAN_ID}|1|0,86|40,58|0".encode()])
        self.assertEqual((self.fan.snapshot()["state"]["auto_cfg"], saved), (cfg, [cfg]))
        self.assertEqual(await self.fan.command("auto", 0, {**cfg, "rh_max": 41}), (False, "invalid"))
        self.assertEqual(await self.lamp.command("auto", 0, cfg), (False, "unsupported"))
        self.assertEqual(len(self.fan.conn.written), 1)

    async def test_lamp_timer_is_sent_in_utc_and_remembered(self):
        saved = []
        self.lamp.on_auto = lambda: saved.append(dict(self.lamp.timer_cfg))
        with mock.patch.object(br, "local_to_utc", lambda hhmm: "05:00"):
            self.assertEqual(await self.lamp.command("timer", 0, {"start": "06:00", "minutes": 720}), (True, None))
        self.assertEqual(self.lamp.conn.written, [f"60|0|32527|{LAMP_ID}|1|05:00,720|0".encode()])
        self.assertEqual((self.lamp.timer_cfg, self.lamp.timer_utc), ({"start": "06:00", "minutes": 720}, "05:00"))
        self.assertEqual(saved, [{"start": "06:00", "minutes": 720}])
        self.assertEqual(self.lamp.snapshot()["state"]["timer_cfg"], {"start": "06:00", "minutes": 720})
        self.assertEqual(await self.lamp.command("timer", 0, {"start": "06:00", "minutes": 10}), (False, "invalid"))
        self.assertEqual(await self.fan.command("timer", 0, {"start": "06:00", "minutes": 720}), (False, "unsupported"))

    async def test_vpd_target_is_stored_without_writing(self):
        self.assertEqual(await self.fan.command("vpd", 0, {"vpd_min": 0.9}), (True, None))
        self.assertEqual((self.fan.vpd_min, self.fan.conn.written), (0.9, []))
        self.assertEqual(await self.fan.command("vpd", 0, {"vpd_min": 3}), (False, "invalid"))
        self.assertEqual(await self.fan.command("vpd", 0, {"vpd_min": None}), (True, None))
        self.assertIsNone(self.fan.snapshot()["state"]["vpd_min"])

    async def test_vpd_issue_reported_after_20_min(self):
        self.fan.check_vpd_issue(1000.0)
        self.assertIsNone(self.fan.vpd_issue)  # VPD-Steuerung aus → nie
        self.fan.vpd_min = 1.0  # 22 °C / 58,9 % → ~0,78 kPa: zu feucht
        self.fan.check_vpd_issue(1000.0)
        self.assertIsNone(self.fan.vpd_issue)
        self.fan.check_vpd_issue(1000.0 + br.VPD_ISSUE_S)
        self.assertEqual(self.fan.vpd_issue, {"kind": "humid", "since": 1000})
        self.assertEqual(self.fan.snapshot()["state"]["vpd_issue"], {"kind": "humid", "since": 1000})
        self.fan.vpd_min = 0.6  # Ziel erreicht → Meldung weg
        self.fan.check_vpd_issue(5000.0)
        self.assertIsNone(self.fan.vpd_issue)

    async def test_actions_with_side_effects_never_write(self):
        self.assertEqual(await self.fan.command("power", 0), (False, "unsupported"))  # würde die Automatik abschalten
        self.assertEqual(await self.lamp.command("level", 50), (False, "unsupported"))  # würde die Zeitschaltung abschalten
        self.assertEqual(await self.lamp.command("power", 1), (False, "unsupported"))
        self.assertEqual(await self.fan.command("explode", 1), (False, "unsupported"))
        self.assertEqual(self.fan.conn.written + self.lamp.conn.written, [])

    async def test_no_confirmation_is_reported(self):
        self.fan.conn.reply = False
        self.fan._mono = time.monotonic  # echte Zeit, damit die Wartefrist abläuft
        with mock.patch.object(br, "CONFIRM_S", 0.05):
            self.assertEqual(await self.fan.command("level", 50), (False, "no confirmation"))

    async def test_offline(self):
        self.fan.conn.connected = False
        self.assertEqual(await self.fan.command("level", 50), (False, "offline"))

    async def test_snapshot_has_no_credentials(self):
        blob = json.dumps([self.fan.snapshot(3), self.lamp.snapshot(None)])
        self.assertNotIn(SSID, blob)
        self.assertNotIn("passwort", blob)
        state = self.fan.snapshot(3)["state"]
        self.assertEqual((state["mode"], state["auto"], state["rpm"], state["fw"], state["clock_skew_s"]), ("auto", True, 1620, "1.8", 3))
        self.assertEqual(self.lamp.snapshot()["state"]["caps"], {"power": False, "level": False, "auto": False, "vpd": False, "timer": True, "ramp": True, "fanreg": False})

    async def test_debug_log_is_redacted(self):
        with self.assertLogs("bridge", level="DEBUG") as logs:
            self.fan.on_data(status(FAN_ID))
        text = "\n".join(logs.output)
        self.assertIn(FAN_ID, text)
        self.assertNotIn(SSID, text)
        self.assertNotIn("passwort", text)


class BridgeTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.mono = FakeMono()
        self.cloud = FakeCloud()
        self.backend = FakeBackend([LAMP, FAN, "MZ_HEATER9_32527_AAAAAAAAAAAA", "Fremdes Gerät"])
        cfg = br.Config(path=br.Path("/nonexistent/config.json"), supabase_url="x", anon_key="y", token="t" * 40)
        self.bridge = br.Bridge(cfg, self.cloud, self.backend, br.Buffer(":memory:"), self.mono)

    async def connect_all(self):
        await self.bridge.ble_step()
        self.backend.conns[FAN].on_data(status(FAN_ID, on=1, level=40))
        self.backend.conns[LAMP].on_data(status(LAMP_ID, on=1, level=36))

    async def test_discovers_and_connects_only_known_models(self):
        with self.assertLogs("bridge", level="INFO") as logs:
            await self.connect_all()
        self.assertEqual(sorted(l.ident.kind for l in self.bridge.links.values()), ["fan", "lamp"])
        self.assertTrue(all(l.connected for l in self.bridge.links.values()))
        self.assertTrue(any("Unbekanntes Modell" in line and "AAAAAAAAAAAA" not in line for line in logs.output))
        scans = self.backend.scans
        await self.bridge.ble_step()
        self.assertEqual(self.backend.scans, scans)  # alles verbunden → kein Dauerscan

    async def heal_run(self, seconds, broken):
        """Bluetooth-Schleife laufen lassen; `broken` = Namen, die sich nicht verbinden lassen. Rückgabe: (forget, reset-Zeiten)."""
        forgot, resets, connect = [], [], self.backend.connect

        async def fake_connect(found, on_data, on_disconnect):
            if found.name in broken:
                raise TimeoutError()
            return await connect(found, on_data, on_disconnect)

        async def forget(found):
            forgot.append(found.name)

        async def reset():
            resets.append(self.mono.t)

        self.backend.connect, self.backend.forget, self.backend.reset = fake_connect, forget, reset
        start = self.mono.t
        while self.mono.t < start + seconds:
            await self.bridge.ble_step()
            for name, dev in ((FAN, FAN_ID), (LAMP, LAMP_ID)):
                if name in self.backend.conns and self.bridge.links[dev].connected:
                    self.backend.conns[name].on_data(status(dev))
            self.mono.t += 5
        return forgot, [t - start for t in resets]

    async def test_heal_resets_adapter_when_nothing_connects(self):
        forgot, resets = await self.heal_run(900, {LAMP, FAN})
        self.assertEqual(set(forgot), {LAMP, FAN})
        self.assertEqual(len(resets), 2)  # nach 3 min, dann erst 10 min später wieder
        self.assertAlmostEqual(resets[0], br.HEAL_ALL_DOWN_S, delta=10)
        self.assertGreaterEqual(resets[1] - resets[0], br.HEAL_GAP_S)

    async def test_heal_spares_working_device(self):
        forgot, resets = await self.heal_run(500, {LAMP})
        self.assertEqual((set(forgot), resets), ({LAMP}, []))  # Lüfter bleibt verbunden
        _, resets = await self.heal_run(200, {LAMP})
        self.assertEqual(len(resets), 1)  # Lampe über 10 min weg → doch Adapter
        self.assertEqual((await self.heal_run(3000, {LAMP}))[1], [])  # Lüfter nicht alle 10 min mit abhängen

    async def test_heal_not_while_paused_or_fine(self):
        self.assertEqual(await self.heal_run(1200, set()), ([], []))
        self.bridge.pause_until = self.mono.t + 5000
        self.assertEqual(await self.heal_run(1200, {LAMP, FAN}), ([], []))

    async def test_heal_by_hand(self):
        self.assertEqual((await self.bridge.local_command({"action": "ble_reset"}))["ok"], True)
        self.assertEqual(len((await self.heal_run(10, set()))[1]), 1)

    async def test_status_is_routed_by_id_not_by_connection(self):
        await self.connect_all()
        # Mesh: Statuszeile der Lampe kommt über die Lüfter-Verbindung
        self.backend.conns[FAN].on_data(status(LAMP_ID, level=55, mode="cmd"))
        self.assertEqual((self.bridge.links[LAMP_ID].status.level, self.bridge.links[LAMP_ID].status.mode), (55, "cmd"))
        self.assertEqual(self.bridge.links[FAN_ID].status.level, 40)  # Lüfter unberührt

    async def test_local_status_file_for_display(self):
        import tempfile
        await self.connect_all()
        with tempfile.TemporaryDirectory() as d:
            self.bridge.status_file = br.Path(d) / "status.json"
            await self.bridge.status_step()
            text = self.bridge.status_file.read_text(encoding="utf-8")
        data = json.loads(text)
        kinds = {x["kind"]: x["state"] for x in data["devices"]}
        self.assertEqual((kinds["fan"]["level"], kinds["lamp"]["level"]), (40, 36))
        self.assertNotIn(SSID, text)
        # Verzeichnis fehlt → still nichts tun
        self.bridge.status_file = br.Path("/nonexistent-gb/status.json")
        await self.bridge.status_step()

    async def test_vpd_step_moves_rh_max(self):
        await self.connect_all()
        fan = self.bridge.links[FAN_ID]
        fan.vpd_min = 1.0
        self.backend.conns[FAN].on_data(status(FAN_ID, temp="25", rh="60"))
        await self.bridge.vpd_step()
        self.assertEqual(self.backend.conns[FAN].written[-1], f"55|0|32527|{FAN_ID}|1|0,100|40,57|0".encode())
        self.assertEqual(fan.auto_cfg["rh_max"], 57)
        n = len(self.backend.conns[FAN].written)
        self.backend.conns[FAN].on_data(status(FAN_ID, temp="27", rh="60"))
        await self.bridge.vpd_step()  # Mindestabstand: noch nicht erneut senden
        self.assertEqual(len(self.backend.conns[FAN].written), n)

    async def test_grow_card_is_cleaned(self):
        self.bridge.claimed = True
        self.cloud.replies = [{"phase": "Veg", "week": 5, "day": 2, "unit": "ppm500", "notes": "geheim",
                               "water": {"t": 1800000000, "ml": 1500, "mode": "x", "nutrients": True, "ec": 900, "ph": 5.9},
                               "ec": [[1, 800], ["x", 1], [2, 900, 1], [3, 950, "x"]]}]
        await self.bridge.grow_card_step()
        card = self.bridge.grow_card
        self.assertNotIn("notes", card)
        self.assertEqual(card["water"]["mode"], "hand")
        self.assertEqual(card["ec"], [[1, 800, 0], [2, 900, 1], [3, 950, 0]])
        self.cloud.replies = [None]
        await self.bridge.grow_card_step()
        self.assertIsNone(self.bridge.grow_card)
        self.cloud.fail = br.CloudError("Could not find the function")
        await self.bridge.grow_card_step()  # SQL fehlt → still weiter

    async def test_vpd_auto_follows_curve_rate_limited(self):
        await self.connect_all()
        fan = self.bridge.links[FAN_ID]
        now = 1_800_000_000.0
        fan.vpd_min = 0.8
        fan.vpd_auto.update(on=True, value=0.8, t=now - 86400)
        self.bridge.grow_card = {"phase": "Veg", "phase_start": now - 14 * 86400}  # Kurve: 1,0
        await self.bridge.vpd_auto_step(now)
        self.assertAlmostEqual(fan.vpd_min, 0.85)  # nur +0,05 nach einem Tag
        info = fan.vpd_auto_info
        self.assertEqual(info["phase"], "veg")
        self.assertAlmostEqual(info["end"], 1.2)
        # ohne Phase: letzter Wert bleibt
        self.bridge.grow_card = None
        await self.bridge.vpd_auto_step(now + 86400)
        self.assertAlmostEqual(fan.vpd_min, 0.85)
        # Hand-Eingabe = Untergrenze, Automatik bleibt an und hebt nur an, wenn die Kurve höher liegt
        ok, _ = await fan.command("vpd", 0, {"vpd_min": 0.9})
        self.assertTrue(ok)
        self.assertTrue(fan.vpd_auto["on"])
        self.assertAlmostEqual(fan.vpd_min, 0.9)
        self.bridge.grow_card = {"phase": "Veg", "phase_start": now - 14 * 86400}
        await self.bridge.vpd_auto_step(now + 2 * 86400)
        self.assertAlmostEqual(fan.vpd_min, 0.9)  # Kurve (begrenzt 0,85 → 0,90) noch nicht drüber
        await self.bridge.vpd_auto_step(now + 4 * 86400)
        self.assertAlmostEqual(fan.vpd_min, 1.0)  # jetzt hebt die Automatik an
        ok, _ = await fan.command("vpd", 0, {"vpd_min": 0.8})  # niedriger als die Kurve → Kurve gilt
        self.assertAlmostEqual(fan.vpd_min, 1.0)

    async def test_vpd_auto_local_switch(self):
        await self.connect_all()
        fan = self.bridge.links[FAN_ID]
        fan.vpd_min = 0.8
        res = await self.bridge.local_command({"action": "vpd_auto", "device_key": FAN_ID, "params": {"on": True, "ramp": {"veg": 14}}})
        self.assertEqual(res, {"ok": True, "error": None})
        self.assertTrue(fan.vpd_auto["on"])
        self.assertAlmostEqual(fan.vpd_auto["floor"], 0.8)  # bisheriges Ziel = Untergrenze
        res = await self.bridge.local_command({"action": "vpd_auto", "device_key": FAN_ID, "params": {"on": True, "floor": None}})
        self.assertTrue(res["ok"])
        self.assertIsNone(fan.vpd_auto["floor"])  # nur noch die Kurve
        self.assertEqual(fan.vpd_auto["ramp"]["veg"], 14)
        res = await self.bridge.local_command({"action": "vpd_auto", "device_key": LAMP_ID, "params": {"on": True}})
        self.assertFalse(res["ok"])

    async def test_vpd_step_hysteresis(self):
        await self.connect_all()
        fan = self.bridge.links[FAN_ID]
        fan.vpd_min = 1.0
        temps = [x / 10 for x in range(200, 300)]
        t57 = next(t for t in temps if br.mh.rh_for_vpd(t, 1.0) == 57)
        t58 = next(t for t in temps if br.mh.rh_for_vpd(t, 1.0) == 58)
        t56 = next(t for t in temps if br.mh.rh_for_vpd(t, 1.0) == 56)
        self.backend.conns[FAN].on_data(status(FAN_ID, temp=str(t57), rh="60"))
        await self.bridge.vpd_step()
        self.assertEqual(fan.auto_cfg["rh_max"], 57)
        n = len(self.backend.conns[FAN].written)
        fan.vpd_sent_at = -1e9
        self.backend.conns[FAN].on_data(status(FAN_ID, temp=str(t58), rh="60"))
        await self.bridge.vpd_step()  # +1 % → nicht anheben
        self.assertEqual(len(self.backend.conns[FAN].written), n)
        self.backend.conns[FAN].on_data(status(FAN_ID, temp=str(t56), rh="60"))
        await self.bridge.vpd_step()  # −1 % → sofort senken
        self.assertEqual(fan.auto_cfg["rh_max"], 56)

    async def test_fanreg_cloud_command(self):
        await self.connect_all()
        fan = self.bridge.links[FAN_ID]
        await self.bridge.run_commands([{"id": "c1", "device_key": FAN_ID, "action": "fanreg", "value": 0, "params": {"on": True, "min": 30, "max": 55}}])
        self.assertEqual(self.bridge.acks[-1], {"id": "c1", "ok": True, "error": None})
        self.assertEqual(fan.fanreg, {"on": True, "min": 30, "max": 55})
        await self.bridge.run_commands([{"id": "c2", "device_key": FAN_ID, "action": "fanreg", "value": 0, "params": {"on": True, "min": 10, "max": 55}}])
        self.assertEqual(self.bridge.acks[-1]["ok"], False)

    async def test_fanreg_learning_survives_restart(self):
        await self.connect_all()
        fan = self.bridge.links[FAN_ID]
        learned = {"on|8": {"35": [1.04, 27.3, 9.5, 4], "40": [1.06, 27.0, 9.6, 3]}}
        fan.fanreg_tuner = br.FanTuner(learned, {"on": 35})
        with tempfile.TemporaryDirectory() as tmp:
            self.bridge.cfg.path = br.Path(tmp) / "config.json"
            self.bridge._save_settings()
            fan.fanreg_tuner = br.FanTuner()
            self.bridge._restore_settings(fan)
        self.assertEqual((fan.fanreg_tuner.learn, fan.fanreg_tuner.best), (learned, {"on": 35}))

    async def test_night_learning_before_dehumidifier_fix_is_dropped(self):
        await self.connect_all()
        fan = self.bridge.links[FAN_ID]
        with tempfile.TemporaryDirectory() as tmp:
            self.bridge.cfg.path = br.Path(tmp) / "config.json"
            row = {"35": [1.5, 29.0, 8.5, 4]}
            self.bridge._settings_file.write_text(json.dumps({fan.ident.dev_id: {
                "fanreg_learn5": {"on|8": row, "off|8": row}, "fanreg_best5": {"on": 42, "off": 34}}}), encoding="utf-8")
            self.bridge._restore_settings(fan)
        self.assertEqual((fan.fanreg_tuner.learn, fan.fanreg_tuner.best), ({"on|8": row}, {"on": 42}))

    async def test_fanreg_flow(self):
        await self.connect_all()
        fan = self.bridge.links[FAN_ID]
        conn = self.backend.conns[FAN]
        fan.vpd_min = 1.2
        self.bridge.utcnow = lambda: self.at(20, 0)  # mitten in der Lichtphase
        before = dict(fan.auto_cfg)
        res = await self.bridge.local_command({"action": "fanreg", "device_key": FAN_ID, "params": {"on": True, "min": 25, "max": 60}})
        self.assertEqual(res, {"ok": True, "error": None})
        self.assertEqual(conn.written[-1], f"55|0|32527|{FAN_ID}|1|0,100|20,22|0".encode())  # Dauerlauf
        self.assertEqual(fan.fanreg_prev, {"auto": before, "level": 40})
        # zu feucht (VPD ~0,95 < 1,2): erst messen (ein Zyklus), dann mehr Abluft probieren
        self.bridge.outdoor = {"temp": 21.5, "rh": 65.0, "t": time.time()}
        n = len(conn.written)
        for _ in range(int(br.FANREG_CYCLE_S // 60)):
            self.backend.conns[LAMP].on_data(status(LAMP_ID))
            conn.on_data(status(FAN_ID, level=40, temp="27.5", rh="63"))
            await self.bridge.fanreg_step()
            self.mono.t += 60
        self.assertEqual(len(conn.written), n)
        self.assertEqual(fan.snapshot()["state"]["fanreg"]["phase"], "measure")
        await self.bridge.vpd_step()  # VPD-Steuerung fasst rF-Max nicht an, solange die Regelung läuft
        self.assertEqual(len(conn.written), n)
        conn.on_data(status(FAN_ID, level=40, temp="27.5", rh="63"))
        await self.bridge.fanreg_step()
        # Schätzung (< 40 %) wird nur angezeigt; gesteuert wird nach Messung: zu feucht → mehr Abluft probieren
        self.assertEqual(conn.written[-1], f"2|0|32527|{FAN_ID}|45".encode())
        state = fan.snapshot()["state"]["fanreg"]
        self.assertEqual(state["phase"], "search")
        self.assertIn("mehr Abluft probieren", state["reason"])
        self.assertLess(state["best"]["level"], 40)
        # Aus → alte Grenzen und Stufe zurück
        res = await self.bridge.local_command({"action": "fanreg", "device_key": FAN_ID, "params": {"on": False}})
        self.assertTrue(res["ok"])
        self.assertEqual(conn.written[-2], f"55|0|32527|{FAN_ID}|1|0,100|{before['rh_min']},{before['rh_max']}|0".encode())
        self.assertEqual(conn.written[-1], f"2|0|32527|{FAN_ID}|40".encode())
        self.assertIsNone(fan.fanreg_prev)
        bad = await self.bridge.local_command({"action": "fanreg", "device_key": FAN_ID, "params": {"min": 10}})
        self.assertFalse(bad["ok"])

    async def light_change_run(self, minutes, climate, on, learned=None):
        """Regelung minütlich laufen lassen; Lüfter übernimmt jede gesendete Stufe. Rückgabe: Stufe je Minute."""
        await self.connect_all()
        fan, lamp = self.bridge.links[FAN_ID], self.bridge.links[LAMP_ID]
        lamp.timer_cfg, lamp.ramp_cfg = {"start": "14:00", "minutes": 1080}, {"rise": 30, "set": 30, "level": 36}  # Licht 14–8 Uhr
        fan.vpd_min, fan.fanreg = 1.2, {"on": True, "min": 25, "max": 60}
        fan.auto_cfg = {**fan.auto_cfg, **br.FANREG_ALWAYS}
        fan.fanreg_tuner = br.FanTuner(best=learned or {})
        level, levels = 40, []
        for i in minutes:
            now = self.at(1, 0) + timedelta(minutes=i)
            self.bridge.utcnow = lambda: now
            self.bridge.outdoor = {"temp": 21.0, "rh": 55.0, "t": time.time()}
            self.backend.conns[LAMP].on_data(status(LAMP_ID, on=on(i)))
            t, rh = climate(i)
            self.backend.conns[FAN].on_data(status(FAN_ID, level=level, temp=str(t), rh=str(rh)))
            n = len(self.backend.conns[FAN].written)
            task = asyncio.create_task(self.bridge.fanreg_step())
            await asyncio.sleep(0)
            for _ in range(200):
                if task.done() or len(self.backend.conns[FAN].written) > n:
                    break
                await asyncio.sleep(0.005)
            sent = self.backend.conns[FAN].written[n:]
            if sent:
                level = int(sent[-1].decode().rsplit("|", 1)[1])
                self.backend.conns[FAN].on_data(status(FAN_ID, level=level, temp=str(t), rh=str(rh)))
            await task
            levels.append(level)
            self.mono.t += 60
        return levels, fan

    async def test_light_off_vents_moisture_ahead(self):
        # Minuten ab 01:00; Sonnenuntergang 07:30 (390), aus 08:00 (420), Vorausschau bis 08:30 (450)
        levels, fan = await self.light_change_run(range(385, 455), lambda i: (26.0, 65) if i < 440 else (21.0, 55),
                                                  lambda i: 1 if i < 420 else 0, {"off": 30})
        self.assertEqual(levels[4], 40)   # 07:29: noch normal
        self.assertEqual(levels[5], 60)   # 07:30: Feuchte raus, bevor es kühl wird
        self.assertEqual(levels[54], 60)
        self.assertEqual(levels[55], 30)  # Überschuss weg → beste Nacht-Stufe
        self.assertEqual((levels[-1], fan.fan_trans, fan.fanreg_tuner.phase), (30, None, "measure"))

    async def test_grow_info_survives_network_drop(self):
        self.bridge.claimed, self.bridge.grow_card = True, {"phase": "Veg"}
        self.cloud.fail = TimeoutError()
        await self.bridge.grow_card_step()
        self.assertEqual(self.bridge.grow_card, {"phase": "Veg"})

    async def test_light_off_dry_tent_stays_quiet(self):
        # 29.12.: 29,5 °C / 47 % mit Entfeuchter → keine volle Abluft; wird es beim Abkühlen feucht, doch
        dry, _ = await self.light_change_run(range(385, 455), lambda i: (29.5, 47) if i < 420 else (21.0, 50),
                                             lambda i: 1 if i < 420 else 0, {"off": 30})
        self.assertNotIn(60, dry)

    async def test_light_off_vents_when_it_turns_humid(self):
        late, _ = await self.light_change_run(range(385, 430), lambda i: (29.5, 47) if i < 405 else (24.0, 66),
                                              lambda i: 1 if i < 420 else 0, {"off": 30})
        self.assertNotIn(60, late[:20])
        self.assertEqual(late[20], 60)

    async def test_light_off_does_not_overcool(self):
        levels, _ = await self.light_change_run(range(385, 455), lambda i: (26.0, 65) if i < 400 else (18.5, 90),
                                                lambda i: 1 if i < 420 else 0, {"off": 30})
        self.assertEqual((levels[10], levels[16], levels[-1]), (60, 30, 30))

    async def test_light_on_goes_to_day_level(self):
        # 14:00 = Minute 780; Sonnenaufgang 30 min + 10 min
        levels, fan = await self.light_change_run(range(778, 822), lambda i: (22.0, 70), lambda i: 0 if i < 780 else 1, {"on": 44})
        self.assertEqual((levels[1], levels[2], levels[-1]), (40, 44, 44))
        self.assertIsNone(fan.fan_trans)

    def test_light_change_window(self):
        ramp = {"rise": 30, "set": 30, "level": 60}
        self.assertEqual(br.light_change(0, 960, ramp), ("dawn", 40))
        self.assertIsNone(br.light_change(40, 960, ramp))
        self.assertEqual(br.light_change(930, 960, ramp), ("dusk", 60))
        self.assertIsNone(br.light_change(990, 960, ramp))
        self.assertIsNone(br.light_change(0, 1440, ramp))

    def at(self, hh, mm):  # Ortszeit Berlin im Winter = UTC+1
        return br.datetime(2026, 11, 15, hh - 1, mm, tzinfo=br.timezone.utc)

    async def lamp_ready(self, ramp, level=36, on=1, mode="auto"):
        await self.connect_all()
        lamp = self.bridge.links[LAMP_ID]
        lamp.ramp_cfg, lamp.timer_cfg, lamp.timer_utc = ramp, {"start": "14:00", "minutes": 1200}, "13:00"
        self.backend.conns[LAMP].on_data(status(LAMP_ID, on=on, level=level, mode=mode))
        self.backend.conns[LAMP].written.clear()
        return lamp

    async def test_ramp_dims_only_when_on_and_restores_timer(self):
        await self.lamp_ready({"rise": 30, "set": 60, "level": 36})
        await self.bridge.ramp_step(self.at(14, 15))  # Sonnenaufgang Mitte
        self.assertEqual(self.backend.conns[LAMP].written, [f"2|0|32527|{LAMP_ID}|23".encode()])
        self.backend.conns[LAMP].written.clear()
        await self.bridge.ramp_step(self.at(15, 0))  # Plateau: Ziel + Zeitschaltung
        w = self.backend.conns[LAMP].written
        self.assertEqual(w[0], f"2|0|32527|{LAMP_ID}|36".encode())
        self.assertTrue(w[1].startswith(f"60|0|32527|{LAMP_ID}|1|".encode()))

    async def test_lamp_off_is_never_touched(self):
        await self.lamp_ready({"rise": 30, "set": 60, "level": 36}, on=0)
        await self.bridge.ramp_step(self.at(14, 10))
        self.assertEqual(self.backend.conns[LAMP].written, [])

    async def lamp_again(self, at, **kw):
        self.mono.t += 60
        self.backend.conns[LAMP].on_data(status(LAMP_ID, **kw))
        await self.bridge.ramp_step(at)
        return self.backend.conns[LAMP].written

    async def test_lamp_off_in_light_gets_timer_back_after_wait(self):
        # Regler am Gerät versehentlich verstellt: Lampe aus in der Lichtphase → nach 10 min Zeitschaltung neu
        await self.lamp_ready({"rise": 0, "set": 0, "level": 36}, on=0, mode="cmd")
        await self.bridge.ramp_step(self.at(20, 0))
        for _ in range(9):
            self.assertEqual(await self.lamp_again(self.at(20, 5), on=0, level=36, mode="cmd"), [])
        w = await self.lamp_again(self.at(20, 10), on=0, level=36, mode="cmd")
        self.assertEqual(len(w), 1)
        self.assertTrue(w[0].startswith(f"60|0|32527|{LAMP_ID}|1|".encode()))  # nur Zeitschaltung, kein Dimmen/Einschalten
        self.assertEqual([a[0] for a in self.bridge.sent_alerts], ["Lampe aus in der Lichtphase"])
        w.clear()
        self.assertEqual(await self.lamp_again(self.at(20, 11), on=0, level=36, mode="cmd"), [])  # höchstens alle 5 min
        await self.lamp_again(self.at(20, 12), on=1, level=36, mode="auto")  # läuft wieder → zurückgesetzt
        self.assertIsNone(self.bridge.links[LAMP_ID].lamp_wrong)

    async def test_lamp_on_in_dark_auto_gets_timer_back(self):
        await self.lamp_ready({"rise": 0, "set": 0, "level": 36}, on=1, mode="auto")
        await self.bridge.ramp_step(self.at(11, 0))  # Dunkelphase 10:00–14:00
        for _ in range(9):
            self.assertEqual(await self.lamp_again(self.at(11, 5), on=1, level=36, mode="auto"), [])
        w = await self.lamp_again(self.at(11, 10), on=1, level=36, mode="auto")
        self.assertTrue(w and w[0].startswith(f"60|0|32527|{LAMP_ID}|1|".encode()))
        self.assertEqual([a[0] for a in self.bridge.sent_alerts], ["Lampe an in der Dunkelphase"])

    async def test_manual_lamp_in_dark_gets_timer_back(self):
        await self.lamp_ready({"rise": 0, "set": 0, "level": 36}, level=10, mode="cmd")
        await self.bridge.ramp_step(self.at(11, 0))  # Dunkelphase 10:00–14:00
        w = self.backend.conns[LAMP].written
        self.assertEqual(len(w), 1)
        self.assertTrue(w[0].startswith(f"60|0|32527|{LAMP_ID}|1|".encode()))
        self.assertEqual([a[0] for a in self.bridge.sent_alerts], ["Lampe in der Dunkelphase an"])

    async def test_sunset_end_hands_over_without_alert(self):
        await self.lamp_ready({"rise": 30, "set": 30, "level": 36}, level=1, mode="cmd")
        await self.bridge.ramp_step(self.at(10, 0))  # Ende des Sonnenuntergangs
        w = self.backend.conns[LAMP].written
        self.assertTrue(w and w[0].startswith(f"60|0|32527|{LAMP_ID}|1|".encode()))
        self.assertEqual(self.bridge.sent_alerts, [])

    async def test_dial_mode_adc_gets_timer_back_after_wait(self):
        # „adc“ = Drehregler am Gerät (21.12.): erst nach 10 min zurück auf Zeitschaltung, auch nicht dimmen
        lamp = await self.lamp_ready({"rise": 30, "set": 30, "level": 50}, level=24, mode="adc")
        self.assertEqual(lamp.status.mode, "adc")
        await self.bridge.ramp_step(self.at(15, 0))
        for _ in range(9):
            self.assertEqual(await self.lamp_again(self.at(15, 5), on=1, level=24, mode="adc"), [])
        w = await self.lamp_again(self.at(15, 10), on=1, level=24, mode="adc")
        self.assertEqual(len(w), 1)
        self.assertTrue(w[0].startswith(f"60|0|32527|{LAMP_ID}|1|".encode()))
        self.assertEqual([a[0] for a in self.bridge.sent_alerts], ["Lampe am Drehregler verstellt"])
        self.assertIn("24 %", self.bridge.sent_alerts[0][1])
        self.assertEqual([a["title"] for a in self.bridge.local_status()["alerts"]], ["Lampe am Drehregler verstellt"])

    async def test_plateau_without_ramp_does_nothing_when_all_fine(self):
        await self.lamp_ready({"rise": 0, "set": 0, "level": 36})
        await self.bridge.ramp_step(self.at(20, 0))
        self.assertEqual(self.backend.conns[LAMP].written, [])

    async def test_local_command_uses_same_checks(self):
        await self.connect_all()
        self.assertEqual(await self.bridge.local_command({"action": "level", "device_key": FAN_ID, "value": 45}), {"ok": True, "error": None})
        self.assertEqual((await self.bridge.local_command({"action": "level", "device_key": LAMP_ID, "value": 45}))["ok"], False)
        self.assertEqual((await self.bridge.local_command({"action": "power", "device_key": FAN_ID, "value": 0}))["error"], "unsupported")
        self.assertEqual((await self.bridge.local_command({"action": "level", "device_key": "X"}))["error"], "unknown device")

    async def test_alerts_after_delay_and_all_clear(self):
        await self.connect_all()
        fan = self.bridge.links[FAN_ID]
        self.backend.conns[FAN].on_data(status(FAN_ID, temp="41"))
        await self.bridge.alert_step()
        self.assertEqual(self.bridge.sent_alerts, [])  # erst nach 10 min
        self.assertEqual(self.bridge.local_status()["alerts"], [])
        self.mono.t += br.ALERT_CLIMATE_S
        self.backend.conns[FAN].on_data(status(FAN_ID, temp="41"))
        self.backend.conns[LAMP].on_data(status(LAMP_ID))
        await self.bridge.alert_step()
        self.assertEqual([a[0] for a in self.bridge.sent_alerts], ["Zelt zu heiß"])
        await self.bridge.alert_step()
        self.assertEqual(len(self.bridge.sent_alerts), 1)  # nicht doppelt
        self.assertEqual([a["title"] for a in self.bridge.local_status()["alerts"]], ["Zelt zu heiß"])  # fürs Display
        fan.vpd_issue = {"kind": "humid", "since": 0}
        self.backend.conns[FAN].on_data(status(FAN_ID, temp="24"))
        await self.bridge.alert_step()
        self.assertEqual([a[0] for a in self.bridge.sent_alerts], ["Zelt zu heiß", "Wieder in Ordnung"])  # VPD nie per Push
        self.assertEqual(self.bridge.local_status()["alerts"], [])

    async def test_air_hint_when_room_is_too_humid(self):
        await self.connect_all()
        fan = self.bridge.links[FAN_ID]
        fan.vpd_min = 1.2

        async def step(rh_out, rh_in="66"):
            self.bridge.outdoor = {"temp": 21.3, "rh": rh_out, "t": time.time()}
            self.backend.conns[FAN].on_data(status(FAN_ID, temp="27.2", rh=rh_in))
            self.backend.conns[LAMP].on_data(status(LAMP_ID))
            await self.bridge.air_step()

        await step(68.0)
        self.assertIsNone(self.bridge.air_hint)  # erst nach 30 min
        self.mono.t += br.AIR_HINT_WAIT_S
        await step(68.0)
        self.assertEqual(self.bridge.local_status()["air_hint"]["vpd"], round(mh.vpd(27.2, 66.0), 2))
        self.assertEqual([a[0] for a in self.bridge.sent_alerts], ["Raumluft zu feucht – bitte lüften"])
        self.mono.t += 3600
        await step(68.0)
        self.assertEqual(len(self.bridge.sent_alerts), 1)  # höchstens alle 6 h
        await step(50.0)  # gelüftet
        self.assertIsNone(self.bridge.air_hint)
        self.mono.t += 7 * 3600
        for _ in range(2):  # Raumluft trocken, Zelt trotzdem feucht → Sache des Lüfters, kein Hinweis
            await step(50.0)
            self.mono.t += br.AIR_HINT_WAIT_S
        self.assertEqual(len(self.bridge.sent_alerts), 1)

    async def test_offline_alert_not_during_pause(self):
        await self.connect_all()
        self.bridge.pause_until = self.mono() + 3600
        self.mono.t += br.FRESH_S + br.ALERT_OFFLINE_S + 1
        await self.bridge.alert_step()
        self.mono.t += 1
        await self.bridge.alert_step()
        self.assertEqual(self.bridge.sent_alerts, [])

    async def test_backoff_after_failed_connect(self):
        self.backend.fail_connect = True
        await self.bridge.ble_step()
        link = next(iter(self.bridge.links.values()))
        self.assertFalse(link.connected)
        self.assertGreater(link.next_try, self.mono())
        scans = self.backend.scans
        await self.bridge.ble_step()
        self.assertEqual(self.backend.scans, scans)  # wartet die Sperrfrist ab

    async def test_silent_connection_is_renewed(self):
        await self.connect_all()
        old = self.backend.conns[FAN]
        self.mono.t += br.SILENT_S + 1
        self.backend.conns[LAMP].on_data(status(LAMP_ID))  # Lampe meldet sich weiter, Lüfter schweigt
        await self.bridge.ble_step()
        self.assertFalse(old.connected)
        self.assertIsNot(self.backend.conns[FAN], old)
        self.assertTrue(self.bridge.links[FAN_ID].connected)

    async def test_device_clock_is_set_like_the_original_app(self):
        await self.bridge.sync_once()  # Uhr aus der Datenbank
        await self.connect_all()
        for name in (LAMP, FAN):
            self.assertEqual(self.backend.conns[name].written, [f"6|1|32527|ALL|{int(T0)}".encode()])
        # Uhr des Lüfters läuft 10 min falsch (z. B. nach Stromausfall) → wird nachgestellt, aber nicht dauernd
        self.mono.t += br.CLOCK_RETRY_S + 1
        self.backend.conns[FAN].on_data(status(FAN_ID, t=int(T0) - 600))
        self.backend.conns[LAMP].on_data(status(LAMP_ID, t=int(T0 + br.CLOCK_RETRY_S)))
        await self.bridge.ble_step()
        self.assertEqual(len(self.backend.conns[FAN].written), 2)
        self.assertEqual(len(self.backend.conns[LAMP].written), 1)  # Lampenuhr stimmt
        await self.bridge.ble_step()
        self.assertEqual(len(self.backend.conns[FAN].written), 2)

    async def test_clock_is_never_set_without_database_time(self):
        await self.connect_all()  # noch kein Abgleich → Uhr unbekannt
        await self.bridge.ble_step()
        self.assertEqual(self.backend.conns[FAN].written + self.backend.conns[LAMP].written, [])
        await self.bridge.sync_once()
        await self.bridge.ble_step()
        self.assertEqual(len(self.backend.conns[FAN].written), 1)  # wird nachgeholt

    async def test_pause_releases_bluetooth_and_resumes(self):
        await self.connect_all()
        self.cloud.replies = [{"claimed": True, "now": T0, "fast": False, "pause_s": 600, "commands": []}]
        await self.bridge.sync_once()
        await self.bridge.ble_step()
        self.assertFalse(any(l.connected for l in self.bridge.links.values()))
        self.mono.t += 601  # zählt lokal herunter, auch ohne Internet
        await self.bridge.ble_step()
        self.assertTrue(all(l.connected for l in self.bridge.links.values()))

    async def test_sync_sends_states_and_keeps_readings_until_confirmed(self):
        await self.connect_all()
        self.assertEqual(await self.bridge.sync_once(), br.SYNC_IDLE_S)  # Uhr wird gesetzt
        await self.bridge.sample_step()
        self.mono.t += 600
        self.cloud.fail = OSError("kein Internet")
        with self.assertRaises(OSError):
            await self.bridge.sync_once()
        self.assertEqual(self.bridge.buffer.count(), 1)  # bleibt im Puffer
        self.cloud.fail = None
        await self.bridge.sync_once()
        fn, params = self.cloud.calls[-1]
        self.assertEqual(fn, "bridge_sync")
        row = params["p_readings"][0]
        self.assertEqual((row["lamp_pct"], row["lamp_on"], row["fan_pct"], row["temp_c"], row["rh"], row["fan_rpm"]), (36, True, 40, 22.0, 58.9, 1620))
        self.assertIn("vpd_target", row)  # Ziel wird mitgeschickt (None = VPD-Steuerung aus)
        self.assertEqual({s["kind"] for s in params["p_states"]}, {"lamp", "fan"})
        self.assertEqual(self.bridge.buffer.count(), 0)
        blob = json.dumps([p for _fn, p in self.cloud.calls])
        self.assertNotIn(SSID, blob)  # nichts davon verlässt den Pi
        self.assertNotIn("passwort", blob)

    async def test_stopped_fan_is_logged_as_zero(self):
        await self.connect_all()
        self.backend.conns[FAN].on_data(status(FAN_ID, on=0, level=40, rpm=0))
        await self.bridge.sync_once()
        await self.bridge.sample_step()
        self.mono.t += 600
        await self.bridge.sync_once()
        self.assertEqual(self.cloud.calls[-1][1]["p_readings"][0]["fan_pct"], 0)

    async def test_sensor_glitch_is_not_logged(self):
        await self.connect_all()
        await self.bridge.sync_once()
        self.backend.conns[FAN].on_data(status(FAN_ID, temp="22", rh="100"))  # Aussetzer
        await self.bridge.sample_step()
        self.backend.conns[FAN].on_data(status(FAN_ID, temp="22", rh="60"))
        await self.bridge.sample_step()
        self.mono.t += 600
        await self.bridge.sync_once()
        row = self.cloud.calls[-1][1]["p_readings"][0]
        self.assertEqual((row["temp_c"], row["rh"]), (22.0, 60.0))  # Mittel nur aus dem gültigen Wert
        self.assertIsNotNone(row["fan_pct"])  # Lüfterstufe wird trotzdem erfasst

    async def test_stale_status_is_not_logged(self):
        await self.connect_all()
        self.mono.t += br.FRESH_S + 1
        await self.bridge.sample_step()
        self.bridge.clock.set_server_now(T0)
        self.mono.t += 600
        self.assertEqual(self.bridge.agg.flush(), [])

    async def test_commands_are_acked_on_next_sync(self):
        await self.connect_all()
        self.cloud.replies = [
            {"claimed": True, "now": T0, "fast": True, "pause_s": 0, "commands": [
                {"id": "c1", "device_key": FAN_ID, "action": "level", "value": 45},
                {"id": "c2", "device_key": LAMP_ID, "action": "level", "value": 45},
                {"id": "c3", "device_key": "FFFFFFFFFFFF", "action": "level", "value": 45},
            ]}
        ]
        self.assertEqual(await self.bridge.sync_once(), 0.0)  # sofort erneut abgleichen
        self.assertEqual(self.backend.conns[FAN].written, [f"2|0|32527|{FAN_ID}|45".encode()])
        self.assertEqual(self.backend.conns[LAMP].written, [])
        self.assertEqual(await self.bridge.sync_once(), br.SYNC_IDLE_S)
        self.assertEqual(self.cloud.calls[-1][1]["p_acks"], [
            {"id": "c1", "ok": True, "error": None},
            {"id": "c2", "ok": False, "error": "unsupported"},
            {"id": "c3", "ok": False, "error": "unknown device"},
        ])
        self.assertEqual(self.bridge.acks, [])

    async def test_only_the_last_value_per_device_is_executed(self):
        await self.connect_all()
        self.cloud.replies = [
            {"claimed": True, "now": T0, "fast": True, "pause_s": 0, "commands": [
                {"id": "a", "device_key": FAN_ID, "action": "level", "value": 43},
                {"id": "b", "device_key": FAN_ID, "action": "level", "value": 44},
                {"id": "c", "device_key": FAN_ID, "action": "level", "value": 45},
            ]}
        ]
        await self.bridge.sync_once()
        self.assertEqual(self.backend.conns[FAN].written, [f"2|0|32527|{FAN_ID}|45".encode()])
        self.assertEqual([(a["id"], a["ok"], a["error"]) for a in self.bridge.acks],
                         [("a", False, "superseded"), ("b", False, "superseded"), ("c", True, None)])

    async def test_unknown_bridge_registers_and_unclaimed_keeps_data(self):
        self.cloud.fail = br.CloudError("unknown bridge")
        with self.assertRaises(br.CloudError):  # Registrieren scheitert hier ebenfalls → wird weitergereicht
            await self.bridge.sync_once()
        self.assertEqual(self.cloud.calls[-1][0], "bridge_register")
        self.cloud.fail = None
        self.cloud.replies = [{"claimed": False, "now": T0}]
        self.bridge.buffer.put([{"t": "2027-01-15T08:00:00+00:00", "temp_c": 24}])
        self.assertEqual(await self.bridge.sync_once(), br.SYNC_IDLE_S)
        self.assertIs(self.bridge.claimed, False)
        self.assertEqual(self.bridge.buffer.count(), 1)  # nichts verwerfen, solange ungekoppelt

    async def test_fast_polling_while_app_is_watching(self):
        self.cloud.replies = [{"claimed": True, "now": T0, "fast": True, "pause_s": 0, "commands": []}]
        self.assertEqual(await self.bridge.sync_once(), br.SYNC_FAST_S)



class OutdoorBridgeTest(unittest.IsolatedAsyncioTestCase):
    """Außensensor: eintragen über die lokale Schnittstelle, Werte aus Werbepaketen, Bind Key nie im Status/Log."""

    MAC = "A4:C1:38:77:B1:A2"
    KEY = "b853075158487ca39a5b5ea9c5acfd1f"
    MI_TH = bytes.fromhex("58585b0507a2b17738c1a40ddca004e9817c01000099ac4742")

    async def asyncSetUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        cfg = br.Config(path=br.Path(self.tmp.name) / "config.json", supabase_url="x", anon_key="y", token="t" * 40)
        self.bridge = br.Bridge(cfg, FakeCloud(), FakeBackend([]), br.Buffer(":memory:"), FakeMono())

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def test_configure_and_read(self):
        with self.assertLogs("bridge", level="INFO") as logs:
            res = await self.bridge.local_command({"action": "outdoor", "params": {"mac": self.MAC.lower(), "key": self.KEY}})
            self.assertEqual(res, {"ok": True, "error": None})
            self.bridge.on_adv(self.MAC, {"0000fe95-0000-1000-8000-00805f9b34fb": self.MI_TH}, -50)
        self.assertNotIn(self.KEY, "\n".join(logs.output))
        view = self.bridge.outdoor_view()
        self.assertEqual((view["temp"], view["rh"], view["rssi"]), (21.5, 50.0, -50))
        self.assertNotIn(self.KEY, json.dumps(self.bridge.local_status()))
        self.assertNotIn(self.KEY, json.dumps(self.bridge.info()))
        # Einstellung überlebt einen Neustart
        again = br.Bridge(self.bridge.cfg, FakeCloud(), FakeBackend([]), br.Buffer(":memory:"), FakeMono())
        self.assertEqual(again.outdoor_cfg, {"mac": self.MAC, "key": self.KEY})

    async def test_outdoor_in_history(self):
        await self.bridge.local_command({"action": "outdoor", "params": {"mac": self.MAC, "key": self.KEY}})
        await self.bridge.sample_step()
        self.assertEqual(len(self.bridge.agg._samples), 0)  # noch keine Werte → nichts im Verlauf
        self.bridge.on_adv(self.MAC, {"0000fe95-0000-1000-8000-00805f9b34fb": self.MI_TH}, -50)
        await self.bridge.sample_step()
        sample = self.bridge.agg._samples[-1][1]
        self.assertEqual((sample["out_temp_c"], sample["out_rh"]), (21.5, 50.0))

    async def test_other_devices_and_wrong_key_ignored(self):
        await self.bridge.local_command({"action": "outdoor", "params": {"mac": self.MAC, "key": "00" * 16}})
        self.bridge.on_adv(self.MAC, {"0000fe95-0000-1000-8000-00805f9b34fb": self.MI_TH}, -50)
        self.bridge.on_adv("11:22:33:44:55:66", {"0000fe95-0000-1000-8000-00805f9b34fb": self.MI_TH}, -50)
        self.assertIsNone(self.bridge.outdoor_view())

    async def test_invalid_and_remove(self):
        self.assertEqual((await self.bridge.local_command({"action": "outdoor", "params": {"mac": "x"}}))["ok"], False)
        await self.bridge.local_command({"action": "outdoor", "params": {"mac": self.MAC}})
        self.assertEqual(self.bridge.outdoor_cfg, {"mac": self.MAC, "key": None})
        await self.bridge.local_command({"action": "outdoor", "params": {"mac": None}})
        self.assertIsNone(self.bridge.outdoor_cfg)



class FanTunerTest(unittest.TestCase):
    """Sweet-Spot-Suche gegen ein einfaches Zeltmodell: Abluft f senkt Temperatur und Feuchte je ~1/f."""

    @staticmethod
    def tent(f, heat, moist, t_out=21.0, ah_out=12.0):
        t = t_out + heat / f
        ah = ah_out + moist / f
        rh = min(99.0, ah / br.abs_humidity(t, 100) * 100)
        return t, br.mh.vpd(t, rh)

    def run_model(self, heat, moist, target=1.2, start=40, hours=12):
        tuner, level, t, levels = br.FanTuner(), start, 0.0, []
        while t < hours * 3600:
            temp, vpd = self.tent(level, heat, moist)
            tuner.add(t, vpd, temp, (True, 60))
            level, _ = tuner.decide(t, level, 25, 60, target, temp, None)
            levels.append(level)
            t += 60
        costs = {f: br.fanreg_cost(self.tent(f, heat, moist)[1], self.tent(f, heat, moist)[0], target) for f in range(25, 61)}
        tail = levels[len(levels) // 2:]
        mean_cost = sum(costs[f] for f in tail) / len(tail)
        return mean_cost, min(costs.values()), costs, tail

    def test_finds_sweet_spot_heat_dominated(self):
        # Wärme überwiegt (wie im Zelt am 20.12.): mehr Abluft senkt den VPD → weniger Lüfter, bis es zu warm wird
        mean_cost, best, costs, tail = self.run_model(300, 220)
        self.assertLessEqual(mean_cost, best + 0.05, (costs, sorted(set(tail))))

    def test_finds_sweet_spot_moisture_dominated(self):
        mean_cost, best, costs, tail = self.run_model(60, 300)
        self.assertLessEqual(mean_cost, best + 0.05, (costs, sorted(set(tail))))

    def test_in_band_prefers_less_fan(self):
        mean_cost, best, costs, tail = self.run_model(150, 150, target=0.9)
        self.assertLessEqual(mean_cost, best + 0.05, (costs, sorted(set(tail))))
        self.assertLess(sum(tail) / len(tail), 45)

    def test_starts_at_max_probes_inward(self):
        mean_cost, best, costs, tail = self.run_model(300, 220, start=60)
        self.assertLessEqual(mean_cost, best + 0.05, (costs, sorted(set(tail))))
        self.assertLess(min(tail), 60)

    def test_light_change_discards_measurement(self):
        tuner = br.FanTuner()
        for i in range(int(br.FANREG_CYCLE_S // 60) + 1):
            tuner.add(i * 60.0, 0.9, 27.0, (True, 60) if i < 20 else (False, None))
            level, why = tuner.decide(i * 60.0, 40, 25, 60, 1.2, 27.0, None)
        self.assertEqual((level, why), (40, "Licht gewechselt – misst neu"))
        tuner.best["off"] = 30  # Optimum der Dunkelphase schon bekannt → direkt dorthin
        tuner.changed_at = 0.0
        self.assertEqual(tuner.decide(1800.0, 40, 25, 60, 1.2, 27.0, None), (30, "Licht gewechselt – zum letzten Optimum"))

    def test_light_change_ends_hold(self):
        # 23.12.: langes Halten (bis 105 min) lief über den Lichtwechsel hinweg mit der Stufe des Tages weiter
        tuner = br.FanTuner(best={"off": 30})
        tuner.changed_at, tuner.hold_until, tuner.held = 0.0, 6300.0, True
        for i, key in enumerate([(True, 60), (True, 60), (None, None), (True, 60)]):  # Lampe kurz weg: kein Wechsel
            tuner.add(i * 60.0, 1.0, 26.0, key)
            self.assertEqual(tuner.decide(i * 60.0, 43, 25, 60, 1.2, 26.0, None)[1], "Optimum gefunden – hält")
        tuner.add(240.0, 0.5, 22.0, (False, 60))
        self.assertEqual(tuner.decide(240.0, 43, 25, 60, 1.0, 22.0, None), (30, "Licht gewechselt – zum letzten Optimum"))
        self.assertEqual((tuner.held, tuner.changed_at), (False, 240.0))
        tuner.add(300.0, 0.5, 22.0, (False, 60))
        self.assertEqual(tuner.decide(300.0, 30, 25, 60, 1.0, 22.0, None), (30, "misst"))  # nicht mehr im Halten

    def test_heat_never_raises_fan(self):
        # Luftfeuchte vor Temperatur: Wärme zählt nicht, VPD im Band bei 31 °C → weniger Lüfter, nicht mehr
        self.assertEqual(br.fanreg_cost(1.2, 31.0, 1.2), br.fanreg_cost(1.2, 25.0, 1.2))
        tuner = br.FanTuner()
        self.assertEqual(tuner.decide(0.0, 40, 25, 60, 1.2, 31.0, {"temp": 22.0}), (40, "misst"))
        for i in range(int(br.FANREG_CYCLE_S // 60) + 1):
            tuner.add(i * 60.0, 1.2, 31.0, (True, 60))
        self.assertEqual(tuner.decide(br.FANREG_CYCLE_S, 40, 25, 60, 1.2, 31.0, None), (39, "weniger Lüfter probieren"))  # im Band: 1 %

    def test_step_size_by_distance(self):
        self.assertEqual([br.fanreg_step_pct(c) for c in (0.0, 0.05, 0.3)], [1, 2, 5])

    def test_creeping_worse_returns_to_best(self):
        # jeder Schritt einzeln im Rauschen, zusammen aber messbar schlechter → zurück zur besten gemessenen Stufe
        tuner = br.FanTuner()
        key = (True, 60)
        tuner.prev, tuner.changed_at = {"cost": 0.53, "level": 45, "key": key}, 0.0
        tuner.ref = {"cost": 0.45, "level": 55, "key": key}
        for i in range(int(br.FANREG_CYCLE_S // 60) + 1):
            tuner.add(i * 60.0, 0.6, 26.0, key)
        self.assertEqual(tuner.decide(br.FANREG_CYCLE_S, 40, 25, 60, 1.2, 26.0, None), (55, "kaum Unterschied – bessere Stufe halten"))
        self.assertEqual(tuner.phase, "search")
        self.assertGreater(tuner.hold_until, 900.0 + br.FANREG_HOLD_S)

    def test_no_effect_goes_low_without_pingpong(self):
        # Dunkelphase 21.12.: Lüfter ohne messbare Wirkung (VPD ~0,40 bei 40 % wie bei 60 %) → nicht auf Max pendeln
        tuner, level, t, levels = br.FanTuner(), 60, 0.0, []
        n = 0
        while t < 8 * 3600:
            n += 1
            vpd = 0.40 + (0.01 if n % 7 == 0 else -0.005 if n % 5 == 0 else 0.0)
            tuner.add(t, vpd, 18.5, (False, None))
            level, _ = tuner.decide(t, level, 25, 60, br.fanreg_target(1.2, False), 18.5, None)
            levels.append(level)
            t += 60
        tail = levels[len(levels) // 2:]
        self.assertLess(sum(tail) / len(tail), 35, sorted(set(tail)))
        changes = sum(1 for a, b in zip(tail, tail[1:]) if a != b)
        self.assertLessEqual(changes, len(tail) / 20, changes)  # am Minimum: 30 min halten, dann kurz nach oben prüfen

    def test_night_uses_smaller_leaf_offset(self):
        self.assertEqual((mh.leaf_offset(True), mh.leaf_offset(None), mh.leaf_offset(False)), (-2.0, -2.0, -0.5))
        self.assertAlmostEqual(mh.vpd(20, 80), 0.19, places=2)
        self.assertAlmostEqual(mh.vpd(20, 80, mh.leaf_offset(False)), 0.40, places=2)

    def test_too_dry_tries_more_fan_after_less_failed(self):
        # Entfeuchter im Zelt: weniger Abluft macht es noch trockener → danach mehr Abluft probieren, nicht nur weniger
        tuner, level, seen = br.FanTuner(), 35, []
        for i in range(5 * 60):
            t = i * 60.0
            tuner.add(t, 1.2 + (50 - level) * 0.03, 28.0, (True, 60))
            level, why = tuner.decide(t, level, 25, 50, 1.2, 28.0, None)
            seen.append(why)
        self.assertIn("zu trocken – mehr Abluft probieren", seen)
        self.assertGreaterEqual(level, 40)

    def test_too_dry_uses_room_air_for_first_direction(self):
        # 28 °C / 45 % im Zelt: kühle Raumluft senkt den VPD → mehr; heiße, trockene Raumluft hebt ihn → weniger
        vpd = mh.vpd(28.0, 45.0, mh.leaf_offset(True))
        for out, want in (({"temp": 20.0, "rh": 55.0}, 40), ({"temp": 32.0, "rh": 20.0}, 30), (None, 30)):
            tuner, level = br.FanTuner(), 35
            for i in range(int(br.FANREG_CYCLE_S // 60) + 2):
                tuner.add(i * 60.0, vpd, 28.0, (True, 60), out)
                level, why = tuner.decide(i * 60.0, level, 25, 50, 1.23, 28.0, out)
            self.assertEqual(level, want, (out, why))

    def test_refuted_hint_is_not_repeated(self):
        # 23.12. abends: Tabelle schickte zweimal auf 35 %, obwohl der direkte Vergleich 42 % besser zeigte
        tuner, key, level, t, jumps = br.FanTuner(), (True, 66), 42, 0.0, []
        while t < 5 * 3600:
            tuner.add(t, 0.86 if level < 40 else 0.94, 25.0, key)
            new, why = tuner.decide(t, level, 25, 60, 1.2, 25.0, None, hint=35)
            if "dorthin" in why:
                jumps.append(t)
            level, t = new, t + 60
        self.assertEqual(len(jumps), 1)
        tuner._air_changed(t)  # andere Luft → Gelerntes darf wieder gelten
        self.assertIsNone(tuner.hint_block)

    def test_slightly_worse_hint_is_not_repeated(self):
        # 28.12. abends: dreimal 42 → 35 % → 42 %, Unterschied nur ~0,03 kPa
        tuner, key, level, t, jumps = br.FanTuner(), (True, 64), 42, 0.0, []
        while t < 5 * 3600:
            tuner.add(t, 1.50 if level >= 40 else 1.53, 29.0, key)
            level, why = tuner.decide(t, level, 25, 50, 1.23, 29.0, None, hint=35)
            jumps += [t] if "dorthin" in why else []
            t += 60
        self.assertEqual(len(jumps), 1)

    def test_dark_target(self):
        self.assertEqual(br.fanreg_target(1.2, True), 1.2)
        self.assertEqual(br.fanreg_target(1.2, False), 1.0)
        self.assertEqual(br.fanreg_target(0.5, False), 0.4)
        self.assertIsNone(br.fanreg_target(None, False))

    def test_limits_clamp(self):
        self.assertEqual(br.FanTuner().decide(0.0, 80, 25, 60, 1.2, 26.0, None), (60, "Grenzen"))

    def test_vpd_at_level_and_best(self):
        out = {"temp": 21.6, "rh": 60.0}
        now = br.mh.vpd(25.7, 59.4)
        self.assertAlmostEqual(br.vpd_at_level(25.7, 59.4, out, 60, 60), round(now, 2), places=2)  # gleiche Stufe = jetzt
        # 20.12. abends: Wärme überwiegt → mehr Luft senkt den VPD, weniger Luft hebt ihn (bis es zu warm wird)
        self.assertLess(br.vpd_at_level(25.7, 59.4, out, 55, 60), now)
        best = br.best_level(25.7, 59.4, out, 55, 25, 60, 1.2)
        self.assertLess(best["level"], 55)
        self.assertGreater(best["vpd"], now)
        self.assertLessEqual(best["temp"], 30.5)
        self.assertIsNone(br.vpd_at_level(25.0, 60.0, None, 40, 60))
        self.assertIsNone(br.best_level(25.0, 60.0, out, 0, 25, 60, 1.2))

    def test_window_opened_resets_and_measures_anew(self):
        tuner = br.FanTuner()
        warm = {"temp": 21.5, "rh": 60.0}
        cold = {"temp": 12.0, "rh": 70.0}  # Fenster auf, Winter
        for i in range(5):
            tuner.add(i * 60.0, 0.9, 26.0, (True, 60), warm)
            tuner.decide(i * 60.0, 50, 25, 60, 1.2, 26.0, warm, hint=50)
        tuner.hold_until = 1e9  # selbst ein gehaltenes Optimum wird verworfen
        tuner.add(300.0, 0.9, 25.0, (True, 60), cold)
        level, why = tuner.decide(300.0, 50, 25, 60, 1.2, 25.0, cold, hint=30)
        self.assertEqual((level, tuner.changed_at), (50, 300.0))
        self.assertIn("Fenster", why)
        self.assertIsNone(tuner.prev)
        # danach Referenz = neue Außenluft → keine Dauer-Resets
        tuner.add(9 * 60.0, 0.9, 25.0, (True, 60), cold)
        self.assertFalse(tuner._outside_changed())

    def test_small_outside_drift_keeps_search(self):
        tuner = br.FanTuner()
        for i in range(12):
            out = {"temp": 21.5 + i * 0.05, "rh": 60.0}
            tuner.add(i * 60.0, 0.9, 26.0, (True, 60), out)
            level, why = tuner.decide(i * 60.0, 50, 25, 60, 1.2, 26.0, out)
            self.assertNotIn("Fenster", why)

    def test_hint_sets_first_direction(self):
        tuner = br.FanTuner()
        for i in range(int(br.FANREG_CYCLE_S // 60) + 1):
            tuner.add(i * 60.0, 0.9, 25.0, (True, 60))
            level, why = tuner.decide(i * 60.0, 55, 25, 60, 1.2, 25.0, None, hint=40)
        self.assertEqual((level, why), (40, "Messungen: 40 % am besten – dorthin"))

    def test_learns_measured_best_and_reach(self):
        # Messungen wie am 21.12.: Optimum bei ~40 %, nach oben wird es kühler → VPD fällt
        tuner = br.FanTuner()
        out = {"temp": 20.2, "rh": 60.0}
        t = 0.0
        for level, vpd in ((30, 0.97), (35, 1.00), (40, 1.06), (45, 1.02), (55, 0.96)):
            for _ in range(2):
                tuner.changed_at = t
                for i in range(int(br.FANREG_CYCLE_S // 60) + 1):
                    tuner.add(t + i * 60, vpd, 26.5, (True, 66), out)
                tuner._learn(t + br.FANREG_CYCLE_S, level, tuner._window(t + br.FANREG_CYCLE_S))
                t += 1600
        b = tuner.measured_best(True, 25, 60, 1.2)
        self.assertEqual((b["level"], b["vpd"], b["reach"], b["src"]), (40, 1.06, 1.06, "measured"))
        self.assertIsNone(tuner.measured_best(False, 25, 60, 1.2))  # Dunkelphase: noch nichts gelernt
        # Luftwechsel (Fenster): die erste neue Messung verschiebt die ganze Kurve, die beste Stufe bleibt
        tuner._air_changed(t)
        tuner._learn(t + br.FANREG_CYCLE_S, 35, (0.80, 25.0, (True, 66), 10.5))
        b = tuner.measured_best(True, 25, 60, 1.2)
        self.assertEqual((b["level"], b["vpd"]), (40, 0.86))
        tuner._learn(t + 1800, 35, (0.80, 25.0, (True, 66), 10.5))  # nur einmal verschieben
        self.assertEqual(tuner.learn["on|10"]["40"][0], 0.86)
        self.assertEqual(br.check_learn(tuner.learn), tuner.learn)  # übersteht Speichern/Laden
        self.assertEqual(br.check_learn({"on": {"40": ["x", 1, 2, 3]}, "bad": {}}), {})

    def test_learns_separately_by_room_moisture(self):
        tuner, key = br.FanTuner(), (True, 66)
        for _ in range(3):
            for lv, dry, wet in ((35, 1.00, 1.01), (45, 1.10, 0.93)):
                tuner._learn(0.0, lv, (dry, 26.0, key, 9.0))
                tuner._learn(0.0, lv, (wet, 27.0, key, 11.0))
        tuner.add(0.0, 1.0, 26.5, key, {"temp": 21.0, "rh": 50.0})  # 9,2 g/m³
        self.assertEqual(tuner.measured_best(True, 25, 60, 1.2)["level"], 45)
        tuner.add(60.0, 1.0, 26.5, key, {"temp": 21.0, "rh": 61.0})  # 11,2 g/m³
        self.assertEqual(tuner.measured_best(True, 25, 60, 1.2)["level"], 35)
        tuner.add(120.0, 1.0, 26.5, key, {"temp": 21.0, "rh": 90.0})  # nie gemessen → keine Aussage
        self.assertIsNone(tuner.measured_best(True, 25, 60, 1.2))
        # alte Tabelle ohne Klasse wird nach gespeicherter Außenfeuchte einsortiert
        self.assertEqual(br.check_learn({"on": {"35": [1.0, 27.0, 9.5, 3], "45": [0.9, 27.0, 11.5, 2]}}),
                         {"on|8": {"35": [1.0, 27.0, 9.5, 3]}, "on|10": {"45": [0.9, 27.0, 11.5, 2]}})

    def test_after_hold_measures_fresh_and_tries_other_direction(self):
        # 22.12. abends: Raumluft wurde feuchter, die Regelung hielt das für eine schlechte Stufe und pendelte 43 ↔ 45
        tuner, key = br.FanTuner(), (True, 60)
        tuner.changed_at, tuner.held, tuner.failed = 0.0, True, 1
        tuner.prev = {"cost": 0.03, "level": 45, "key": key}
        tuner.ref = dict(tuner.prev)
        for i in range(int(br.FANREG_CYCLE_S // 60) + 1):
            tuner.add(i * 60.0, 1.0, 26.0, key)
        level, why = tuner.decide(br.FANREG_CYCLE_S, 43, 25, 60, 1.2, 26.0, None)
        self.assertEqual((level, why), (38, "zu feucht – weniger Abluft probieren"))
        self.assertEqual(tuner.prev["level"], 43)
        # auch weniger bringt nichts → zurück und lange halten; ein Luftwechsel hebt das sofort auf
        tuner.fails = 1
        for i in range(26, 52):
            tuner.add(i * 60.0, 0.9, 26.0, key)
        self.assertEqual(tuner.decide(3060.0, 38, 25, 60, 1.2, 26.0, None)[0], 43)
        self.assertEqual(tuner.hold_until, 3060.0 + br.FANREG_CYCLE_S + br.FANREG_HOLD_LONG_S)
        tuner._air_changed(3100.0)
        self.assertEqual((tuner.fails, tuner.hold_until), (0, -1e9))

    def _after_step(self, prev_level, prev_cost, level, cost):
        """Bewertung nach einem Schritt: VPD so, dass genau `cost` herauskommt (Ziel 1,2)."""
        tuner, key = br.FanTuner(), (True, 60)
        tuner.prev, tuner.changed_at = {"cost": prev_cost, "level": prev_level, "key": key}, 0.0
        tuner.ref = dict(tuner.prev)
        for i in range(int(br.FANREG_CYCLE_S // 60) + 1):
            tuner.add(i * 60.0, 1.15 - cost, 26.0, key)
        return (*tuner.decide(br.FANREG_CYCLE_S, level, 25, 60, 1.2, 26.0, None), tuner)

    def test_small_difference_keeps_better_level(self):
        level, why, tuner = self._after_step(35, 0.185, 40, 0.155)  # 40 % etwas besser → bleiben statt runter
        self.assertEqual((level, why), (40, "etwas besser – hält"))
        self.assertEqual(tuner.phase, "hold")
        self.assertEqual(self._after_step(40, 0.155, 35, 0.185)[0], 40)  # 35 % etwas schlechter → zurück
        self.assertEqual(self._after_step(35, 0.155, 40, 0.150)[0], 35)  # Gleichstand nach oben → niedrigere Stufe
        self.assertEqual(self._after_step(40, 0.155, 35, 0.150)[0], 30)  # Gleichstand nach unten → weiter runter

    def test_tent_temperature_jump_is_detected(self):
        def run(temps, keys=None, moves=()):
            tuner = br.FanTuner()
            tuner.moves.extend(moves)
            for i, temp in enumerate(temps):
                tuner.add(i * 60.0, 1.0, temp, keys[i] if keys else (True, 66))
            return tuner._temp_jumped((len(temps) - 1) * 60.0)
        steady, jump = [27.0] * 60, [27.0] * 39 + [27.0 + 0.13 * i for i in range(1, 11)] + [28.3] * 11
        self.assertFalse(run(steady))
        self.assertTrue(run(jump))
        self.assertFalse(run(jump, moves=[(2800.0, 5)]))  # +1,2 °C nach 5 % Lüfteränderung ist erklärbar
        self.assertFalse(run(jump, keys=[(True, 30)] * 40 + [(True, 66)] * 20))  # Lampe geändert → kein Fenster
        self.assertFalse(run(jump[-30:]))  # zu wenig Vorlauf
        tuner = br.FanTuner()
        tuner.changed_at, tuner.hold_until = 3000.0, 1e9
        for i, temp in enumerate(jump):
            tuner.add(i * 60.0, 1.0, temp, (True, 66))
        level, why = tuner.decide(3540.0, 40, 25, 60, 1.2, 28.3, None, hint=30)
        self.assertEqual(level, 40)
        self.assertIn("gesprungen", why)
        self.assertEqual(tuner.rebase, {"on", "off"})

    def test_dehumidifier_cycling_is_averaged_out(self):
        # 29.12. nachts: Entfeuchter 5 min an / 3 min aus, VPD pendelt 0,75–1,15 – kein Fenster, keine Lüfterwirkung
        for period in (8, 9):
            tuner, level, seen, costs = br.FanTuner(), 40, [], set()
            for i in range(10 * 60):
                p = (i % period) / period
                wave = (p / 0.6 if p < 0.6 else (1 - p) / 0.4) * 2 - 1
                tuner.add(i * 60.0, 0.85 + 0.2 * wave, 21.2 + 0.8 * wave, (False, None))
                level, why = tuner.decide(i * 60.0, level, 25, 50, 1.2, 21.2 + 0.8 * wave, None)
                seen.append(why)
                costs.add(tuner.cost or 0.0)
            self.assertFalse([w for w in seen if "gesprungen" in w or "schlechter" in w or "besser –" in w], period)
            costs.discard(0.0)
            self.assertLess(max(costs) - min(costs), br.FANREG_EPS, period)

    def test_noise_below_eps_is_equal(self):
        self.assertGreaterEqual(br.FANREG_EPS, 0.04)
        self.assertGreaterEqual(br.FANREG_CYCLE_S, 900)

    def test_check_fanreg(self):
        self.assertEqual(br.check_fanreg({"on": True, "min": 25, "max": 60}), {"on": True, "min": 25, "max": 60})
        self.assertIsNone(br.check_fanreg({"min": 20}))
        self.assertIsNone(br.check_fanreg({"min": 58, "max": 60}))
        self.assertIsNone(br.check_fanreg({"on": "ja"}))


if __name__ == "__main__":
    unittest.main()
