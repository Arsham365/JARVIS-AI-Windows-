from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QDialog, QVBoxLayout, QWidget
from ai_brain import AISettingsDialog
from safe_tools import FileAccessDialog
from ui_theme import (
    APP_THEME_STYLESHEET,
    DIALOG_THEME_STYLESHEET,
    apply_card_glow,
    apply_dialog_theme,
    install_application_theme,
)


class SharedVisualThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["JARVIS-theme-tests"])

    def test_application_theme_covers_native_dialogs_and_controls(self):
        install_application_theme(self.app)
        stylesheet = self.app.styleSheet()
        for selector in (
            "QDialog", "QMessageBox", "QInputDialog", "QFileDialog",
            "QCalendarWidget", "QComboBox", "QCheckBox", "QListWidget",
            "QProgressBar", "QMenu",
        ):
            with self.subTest(selector=selector):
                self.assertIn(selector, stylesheet)
        self.assertIn("#73e5f4", DIALOG_THEME_STYLESHEET)
        self.assertTrue(APP_THEME_STYLESHEET.strip())

    def test_dialog_theme_adds_one_reusable_header(self):
        dialog = QDialog()
        layout = QVBoxLayout(dialog)
        body = QWidget(dialog)
        layout.addWidget(body)

        header = apply_dialog_theme(
            dialog,
            eyebrow="TEST MODULE",
            title="Test Dialog",
            subtitle="Reusable visual chrome.",
            icon="✦",
        )
        self.assertEqual(dialog.objectName(), "jarvisDialog")
        self.assertIsNotNone(header)
        self.assertEqual(layout.itemAt(0).widget(), header)
        self.assertIsNotNone(dialog.findChild(QWidget, "jarvisDialogTitle"))
        self.assertIsNotNone(dialog.findChild(QWidget, "jarvisDialogAccent"))

        second = apply_dialog_theme(
            dialog,
            eyebrow="TEST MODULE",
            title="Ignored duplicate",
            subtitle="No duplicate header should appear.",
        )
        self.assertIs(second, header)
        self.assertEqual(len(dialog.findChildren(QWidget, "jarvisDialogHeader")), 1)
        dialog.close()

    def test_ai_settings_and_file_manager_use_premium_dialog_chrome(self):
        with patch.object(AISettingsDialog, "_populate_voice_options"):
            ai_dialog = AISettingsDialog()
        file_dialog = FileAccessDialog()

        for dialog in (ai_dialog, file_dialog):
            with self.subTest(dialog=type(dialog).__name__):
                self.assertEqual(dialog.objectName(), "jarvisDialog")
                header = dialog.findChild(QWidget, "jarvisDialogHeader")
                self.assertIsNotNone(header)
                self.assertIsNotNone(dialog.findChild(QWidget, "jarvisDialogTitle"))
            dialog.close()
    def test_card_glow_can_be_applied_and_removed(self):
        card = QWidget()
        effect = apply_card_glow(card, color="#38cde8", blur=16, alpha=40)
        self.assertIsNotNone(effect)
        self.assertIs(card.graphicsEffect(), effect)
        card.close()


if __name__ == "__main__":
    unittest.main()
