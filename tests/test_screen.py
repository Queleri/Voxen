"""Input and consent boundaries for the native screen bridge."""
import threading
import unittest
from unittest.mock import patch

from backend.screen import ScreenController, validate_region


class ScreenValidationTests(unittest.TestCase):
    def test_negative_virtual_desktop_coordinates(self):
        with patch('backend.screen.virtual_screen', return_value=(-1920, 0, 3840, 1080)):
            self.assertEqual(validate_region((-1800, 50, 300, 200)), (-1800, 50, 300, 200))

    def test_rejects_empty_offscreen_and_oversized_regions(self):
        with patch('backend.screen.virtual_screen', return_value=(0, 0, 3840, 1080)):
            for rect in ((0, 0, 0, 40), (-1, 0, 100, 100), (3800, 0, 100, 100),
                         (0, 0, 3000, 2000), (True, 0, 100, 100)):
                with self.subTest(rect=rect), self.assertRaises(ValueError):
                    validate_region(rect)


class ScreenConsentTests(unittest.TestCase):
    def setUp(self):
        class Engine:
            _lock = threading.RLock()
            phase = 'listening'
            session_provider = 'groq'
        self.controller = ScreenController(object(), lambda: Engine())
        self.controller.phase = 'selected'
        self.controller.region = (10, 10, 100, 100)
        self.controller.token = 'chosen'

    def test_cloud_vision_needs_explicit_consent(self):
        with patch('backend.screen.virtual_screen', return_value=(0, 0, 1920, 1080)):
            with self.assertRaisesRegex(ValueError, 'согласие'):
                self.controller.confirm('chosen', 'vision', False)
        self.assertEqual(self.controller.phase, 'selected')

    def test_stale_confirmation_and_unknown_operation_rejected(self):
        with self.assertRaises(ValueError):
            self.controller.confirm('stale', 'ocr', False)
        with self.assertRaises(ValueError):
            self.controller.confirm('chosen', 'command', False)
        self.assertEqual(self.controller.phase, 'selected')

    def test_cancel_discards_coordinates_and_token(self):
        result = self.controller.cancel()
        self.assertEqual(result['phase'], 'cancelled')
        self.assertIsNone(result['region'])
        self.assertIsNone(result['token'])

    def test_cannot_hide_window_without_recovery_hotkey(self):
        with self.assertRaises(ValueError):
            self.controller.window_action('hide')


if __name__ == '__main__':
    unittest.main()
