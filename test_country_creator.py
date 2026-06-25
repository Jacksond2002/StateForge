import tempfile
import unittest
from pathlib import Path

from country_creator import (
    COUNTRY_TAGS_REL,
    LEGACY_COUNTRY_TAGS_REL,
    _ensure_early_country_tags_file,
)


class CountryTagLoadOrderTests(unittest.TestCase):
    def test_legacy_zz_country_tags_are_moved_to_early_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod_root = Path(tmp)
            legacy = mod_root / LEGACY_COUNTRY_TAGS_REL
            legacy.parent.mkdir(parents=True)
            legacy.write_text(
                "# StateForge generated country tags\n"
                'EFA = "countries/Eastern_Federation.txt"\n',
                encoding="utf-8",
            )

            target = _ensure_early_country_tags_file(mod_root)

            self.assertEqual(target, mod_root / COUNTRY_TAGS_REL)
            self.assertTrue(target.exists())
            self.assertIn("EFA", target.read_text(encoding="utf-8"))
            self.assertFalse(legacy.exists())

    def test_legacy_tags_merge_without_duplicate_tags(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod_root = Path(tmp)
            target = mod_root / COUNTRY_TAGS_REL
            legacy = mod_root / LEGACY_COUNTRY_TAGS_REL
            target.parent.mkdir(parents=True)
            target.write_text(
                "# StateForge generated country tags\n"
                'EFA = "countries/Eastern_Federation.txt"\n',
                encoding="utf-8",
            )
            legacy.write_text(
                "# StateForge generated country tags\n"
                'EFA = "countries/Eastern_Federation.txt"\n'
                'N01 = "countries/New_Country.txt"\n',
                encoding="utf-8",
            )

            _ensure_early_country_tags_file(mod_root)
            text = target.read_text(encoding="utf-8")

            self.assertEqual(text.count("EFA ="), 1)
            self.assertIn("N01", text)
            self.assertFalse(legacy.exists())


if __name__ == "__main__":
    unittest.main()
