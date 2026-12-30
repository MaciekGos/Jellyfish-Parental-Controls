import unittest
from unittest.mock import Mock, call

from single_instance import acquire_instance_mutex


class SingleInstanceTests(unittest.TestCase):
    def setUp(self):
        self.create_mutex = Mock(return_value=123)
        self.kernel32 = Mock(CreateMutexW=self.create_mutex)
        self.set_last_error = Mock()
        self.get_last_error = Mock(return_value=0)

    def test_mutex_handle_is_kept_for_the_first_instance(self):
        handle = acquire_instance_mutex(
            self.kernel32, self.set_last_error, self.get_last_error)

        self.assertEqual(handle, 123)
        self.set_last_error.assert_called_once_with(0)
        self.create_mutex.assert_called_once_with(
            None, False, "Local\\JellyfishPCAppSingleton")
        self.kernel32.CloseHandle.assert_not_called()

    def test_existing_mutex_closes_duplicate_handle_and_signals_exit(self):
        self.get_last_error.return_value = 183

        handle = acquire_instance_mutex(
            self.kernel32, self.set_last_error, self.get_last_error)

        self.assertIsNone(handle)
        self.kernel32.CloseHandle.assert_called_once_with(123)


if __name__ == "__main__":
    unittest.main()
