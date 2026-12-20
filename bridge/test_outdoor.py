"""Tests Außensensor (python3 -m unittest discover -s bridge -p "test_*.py"). Prüfwerte mit Node-crypto erzeugt."""

import unittest

import bridge as od

MAC = "A4:C1:38:77:B1:A2"
KEY = bytes.fromhex("b853075158487ca39a5b5ea9c5acfd1f")


class AesTest(unittest.TestCase):
    def test_fips197(self):
        out = od.aes128_encrypt_block(bytes(range(16)), bytes.fromhex("00112233445566778899aabbccddeeff"))
        self.assertEqual(out.hex(), "69c4e0d86a7b0430d8cdb78070b4c55a")


class MiBeaconTest(unittest.TestCase):
    def test_encrypted_temp(self):
        data = bytes.fromhex("58585b0507a2b17738c1a404dca604e9010000b20f9a56")
        self.assertEqual(od.parse_mibeacon(data, MAC, KEY), {"temp": 21.5})

    def test_encrypted_temp_hum(self):
        data = bytes.fromhex("58585b0507a2b17738c1a40ddca004e9817c01000099ac4742")
        self.assertEqual(od.parse_mibeacon(data, MAC, KEY), {"temp": 21.5, "rh": 50.0})

    def test_wrong_key_rejected(self):
        data = bytes.fromhex("58585b0507a2b17738c1a404dca604e9010000b20f9a56")
        self.assertIsNone(od.parse_mibeacon(data, MAC, bytes(16)))
        self.assertIsNone(od.parse_mibeacon(data, MAC, None))

    def test_other_device_ignored(self):
        data = bytes.fromhex("58585b0507a2b17738c1a404dca604e9010000b20f9a56")
        self.assertIsNone(od.parse_mibeacon(data, "A4:C1:38:00:00:00", KEY))

    def test_unbound_beacon_has_no_values(self):
        # Mitgeschnitten vom echten Sensor (unverknüpft): nur Anmeldepaket, kein Objekt
        self.assertIsNone(od.parse_mibeacon(bytes.fromhex("30585b0500a2b17738c1a408"), MAC, KEY))


class OpenFormatsTest(unittest.TestCase):
    def test_bthome_v2(self):
        # Geräteinfo 0x40 (v2, unverschlüsselt), Paket-ID, Batterie 87 %, 21.53 °C, 55.12 % rF
        data = bytes([0x40, 0x00, 0x05, 0x01, 87, 0x02]) + (2153).to_bytes(2, "little", signed=True) + bytes([0x03]) + (5512).to_bytes(2, "little")
        self.assertEqual(od.parse_bthome(data), {"bat": 87, "temp": 21.53, "rh": 55.12})

    def test_bthome_encrypted_skipped(self):
        self.assertIsNone(od.parse_bthome(bytes([0x41, 0x02, 0x00, 0x00])))

    def test_pvvx_181a(self):
        data = bytes.fromhex("a2b17738c1a4") + (2153).to_bytes(2, "little", signed=True) + (5512).to_bytes(2, "little") + (2950).to_bytes(2, "little") + bytes([87, 1, 0])
        self.assertEqual(od.parse_env(data, MAC), {"temp": 21.53, "rh": 55.12, "mv": 2950, "bat": 87})

    def test_parse_adv_dispatch(self):
        sd = {od.UUID_MIBEACON: bytes.fromhex("58585b0507a2b17738c1a40ddca004e9817c01000099ac4742")}
        self.assertEqual(od.parse_adv(sd, MAC, KEY), {"temp": 21.5, "rh": 50.0})


class ConfigTest(unittest.TestCase):
    def test_check_config(self):
        self.assertEqual(od.check_outdoor({"mac": "a4:c1:38:77:b1:a2"}), {"mac": MAC, "key": None})
        self.assertEqual(od.check_outdoor({"mac": MAC, "key": KEY.hex().upper()})["key"], KEY.hex())
        self.assertIsNone(od.check_outdoor({"mac": "kaputt"}))
        self.assertIsNone(od.check_outdoor({"mac": MAC, "key": "zu-kurz"}))

    def test_plausible(self):
        self.assertEqual(od.plausible({"temp": 99.0, "rh": 50.0}), {"rh": 50.0})


if __name__ == "__main__":
    unittest.main()
