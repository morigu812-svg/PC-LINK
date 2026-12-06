import unittest
from self_update import ASSET, expected_hash, latest_windows_release


class UpdateSelectionTests(unittest.TestCase):
    def test_selects_newer_verified_windows_release(self):
        assets=[{'name':ASSET,'size':123},{'name':'SHA256SUMS.txt','size':70}]
        releases=[{'tag_name':'preview-90-1','assets':assets},
                  {'tag_name':'preview-88-1','assets':assets},
                  {'tag_name':'preview-91-1','assets':[]},
                  {'tag_name':'preview-92-1','assets':assets,'draft':True}]
        self.assertEqual(latest_windows_release(releases,89)[0],90)
        self.assertIsNone(latest_windows_release(releases,90))

    def test_checksum_matches_only_named_executable(self):
        digest='a'*64
        self.assertEqual(expected_hash(f'{digest}  {ASSET}\n'),digest)
        with self.assertRaises(ValueError):
            expected_hash(f'{digest}  other.exe\n')
