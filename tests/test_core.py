from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import accounts
import config
import gift_media
from market_scanner import (
    MarketEntry,
    MarketScanner,
    format_attributes,
    format_stars,
    parse_resale_response,
    stars_price,
)
from telethon.tl import functions, types


class TempHomeTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(tempfile.mkdtemp(prefix="nft-test-"))
        (self.home / "sessions").mkdir()
        self._saved = (
            config.APP_DIR,
            config.SESSION_PATH,
            config.SETTINGS_PATH,
        )
        self._gift_cache = gift_media.CACHE_DIR
        config.APP_DIR = self.home
        config.SESSION_PATH = self.home / "session.session"
        config.SETTINGS_PATH = self.home / "settings.json"
        accounts.APP_DIR = self.home
        gift_media.CACHE_DIR = self.home / "thumbs"

    def tearDown(self) -> None:
        config.APP_DIR, config.SESSION_PATH, config.SETTINGS_PATH = self._saved
        accounts.APP_DIR = self._saved[0]
        gift_media.CACHE_DIR = self._gift_cache
        shutil.rmtree(self.home, ignore_errors=True)


class SettingsTests(TempHomeTestCase):
    def test_corrupt_json_falls_back_to_defaults(self) -> None:
        config.SETTINGS_PATH.write_text("{broken", encoding="utf-8")
        loaded = config.load_settings()
        self.assertEqual(loaded["display_count"], config.DEFAULT_SETTINGS["display_count"])
        self.assertEqual(loaded["accounts"], [])

    def test_bom_json_is_accepted(self) -> None:
        payload = dict(config.DEFAULT_SETTINGS)
        payload["display_count"] = 77
        config.SETTINGS_PATH.write_text(
            "\ufeff" + json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
        loaded = config.load_settings()
        self.assertEqual(loaded["display_count"], 77)

    def test_non_object_json_falls_back_to_defaults(self) -> None:
        config.SETTINGS_PATH.write_text("[1, 2, 3]", encoding="utf-8")
        loaded = config.load_settings()
        self.assertEqual(loaded["display_count"], config.DEFAULT_SETTINGS["display_count"])
        self.assertEqual(loaded["accounts"], [])

    def test_partial_save_merges_with_existing_settings(self) -> None:
        config.save_settings({"display_count": 42})
        config.save_settings({"auto_buy_enabled": True})
        loaded = config.load_settings()
        self.assertEqual(loaded["display_count"], 42)
        self.assertTrue(loaded["auto_buy_enabled"])

    def test_save_is_atomic_and_leaves_no_tmp_files(self) -> None:
        config.save_settings({"display_count": 55})
        loaded = config.load_settings()
        self.assertEqual(loaded["display_count"], 55)
        leftovers = list(self.home.glob("settings.json.*.tmp"))
        self.assertEqual(leftovers, [])


class AccountTests(TempHomeTestCase):
    def test_session_path_for_normal_and_legacy_accounts(self) -> None:
        normal = {"id": "u1", "session_file": "u1.session"}
        legacy = {"id": "legacy", "session_file": "session.session"}
        fallback = {"id": "u2"}
        self.assertEqual(
            accounts.account_session_file(normal),
            self.home / "sessions" / "u1.session",
        )
        self.assertEqual(
            accounts.account_session_file(legacy),
            self.home / "session.session",
        )
        self.assertEqual(
            accounts.account_session_file(fallback),
            self.home / "sessions" / "u2.session",
        )

    def test_remove_account_deletes_session_files_and_switches_active(self) -> None:
        settings = dict(config.DEFAULT_SETTINGS)
        settings.update(
            {
                "active_account_id": "u1",
                "accounts": [
                    {"id": "u1", "session_file": "u1.session"},
                    {"id": "u2", "session_file": "u2.session"},
                ],
            }
        )
        first = self.home / "sessions" / "u1.session"
        first_journal = self.home / "sessions" / "u1.session-journal"
        second = self.home / "sessions" / "u2.session"
        for path in (first, first_journal, second):
            path.write_bytes(b"session")

        updated = accounts.remove_account(settings, "u1")

        self.assertEqual(updated["active_account_id"], "u2")
        self.assertEqual([item["id"] for item in updated["accounts"]], ["u2"])
        self.assertFalse(first.exists())
        self.assertFalse(first_journal.exists())
        self.assertTrue(second.exists())
        stored = config.load_settings()
        self.assertEqual(stored["active_account_id"], "u2")
        self.assertEqual(len(stored["accounts"]), 1)

    def test_remove_legacy_account_deletes_root_session(self) -> None:
        settings = dict(config.DEFAULT_SETTINGS)
        settings.update(
            {
                "active_account_id": "legacy",
                "accounts": [
                    {"id": "legacy", "session_file": "session.session"},
                ],
            }
        )
        session = self.home / "session.session"
        journal = self.home / "session.session-journal"
        session.write_bytes(b"session")
        journal.write_bytes(b"journal")

        updated = accounts.remove_account(settings, "legacy")

        self.assertEqual(updated["active_account_id"], "")
        self.assertFalse(session.exists())
        self.assertFalse(journal.exists())

    def test_clear_temp_login_sessions_keeps_real_accounts(self) -> None:
        sessions = self.home / "sessions"
        temp_files = [
            sessions / "_phone_login_1",
            sessions / "_phone_login_1.session",
            sessions / "_phone_login_1.session-journal",
            sessions / "_tdata_import.session",
            sessions / "_tdata_import.session-journal",
        ]
        kept = sessions / "u1.session"
        for path in temp_files + [kept]:
            path.write_bytes(b"session")

        accounts.clear_phone_login_session()
        accounts.clear_tdata_import_session()

        for path in temp_files:
            self.assertFalse(path.exists(), str(path))
        self.assertTrue(kept.exists())

    def test_register_account_copies_sqlite_sidecar_files(self) -> None:
        class FakeSession:
            def __init__(self, filename: Path):
                self.filename = str(filename)

            def save(self) -> None:
                pass

        class FakeClient:
            def __init__(self, filename: Path):
                self.session = FakeSession(filename)

            async def get_me(self):
                return SimpleNamespace(
                    id=123456789,
                    first_name="Artem",
                    username="artem",
                )

        source = self.home / "source.session"
        source.write_bytes(b"main")
        for suffix in ("-journal", "-wal", "-shm"):
            Path(str(source) + suffix).write_bytes(suffix.encode("ascii"))

        settings, account = asyncio.run(
            accounts.register_client_account({}, FakeClient(source))
        )

        target = self.home / "sessions" / "u123456789.session"
        self.assertEqual(account["id"], "u123456789")
        self.assertEqual(settings["active_account_id"], "u123456789")
        self.assertTrue(target.is_file())
        self.assertEqual(target.read_bytes(), b"main")
        for suffix in ("-journal", "-wal", "-shm"):
            copied = Path(str(target) + suffix)
            self.assertTrue(copied.is_file(), str(copied))
            self.assertEqual(copied.read_bytes(), suffix.encode("ascii"))


class GiftMediaTests(TempHomeTestCase):
    def _gift(self):
        return SimpleNamespace(
            attributes=[SimpleNamespace(document=object())],
            slug="cake-42",
            id=42,
        )

    def test_thumbnail_falls_back_to_full_document(self) -> None:
        class FakeClient:
            def __init__(self):
                self.calls = []

            async def download_media(self, _doc, file=None, thumb=None):
                self.calls.append(thumb)
                if thumb == -1:
                    raise RuntimeError("thumbnail unavailable")
                return b"full-image"

        client = FakeClient()
        path = asyncio.run(gift_media.download_gift_thumbnail(client, self._gift()))

        self.assertIsNotNone(path)
        self.assertEqual(path.read_bytes(), b"full-image")
        self.assertEqual(client.calls, [-1, None])

    def test_thumbnail_prefers_thumbnail_when_available(self) -> None:
        class FakeClient:
            def __init__(self):
                self.calls = []

            async def download_media(self, _doc, file=None, thumb=None):
                self.calls.append(thumb)
                return b"thumb"

        client = FakeClient()
        path = asyncio.run(gift_media.download_gift_thumbnail(client, self._gift()))

        self.assertIsNotNone(path)
        self.assertEqual(path.read_bytes(), b"thumb")
        self.assertEqual(client.calls, [-1])


class ScannerTests(unittest.TestCase):
    def test_format_stars_uses_spaces(self) -> None:
        self.assertEqual(format_stars(9), "9")
        self.assertEqual(format_stars(1250), "1 250")
        self.assertEqual(format_stars(1_000_000), "1 000 000")

    def test_stars_price_takes_cheapest_positive_amount(self) -> None:
        gift = SimpleNamespace(
            resell_amount=[
                SimpleNamespace(amount=0),
                SimpleNamespace(amount=1250),
                SimpleNamespace(amount=900),
            ]
        )
        self.assertEqual(stars_price(gift), 900)

    def test_stars_price_falls_back_to_legacy_field(self) -> None:
        gift = SimpleNamespace(resell_amount=[], resell_min_stars=480)
        self.assertEqual(stars_price(gift), 480)

    def test_parse_filters_ton_only_and_priceless_gifts(self) -> None:
        unique = SimpleNamespace(
            slug="cake-42",
            num=42,
            title="Cake",
            resell_amount=[SimpleNamespace(amount=118)],
        )
        ton_only = SimpleNamespace(
            slug="ton-1",
            num=1,
            resale_ton_only=True,
            resell_amount=[SimpleNamespace(amount=10)],
        )
        priceless = SimpleNamespace(slug="free-1", num=2, resell_amount=[])
        not_unique = SimpleNamespace(num=3, resell_amount=[SimpleNamespace(amount=5)])
        base = SimpleNamespace(id=7)
        resale = SimpleNamespace(gifts=[unique, ton_only, priceless, not_unique])

        entries = parse_resale_response(base, "Cake", resale)

        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertIsInstance(entry, MarketEntry)
        self.assertEqual(entry.row_key, "cake-42")
        self.assertEqual(entry.price_stars, 118)
        self.assertEqual(entry.collection_title, "Cake")
        self.assertEqual(entry.title(), "Cake #42")

    def test_format_attributes_filters_types_and_deduplicates(self) -> None:
        class StarGiftAttributeModel:
            def __init__(self, name):
                self.name = name

        class StarGiftAttributePattern:
            def __init__(self, name):
                self.name = name

        class StarGiftAttributeBackdrop:
            def __init__(self, name):
                self.name = name

        class StarGiftAttributeOther:
            def __init__(self, name):
                self.name = name

        gift = SimpleNamespace(
            attributes=[
                StarGiftAttributeModel(name="Model A"),
                StarGiftAttributePattern(name="Pattern X"),
                StarGiftAttributeModel(name="Model A"),
                StarGiftAttributeBackdrop(name="Backdrop Y"),
                StarGiftAttributeOther(name="Hidden"),
            ]
        )
        self.assertEqual(
            format_attributes(gift),
            "Model A · Pattern X · Backdrop Y",
        )


class FakeCatalogClient:
    def __init__(self, catalog, resale_by_id, not_modified_once: bool = False):
        self.catalog = catalog
        self.resale_by_id = resale_by_id
        self.not_modified_once = not_modified_once
        self.catalog_calls = 0

    async def __call__(self, request):
        if isinstance(request, functions.payments.GetStarGiftsRequest):
            self.catalog_calls += 1
            if self.not_modified_once and self.catalog_calls == 1:
                return types.payments.StarGiftsNotModified()
            return self.catalog
        if isinstance(request, functions.payments.GetResaleStarGiftsRequest):
            return self.resale_by_id[request.gift_id]
        raise AssertionError(f"unexpected request: {type(request).__name__}")


class ScannerIntegrationTests(unittest.TestCase):
    def _build_client(self, not_modified_once: bool = False):
        cake_type = SimpleNamespace(id=11, title="Cake", availability_resale=5)
        bear_type = SimpleNamespace(id=22, title="Bear", availability_resale=2)
        catalog = types.payments.StarGifts(
            hash=123,
            gifts=[bear_type, cake_type],
            chats=[],
            users=[],
        )
        cake_gift = SimpleNamespace(
            slug="cake-1",
            num=1,
            resell_amount=[SimpleNamespace(amount=118)],
        )
        bear_gift = SimpleNamespace(
            slug="bear-2",
            num=2,
            resell_amount=[SimpleNamespace(amount=51)],
        )
        resale = {
            11: types.payments.ResaleStarGifts(
                count=1, gifts=[cake_gift], chats=[], users=[]
            ),
            22: types.payments.ResaleStarGifts(
                count=1, gifts=[bear_gift], chats=[], users=[]
            ),
        }
        return FakeCatalogClient(catalog, resale, not_modified_once)

    def test_scan_sorts_entries_and_reports_progress(self) -> None:
        client = self._build_client()
        captured = []
        progress = []
        statuses = []

        async def on_entries(items):
            captured[:] = items

        scanner = MarketScanner(
            client,
            {
                "display_count": 10,
                "max_collections": 10,
                "per_type_limit": 2,
                "parallel_requests": 2,
            },
            on_status=statuses.append,
            on_entries_async=on_entries,
            on_progress=lambda done, total, found: progress.append((done, total, found)),
        )

        result = asyncio.run(scanner.scan())

        self.assertEqual([entry.row_key for entry in result], ["bear-2", "cake-1"])
        self.assertEqual([entry.price_stars for entry in result], [51, 118])
        self.assertEqual([entry.row_key for entry in captured], ["bear-2", "cake-1"])
        self.assertEqual(progress[-1], (2, 2, 2))
        self.assertTrue(any("Готово" in status for status in statuses))

    def test_scan_recovers_from_not_modified_without_cache(self) -> None:
        client = self._build_client(not_modified_once=True)
        scanner = MarketScanner(
            client,
            {
                "display_count": 10,
                "max_collections": 10,
                "per_type_limit": 2,
                "parallel_requests": 2,
            },
        )

        result = asyncio.run(scanner.scan())

        self.assertEqual(len(result), 2)
        self.assertEqual(client.catalog_calls, 2)

    def test_cancel_before_scan_returns_empty_result(self) -> None:
        client = self._build_client()
        statuses = []
        scanner = MarketScanner(client, {}, on_status=statuses.append)
        scanner.cancel()

        result = asyncio.run(scanner.scan())

        self.assertEqual(result, [])
        self.assertTrue(any("остановлено" in status for status in statuses))


class WindowChromeRegressionTests(unittest.TestCase):
    def test_titlebar_drag_is_posted_not_sent_synchronously(self) -> None:
        """Guard against CPython gh-84256.

        SendMessageW(WM_NCLBUTTONDOWN) enters Windows' modal move loop from
        inside a Tk callback. While that loop runs, _tkinter's tcl_tstate is
        NULL; if Tk services a Tcl event there, PythonCmd aborts the process
        with a fatal PyEval_RestoreThread error.
        """

        source = (Path(__file__).resolve().parents[1] / "ui_widgets.py").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "_user32.PostMessageW(hwnd, _WM_NCLBUTTONDOWN, _HTCAPTION, 0)",
            source,
        )
        self.assertNotIn(
            "_user32.SendMessageW(hwnd, _WM_NCLBUTTONDOWN",
            source,
        )


class DialogChromeRegressionTests(unittest.TestCase):
    def test_custom_chrome_dialogs_skip_ctk_titlebar_withdraw(self) -> None:
        """Keep dialogs visible after a slow constructor.

        CustomTkinter's CTkToplevel tints the *native* title bar by
        withdrawing the window for a few milliseconds. resizable() schedules
        that cycle 10 ms after construction. A dialog that needs longer than
        that to build its UI deiconifies first, then the delayed revert hides
        it again, so the dialog vanishes right after opening.
        """

        from login_dialog import LoginDialog
        from ui_widgets import ConfirmDialog

        self.assertTrue(
            LoginDialog._deactivate_windows_window_header_manipulation,
        )
        self.assertTrue(
            ConfirmDialog._deactivate_windows_window_header_manipulation,
        )

    def test_context_menu_paints_rows_on_one_canvas(self) -> None:
        """Guard the fast path: no widget tree and no CTkLabel per row."""

        source = (Path(__file__).resolve().parents[1] / "ui_widgets.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("class ContextMenu:", source)
        self.assertIn("canvas.create_text(", source)
        self.assertIn("self._row_by_index", source)
        # The first real open after the off-screen prewarm must not lose its
        # position to Tk's deferred wm geometry handling.
        self.assertIn("popup.update_idletasks()", source)

    def test_context_menu_instances_are_reused(self) -> None:
        """Rebuild rows, not popups: one menu per selector, card and row."""

        source = (Path(__file__).resolve().parents[1] / "ui_widgets.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("self._menu = ContextMenu(self)", source)
        for line in source.splitlines():
            if "ContextMenu(self)" in line:
                self.assertIn("self._menu = ContextMenu(self)", line)
        self.assertGreaterEqual(source.count("menu = self._menu"), 3)
        self.assertGreaterEqual(source.count("menu.clear()"), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
