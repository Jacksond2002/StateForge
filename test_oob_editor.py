import tempfile
import unittest
from pathlib import Path

from oob_editor import build_country_history_text, build_oob_text, generate_default_oob, parse_oob_file


class OOBEditorTests(unittest.TestCase):
    def test_old_stateforge_support_coordinates_export_as_vanilla(self):
        old_text = """division_template = {
\tname = "Old StateForge"
\tregiments = {
\t\tinfantry = { x = 0 y = 0 }
\t}
\tsupport = {
\t\trecon = { x = 0 y = 0 }
\t\tengineer = { x = 1 y = 0 }
\t}
}
units = {
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "EFA_1936.txt"
            path.write_text(old_text, encoding="utf-8")
            doc = parse_oob_file(path, "EFA")

        rebuilt = build_oob_text(doc, {1: 1})
        self.assertIn("recon = { x = 0 y = 0 }", rebuilt)
        self.assertIn("engineer = { x = 0 y = 1 }", rebuilt)
        self.assertNotIn("engineer = { x = 1 y = 0 }", rebuilt)

    def test_default_oob_writes_matching_starting_setup(self):
        doc = generate_default_oob("EFA", [567])

        oob_text = build_oob_text(doc, {567: 1735})
        self.assertIn("artillery_brigade = { x = 3 y = 0 }", oob_text)
        self.assertIn("engineer = { x = 0 y = 0 }", oob_text)
        self.assertIn("recon = { x = 0 y = 1 }", oob_text)

        history_text = build_country_history_text(doc, "EFA_1936", "capital = 567\n")
        for tech in ["infantry_weapons", "infantry_weapons1", "gw_artillery", "tech_support", "tech_engineers", "tech_recon"]:
            self.assertIn(f"\t{tech} = 1", history_text)
        self.assertIn("add_manpower = 500000", history_text)
        self.assertIn("type = infantry_equipment_0", history_text)
        self.assertIn("type = support_equipment_1", history_text)
        self.assertIn("type = artillery_equipment_1", history_text)


if __name__ == "__main__":
    unittest.main()
