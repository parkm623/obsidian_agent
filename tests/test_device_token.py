"""Device protection tests only use synthetic byte strings."""
import os
import unittest
from unittest.mock import patch

from obsidian_agent import device_token


class DeviceTokenTests(unittest.TestCase):
    sample = b'test-only-dummy\x00local-grant\xfe\xff'

    def test_unsupported_os_rejects_both_operations_without_fallback(self):
        with patch.object(device_token.os, 'name', 'posix'):
            for fn in (device_token.protect, device_token.unprotect):
                with self.assertRaises(ValueError) as error:
                    fn(self.sample)
                self.assertNotIn('dummy', str(error.exception))

    def test_invalid_token_types_do_not_leak_bytes_or_get_coerced(self):
        for fn in (device_token.protect, device_token.unprotect):
            for invalid in (None, 'dummy', b'', 7, bytearray(self.sample)):
                with self.subTest(name=fn.__name__, kind=type(invalid)), self.assertRaises(ValueError) as error:
                    fn(invalid)
                self.assertNotIn('dummy', str(error.exception))

    @unittest.skipUnless(os.name == 'nt', 'Windows DPAPI only')
    def test_current_user_round_trip_and_tamper_rejection(self):
        ciphertext = device_token.protect(self.sample)
        self.assertIsInstance(ciphertext, bytes)
        self.assertNotIn(self.sample, ciphertext)
        self.assertEqual(device_token.unprotect(ciphertext), self.sample)
        self.assertNotEqual(device_token.protect(self.sample), ciphertext)
        damaged = ciphertext[:-1] + bytes([ciphertext[-1] ^ 1])
        for bogus in (self.sample, damaged, ciphertext[:16]):
            with self.assertRaises(ValueError) as error:
                device_token.unprotect(bogus)
            self.assertNotIn('dummy', str(error.exception))

    @unittest.skipUnless(os.name == 'nt', 'Windows DPAPI only')
    def test_dpapi_unavailable_never_returns_plaintext_or_a_native_error(self):
        with patch('ctypes.WinDLL', side_effect=OSError('native error with dummy material')):
            for fn in (device_token.protect, device_token.unprotect):
                with self.assertRaises(ValueError) as error:
                    fn(self.sample)
                self.assertNotIn('dummy', str(error.exception))
