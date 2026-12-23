from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from core_visual import HolographicCoreWidget


class HolographicCoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["JARVIS-core-tests"])

    def test_widget_renders_and_supports_all_runtime_states(self):
        widget = HolographicCoreWidget()
        widget.resize(620, 420)
        for state in ("ready", "listening", "thinking", "speaking"):
            widget.set_state(state)
            self.assertEqual(widget.state, state)
            self.app.processEvents()
            image = widget.grab().toImage()
            self.assertFalse(image.isNull())
        widget.close()

    def test_unknown_state_falls_back_to_ready(self):
        widget = HolographicCoreWidget()
        widget.set_state("unknown")
        self.assertEqual(widget.state, "ready")
        widget.close()


if __name__ == "__main__":
    unittest.main()
