import unittest

from updater import is_newer_version, select_installer_asset, version_tuple


class UpdaterTests(unittest.TestCase):
    def test_version_comparison(self):
        self.assertEqual(version_tuple("v1.2.3"), (1, 2, 3))
        self.assertTrue(is_newer_version("0.1.1", "0.1.0"))
        self.assertTrue(is_newer_version("v1.0.0", "0.9.9"))
        self.assertFalse(is_newer_version("0.1.0", "0.1.0"))
        self.assertFalse(is_newer_version("0.1.0", "0.1.1"))

    def test_select_installer_asset_prefers_stateforge_setup(self):
        release = {
            "assets": [
                {"name": "notes.txt", "browser_download_url": "https://example.invalid/notes.txt"},
                {"name": "OtherTool.exe", "browser_download_url": "https://example.invalid/other.exe"},
                {"name": "StateForgeSetup-0.2.0.exe", "browser_download_url": "https://example.invalid/sf.exe", "size": 12},
            ]
        }
        asset = select_installer_asset(release)
        self.assertIsNotNone(asset)
        self.assertEqual(asset.name, "StateForgeSetup-0.2.0.exe")
        self.assertEqual(asset.size, 12)


if __name__ == "__main__":
    unittest.main()
