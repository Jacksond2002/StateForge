import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from map_data import build_state_summaries
from mod_writer import ModWriter
from state_parser import load_state_file, save_state_file


class StartDateStateParserTests(unittest.TestCase):
    def test_dated_owner_is_effective_and_edits_stay_in_date_block(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            state_path = root / "10-Test.txt"
            state_path.write_text(
                "state = {\n"
                "\tid = 10\n"
                "\tname = \"STATE_10\"\n"
                "\tstate_category = rural\n"
                "\thistory = {\n"
                "\t\towner = AAA\n"
                "\t\tadd_core_of = AAA\n"
                "\t\t1939.1.1 = {\n"
                "\t\t\towner = BBB\n"
                "\t\t\tadd_core_of = BBB\n"
                "\t\t}\n"
                "\t}\n"
                "\tprovinces = { 1 2 }\n"
                "}\n",
                encoding="utf-8",
            )

            parsed = load_state_file(str(state_path), active_history_date="1939.8.14.12")
            self.assertEqual(parsed.owner, "BBB")
            self.assertIn("AAA", parsed.cores)
            self.assertIn("BBB", parsed.cores)

            parsed.owner = "CCC"
            save_state_file(parsed, str(state_path))
            text = state_path.read_text(encoding="utf-8")
            self.assertIn("1939.8.14={", text)
            self.assertIn("owner=CCC", text)
            base = load_state_file(str(state_path), active_history_date="1936.1.1.12")
            later = load_state_file(str(state_path), active_history_date="1939.8.14.12")
            self.assertEqual(base.owner, "AAA")
            self.assertEqual(later.owner, "CCC")

    def test_state_summaries_use_active_start_date(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            game = root / "game"
            mod = root / "mod"
            state_dir = game / "history/states"
            state_dir.mkdir(parents=True)
            (state_dir / "10-Test.txt").write_text(
                "state = {\n"
                "\tid = 10\n"
                "\tname = \"STATE_10\"\n"
                "\tstate_category = rural\n"
                "\thistory = {\n"
                "\t\towner = AAA\n"
                "\t\t1939.1.1 = { owner = BBB }\n"
                "\t}\n"
                "\tprovinces = { 1 2 }\n"
                "}\n",
                encoding="utf-8",
            )
            mw = ModWriter(str(game), str(mod))
            base = build_state_summaries(mw, active_history_date="1936.1.1")
            later = build_state_summaries(mw, active_history_date="1939.8.14")
            self.assertEqual(base[0].owner, "AAA")
            self.assertEqual(later[0].owner, "BBB")


if __name__ == "__main__":
    unittest.main()
