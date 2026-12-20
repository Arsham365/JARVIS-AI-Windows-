from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from main import CoreOrbWidget, GaugeWidget, configure_ui_font


class DashboardWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["JARVIS-dashboard-tests"])

    def test_application_selects_an_installed_ui_font_or_safe_fallback(self):
        selected, families = configure_ui_font(self.app)
        self.assertTrue(selected)
        installed = {name.casefold() for name in families}
        if installed:
            self.assertIn(selected.casefold(), installed)
        else:
            # Qt's offscreen backend can expose no font families; production
            # startup uses the native Windows backend and selects an installed font.
            self.assertEqual(selected, "Arial")

    def test_core_orb_can_render_a_preview(self):
        widget = CoreOrbWidget()
        widget.resize(420, 230)
        widget.show()
        self.app.processEvents()
        image = widget.grab().toImage()
        self.assertFalse(image.isNull())
        self.assertGreater(image.width(), 100)
        widget.close()

    def test_voice_spectrum_fits_compact_dashboard_regions(self):
        from main import VoiceSpectrumWidget
        widget = VoiceSpectrumWidget()
        self.assertLessEqual(widget.minimumWidth(), 90)
        self.assertLessEqual(widget.minimumHeight(), 32)
        widget.resize(100, 32)
        widget.show()
        self.app.processEvents()
        image = widget.grab().toImage()
        self.assertFalse(image.isNull())
        self.assertEqual(image.width(), 100)
        widget.close()

    def test_system_gauge_accepts_live_metrics(self):
        gauge = GaugeWidget("CPU", 12)
        gauge.set_value(68)
        gauge.resize(100, 100)
        widget_image = gauge.grab().toImage()
        self.assertFalse(widget_image.isNull())
        self.assertEqual(gauge.value, 68)

    def test_system_gauge_clamps_invalid_ranges(self):
        gauge = GaugeWidget("RAM", -10)
        self.assertEqual(gauge.value, 0)
        gauge.set_value(130)
        self.assertEqual(gauge.value, 100)


if __name__ == "__main__":
    unittest.main()
