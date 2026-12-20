from __future__ import annotations

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
import main


class MemorySettings:
    values: dict[str, object] = {}

    def __init__(self, *args, **kwargs):
        pass

    def value(self, key, defaultValue=None, type=None):
        value = self.values.get(key, defaultValue)
        if type is not None:
            try:
                return type(value)
            except Exception:
                return defaultValue
        return value

    def setValue(self, key, value):
        self.values[key] = value


class DashboardActionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["JARVIS-action-tests"])

    def setUp(self):
        MemorySettings.values.clear()
        self.window = main.JARVISWindow(start_workers=False)
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.app.processEvents()

    def click(self, button):
        self.assertIsNotNone(button)
        self.assertTrue(button.isEnabled())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def test_dashboard_exposes_registered_actions_for_every_primary_control(self):
        expected = {
            "nav:dashboard", "nav:ai", "nav:agents", "nav:tasks", "nav:calendar",
            "nav:memory", "nav:conversations", "nav:knowledge", "nav:tools", "nav:workflows",
            "side:voice", "side:focus",
            "header:search", "header:notifications", "header:settings", "header:operator",
            "quick:new_chat", "quick:files", "quick:voice", "quick:web",
            "memory:history", "providers:settings",
            "footer:voice", "footer:stop", "footer:send", "footer:briefing",
        }
        self.assertTrue(expected.issubset(set(self.window.action_buttons)))
        self.assertTrue(all(button is not None for button in self.window.action_buttons.values()))
        # STOP is intentionally disabled until the microphone is recording.
        self.assertFalse(self.window.action_buttons["footer:stop"].isEnabled())
        self.assertTrue(all(
            button.isEnabled()
            for key, button in self.window.action_buttons.items()
            if key != "footer:stop"
        ))

    def test_all_navigation_buttons_route_to_real_actions(self):
        routes = {
            "ai": "open_ai_settings",
            "agents": "open_agents_center",
            "tasks": "open_task_center",
            "calendar": "open_calendar_center",
            "memory": "open_memory_center",
            "conversations": "open_conversations",
            "knowledge": "open_file_manager",
            "tools": "open_tools_center",
            "workflows": "open_workflows_center",
        }
        for key, method_name in routes.items():
            with self.subTest(section=key):
                with patch.object(self.window, method_name) as action:
                    self.click(self.window.nav_buttons[key])
                    action.assert_called_once()

    def test_notifications_open_activity_center_not_chat_history(self):
        with patch.object(self.window, "open_activity_center") as activity, \
             patch.object(self.window, "open_conversations") as conversations:
            self.click(self.window.header_buttons["notifications"])
            activity.assert_called_once()
            conversations.assert_not_called()

    def test_operator_and_settings_buttons_are_live(self):
        with patch.object(self.window, "open_operator_center") as operator, \
             patch.object(self.window, "open_ai_settings") as settings:
            self.click(self.window.header_buttons["operator"])
            self.click(self.window.header_buttons["settings"])
            operator.assert_called_once()
            settings.assert_called_once()

    def test_quick_command_buttons_call_their_actions(self):
        cases = [
            ("new_chat", "new_conversation"),
            ("files", "open_file_manager"),
            ("voice", "toggle_listening"),
            ("web", "_run_web_search"),
        ]
        for key, method_name in cases:
            with self.subTest(button=key):
                with patch.object(self.window, method_name) as action:
                    self.click(self.window.quick_buttons[key])
                    action.assert_called_once()

    def test_footer_controls_are_wired(self):
        with patch.object(self.window, "toggle_listening") as voice, \
             patch.object(self.window, "stop_listening") as stop, \
             patch.object(self.window, "send_typed_command") as send, \
             patch.object(self.window, "_show_executive_briefing") as briefing:
            self.click(self.window.footer_buttons["voice"])
            # Simulate the recording state; STOP is disabled until recording begins.
            self.window.footer_buttons["stop"].setEnabled(True)
            self.click(self.window.footer_buttons["stop"])
            self.click(self.window.footer_buttons["send"])
            self.click(self.window.footer_buttons["briefing"])
            voice.assert_called_once()
            stop.assert_called_once()
            send.assert_called_once()
            briefing.assert_called_once()

    def test_search_button_prompts_when_search_box_is_empty(self):
        self.window.search_input.clear()
        with patch.object(main.QInputDialog, "getText", return_value=("JARVIS desktop AI", True)), \
             patch.object(main.webbrowser, "open", return_value=True) as browser:
            self.click(self.window.header_buttons["search"])
            browser.assert_called_once()
            self.assertIn("JARVIS", self.window.search_input.text())

    def test_local_tasks_are_saved_and_loaded(self):
        with patch.object(main, "QSettings", MemorySettings):
            self.assertTrue(self.window._create_local_task("Test task", "2026-12-20"))
            tasks = self.window._load_local_tasks()
            self.assertEqual(len(tasks), 1)
            self.assertEqual(tasks[0]["title"], "Test task")
            self.assertEqual(tasks[0]["date"], "2026-12-20")
            self.assertFalse(tasks[0]["done"])

    def test_focus_mode_can_be_toggled_on_and_off(self):
        old_state = self.window.isFullScreen()
        with patch.object(self.window, "showFullScreen") as fullscreen, \
             patch.object(self.window, "showNormal") as normal:
            self.click(self.window.action_buttons["side:focus"])
            self.assertTrue(self.window._focus_mode)
            fullscreen.assert_called_once()
            self.click(self.window.action_buttons["side:focus"])
            self.assertFalse(self.window._focus_mode)
            normal.assert_called_once()
        self.assertEqual(self.window.isFullScreen(), old_state)


if __name__ == "__main__":
    unittest.main()
