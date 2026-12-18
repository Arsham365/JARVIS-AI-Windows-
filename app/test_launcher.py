from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from launcher import (
    WindowsLauncher,
    extract_open_target,
    is_safe_user_file,
    open_user_file,
)


class OpenTargetParsingTests(unittest.TestCase):
    def test_persian_app_request(self):
        self.assertEqual(extract_open_target("لطفاً برنامه نوت‌پد را باز کن"), "نوت‌پد")

    def test_persian_game_request(self):
        self.assertEqual(extract_open_target("بازی GTA V رو اجرا کن"), "GTA V")

    def test_persian_file_request(self):
        self.assertEqual(extract_open_target("فایل گزارش پروژه رو باز کن"), "گزارش پروژه")

    def test_english_request(self):
        self.assertEqual(extract_open_target("Please open Steam"), "Steam")

    def test_non_open_message_is_not_consumed(self):
        self.assertIsNone(extract_open_target("امروز هوا چطوره؟"))


class SafeFileOpeningTests(unittest.TestCase):
    def test_document_can_open_with_default_app(self):
        opened = []
        with tempfile.TemporaryDirectory() as folder:
            document = Path(folder) / "report.pdf"
            document.write_bytes(b"%PDF-test")
            ok, message = open_user_file(document, opener=opened.append)
            self.assertTrue(ok)
            self.assertIn("report.pdf", message)
            self.assertEqual(opened, [str(document.resolve())])

    def test_executable_is_blocked(self):
        with tempfile.TemporaryDirectory() as folder:
            executable = Path(folder) / "unknown.exe"
            executable.write_bytes(b"not really an exe")
            self.assertFalse(is_safe_user_file(executable))
            opened = []
            ok, _ = open_user_file(executable, opener=opened.append)
            self.assertFalse(ok)
            self.assertEqual(opened, [])

    def test_script_is_blocked(self):
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "task.ps1"
            script.write_text("Write-Output test", encoding="utf-8")
            self.assertFalse(is_safe_user_file(script))


class LauncherTests(unittest.TestCase):
    def test_builtin_app_uses_argument_list_not_shell(self):
        calls = []
        def fake_popen(args, **kwargs):
            calls.append((args, kwargs))
        launcher = WindowsLauncher(popen=fake_popen, start_file=lambda _: None)
        handled, message = launcher.handle_request("نوت پد رو باز کن")
        self.assertTrue(handled)
        self.assertIn("اجرا کردم", message)
        self.assertEqual(calls[0][0], ["notepad.exe"])
        self.assertFalse(calls[0][1].get("shell", True))

    def test_explicit_document_path_opens(self):
        opened = []
        with tempfile.TemporaryDirectory() as folder:
            document = Path(folder) / "notes.txt"
            document.write_text("hello", encoding="utf-8")
            launcher = WindowsLauncher(start_file=opened.append)
            handled, message = launcher.handle_request(f'open "{document}"')
            self.assertTrue(handled)
            self.assertIn("notes.txt", message)
            self.assertEqual(opened, [str(document.resolve())])

    def test_unknown_program_gives_actionable_feedback(self):
        launcher = WindowsLauncher(
            start_file=lambda _: None,
            popen=lambda *args, **kwargs: None,
            extra_search_roots=lambda: [],
        )
        handled, message = launcher.handle_request("برنامه نمونه ناشناخته رو باز کن")
        self.assertTrue(handled)
        self.assertIn("پیدا نکردم", message)


if __name__ == "__main__":
    unittest.main()
