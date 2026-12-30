import unittest
from unittest.mock import patch

import broker_client


class RememberedPinProofTests(unittest.TestCase):
    def test_verify_pin_keeps_the_pin_that_was_actually_typed(self):
        with patch.dict(broker_client._pin_proof, {
            "pin": "1111", "until": 10**12, "hard_until": 10**12,
        }):
            request = {"op": "verify_pin", "pin": "2222"}
            self.assertEqual(
                broker_client._attach_pin(request)["pin"], "2222")

    def test_privileged_write_still_uses_remembered_pin(self):
        with patch.dict(broker_client._pin_proof, {
            "pin": "1111", "until": 10**12, "hard_until": 10**12,
        }):
            request = {"op": "write", "name": "accounts", "content": {}}
            self.assertEqual(
                broker_client._attach_pin(request)["pin"], "1111")


if __name__ == "__main__":
    unittest.main()
