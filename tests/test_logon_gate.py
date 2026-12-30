import unittest
from unittest.mock import Mock, patch

from timer_engine import TimerEngine


class LogonGateTests(unittest.TestCase):
    """Licznik nie może naliczać ani rozliczać czasu przed zalogowaniem dziecka."""

    def _engine(self):
        config = Mock()
        config.is_active.return_value = True
        config.get_role.return_value = "child"
        config.get_remaining_minutes.return_value = 60.0
        return config, TimerEngine(config, Mock(), Mock())

    def test_does_not_count_before_child_logs_on(self):
        config, timer = self._engine()

        with patch("timer_engine.windows_accounts.is_session_active",
                   return_value=True), \
                patch("timer_engine.windows_accounts.is_user_logged_on",
                      return_value=False), \
                patch("timer_engine.time.sleep", side_effect=RuntimeError("stop")):
            with self.assertRaisesRegex(RuntimeError, "stop"):
                timer.run()

        config.add_used_seconds.assert_not_called()

    def test_counts_after_child_logs_on(self):
        config, timer = self._engine()

        with patch("timer_engine.windows_accounts.is_session_active",
                   return_value=True), \
                patch("timer_engine.windows_accounts.is_user_logged_on",
                      return_value=True), \
                patch("timer_engine.time.sleep", side_effect=RuntimeError("stop")):
            with self.assertRaisesRegex(RuntimeError, "stop"):
                timer.run()

        config.add_used_seconds.assert_called_once_with(timer._tick_interval)


if __name__ == "__main__":
    unittest.main()
