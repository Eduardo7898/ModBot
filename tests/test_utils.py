"""Testes unitários básicos para utilitários e helpers puros do ModBot."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from modbot.cogs.messenger import _is_valid_http_url, _parse_hex_color
from modbot.cogs.roblox_timesheet import RobloxTimesheet, parse_roblox_place_id
from modbot.utils.crypto import decrypt_data, encrypt_data
from modbot.utils.json_store import atomic_write_json
from modbot.utils.timezone import DEFAULT_TIMEZONE, validate_timezone


class CryptoTests(unittest.TestCase):
    def test_encrypt_decrypt_roundtrip(self) -> None:
        seed = b"unit-test-seed-1234567890"
        token = "fake-discord-token-for-testing"
        encrypted = encrypt_data(token, seed=seed)
        self.assertNotEqual(encrypted, token)
        self.assertEqual(decrypt_data(encrypted, seed=seed), token)

    def test_decrypt_rejects_wrong_seed(self) -> None:
        encrypted = encrypt_data("secret-value", seed=b"seed-a")
        with self.assertRaises(ValueError):
            decrypt_data(encrypted, seed=b"seed-b")


class TimezoneTests(unittest.TestCase):
    def test_validate_timezone(self) -> None:
        self.assertEqual(validate_timezone("America/Sao_Paulo"), "America/Sao_Paulo")
        self.assertIsNone(validate_timezone("Invalid/Zone"))
        self.assertIsNone(validate_timezone(None))
        self.assertIsNotNone(DEFAULT_TIMEZONE)


class JsonStoreTests(unittest.TestCase):
    def test_atomic_write_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "nested" / "config.json"
            payload = {"status": "ok", "nome": "ModBot"}
            atomic_write_json(target, payload)
            self.assertTrue(target.is_file())
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), payload)


class RobloxHelperTests(unittest.TestCase):
    def test_parse_roblox_place_id(self) -> None:
        self.assertEqual(parse_roblox_place_id("123456789"), 123456789)
        self.assertEqual(
            parse_roblox_place_id("https://www.roblox.com/games/987654321/Meu-Mapa"),
            987654321,
        )
        self.assertIsNone(parse_roblox_place_id("sem-id-aqui"))

    def test_normalize_webhook_action(self) -> None:
        norm = RobloxTimesheet._normalize_webhook_action
        self.assertEqual(norm("player_join"), "join")
        self.assertEqual(norm("server_close"), "leave")
        self.assertEqual(norm("pause_start"), "pause")
        self.assertEqual(norm("pause_end"), "resume")
        self.assertEqual(norm("HEARTBEAT"), "heartbeat")
        self.assertIsNone(norm("unknown_action"))


class MessengerHelperTests(unittest.TestCase):
    def test_parse_hex_color(self) -> None:
        self.assertEqual(_parse_hex_color("#5865F2"), 0x5865F2)
        self.assertEqual(_parse_hex_color("ff00aa"), 0xFF00AA)
        self.assertIsNone(_parse_hex_color("not-a-color"))

    def test_is_valid_http_url(self) -> None:
        self.assertTrue(_is_valid_http_url("https://example.com/img.png"))
        self.assertTrue(_is_valid_http_url("http://example.com"))
        self.assertFalse(_is_valid_http_url("ftp://example.com"))
        self.assertFalse(_is_valid_http_url("javascript:alert(1)"))


if __name__ == "__main__":
    unittest.main()
