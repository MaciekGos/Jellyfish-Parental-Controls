import unittest
from unittest.mock import Mock, patch

from timer_engine import TimerEngine


class TimerStartupTests(unittest.TestCase):
    def test_checks_active_state_before_first_sleep(self):
        config = Mock()
        config.is_active.return_value = False
        timer = TimerEngine(config, None, None)

        with patch("timer_engine.time.sleep", side_effect=RuntimeError("stop")):
            with self.assertRaisesRegex(RuntimeError, "stop"):
                timer.run()

        config.is_active.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
