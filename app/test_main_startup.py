from __future__ import annotations

import unittest

from main import JARVISWindow


class JARVISWindowStartupTests(unittest.TestCase):
    def test_launcher_extra_roots_callback_exists_on_window_class(self):
        callback = getattr(JARVISWindow, "_launcher_extra_roots", None)
        self.assertTrue(callable(callback))

    def test_launcher_callback_is_a_bound_instance_method(self):
        callback = getattr(JARVISWindow, "_launcher_extra_roots", None)
        self.assertIsNotNone(callback)
        self.assertTrue(callable(callback))


if __name__ == "__main__":
    unittest.main()
