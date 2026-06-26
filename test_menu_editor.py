import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from clausewitz_text import ensure_balanced
from menu_editor import (
    BookmarkCountry,
    BookmarkDocument,
    FRONTEND_BG_SIZE,
    FRONTEND_BG_SMALL_SIZE,
    MenuEditorError,
    build_bookmark_text,
    build_bookmarks_text,
    is_1939_bookmark_hidden,
    load_stateforge_bookmarks,
    load_stateforge_bookmark,
    revert_country_selector_template,
    validate_bookmark_document,
    validate_bookmark_documents,
    validate_menu_photo_source,
    write_1939_visibility_override,
    write_bookmark_document,
    write_bookmark_documents,
    write_country_selector_template,
    write_loading_screen,
    write_main_menu_background,
)


class MenuEditorWriterTests(unittest.TestCase):
    def _image(self, folder: Path, name: str = "source.png", size=(2048, 1536)) -> Path:
        path = folder / name
        Image.new("RGB", size, (80, 90, 60)).save(path)
        return path

    def test_photo_rules_and_dds_writes(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            mod = root / "mod"
            source = self._image(root)
            tiny = self._image(root, "tiny.png", (64, 64))

            self.assertEqual(validate_menu_photo_source(source), (2048, 1536))
            with self.assertRaises(MenuEditorError):
                validate_menu_photo_source(tiny)

            written = write_main_menu_background(source, mod)
            self.assertEqual(len(written), 6)
            with Image.open(mod / "gfx/loadingscreens/stateforge_main_menu.dds") as im:
                self.assertEqual(im.size, FRONTEND_BG_SIZE)
            with Image.open(mod / "gfx/loadingscreens/stateforge_main_menu_small.dds") as im:
                self.assertEqual(im.size, FRONTEND_BG_SMALL_SIZE)
            self.assertTrue(ensure_balanced((mod / "interface/stateforge_frontend_backgrounds.gfx").read_text()))

            written = write_loading_screen(source, mod, 4)
            self.assertEqual(len(written), 2)
            with Image.open(mod / "gfx/loadingscreens/load_4.dds") as im:
                self.assertEqual(im.size, FRONTEND_BG_SIZE)
            with self.assertRaises(MenuEditorError):
                write_loading_screen(source, mod, 99)

    def test_bookmark_rules_write_and_parse(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            mod = root / "mod"
            game = root / "game"
            doc = BookmarkDocument(
                title="My Scenario",
                desc="Pick your side.",
                date="1936.1.1.12",
                default_country="CAU",
                countries=[
                    BookmarkCountry("CAU", "Caucasus Union", "neutrality", "CAU_STATEFORGE_BOOKMARK_DESC"),
                    BookmarkCountry("USA", "United States", "democratic", "USA_STATEFORGE_BOOKMARK_DESC"),
                ],
            )

            self.assertEqual(validate_bookmark_document(doc), [])
            self.assertTrue(ensure_balanced(build_bookmark_text(doc)))
            written = write_bookmark_document(doc, mod)
            self.assertEqual(len(written), 3)
            loaded = load_stateforge_bookmark(game, mod, [])
            self.assertEqual([c.tag for c in loaded.countries], ["CAU", "USA"])

            duplicate = BookmarkDocument(
                title="Bad",
                desc="Bad",
                date="1936.1.1",
                default_country="CAU",
                countries=[BookmarkCountry("CAU"), BookmarkCountry("CAU")],
            )
            self.assertTrue(validate_bookmark_document(duplicate))

    def test_multiple_start_dates_write_parse_and_reject_duplicates(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            mod = root / "mod"
            game = root / "game"
            docs = [
                BookmarkDocument(
                    title="Gathering Storm",
                    desc="First start date.",
                    date="1936.1.1.12",
                    default_country="CAU",
                    countries=[BookmarkCountry("CAU", "Caucasus Union", "neutrality")],
                ),
                BookmarkDocument(
                    title="Custom War",
                    desc="Second start date.",
                    date="1941.6.22.12",
                    default_country="USA",
                    countries=[BookmarkCountry("USA", "United States", "democratic")],
                ),
            ]

            self.assertEqual(validate_bookmark_documents(docs), [])
            text = build_bookmarks_text(docs)
            self.assertTrue(ensure_balanced(text))
            self.assertEqual(text.count("\tbookmark = {"), 2)
            written = write_bookmark_documents(docs, mod)
            self.assertEqual(len(written), 3)
            loaded = load_stateforge_bookmarks(game, mod, [])
            self.assertEqual([doc.date for doc in loaded], ["1936.1.1.12", "1941.6.22.12"])
            self.assertEqual([[c.tag for c in doc.countries] for doc in loaded], [["CAU"], ["USA"]])

            duplicate_dates = [docs[0], BookmarkDocument(
                title="Duplicate",
                desc="Bad duplicate date.",
                date="1936.1.1.12",
                default_country="USA",
                countries=[BookmarkCountry("USA", "United States", "democratic")],
            )]
            self.assertTrue(validate_bookmark_documents(duplicate_dates))

            docs[1].enabled = False
            write_bookmark_documents(docs, mod)
            text = (mod / "common/bookmarks/stateforge_bookmarks.txt").read_text(encoding="utf-8")
            self.assertEqual(text.count("\tbookmark = {"), 1)
            loaded = load_stateforge_bookmarks(game, mod, [])
            self.assertEqual(len(loaded), 2)
            self.assertFalse(next(doc for doc in loaded if doc.date == "1941.6.22.12").enabled)

    def test_1939_visibility_override_is_reversible(self):
        with TemporaryDirectory() as td:
            mod = Path(td) / "mod"

            self.assertFalse(is_1939_bookmark_hidden(mod))
            written = write_1939_visibility_override(mod, hidden=True)
            self.assertEqual(len(written), 1)
            override = mod / "common/bookmarks/blitzkrieg.txt"
            self.assertTrue(override.exists())
            self.assertTrue(is_1939_bookmark_hidden(mod))
            self.assertTrue(ensure_balanced(override.read_text()))

            changed = write_1939_visibility_override(mod, hidden=False)
            self.assertEqual(changed, [override])
            self.assertFalse(override.exists())
            self.assertFalse(is_1939_bookmark_hidden(mod))

            override.parent.mkdir(parents=True, exist_ok=True)
            override.write_text("bookmarks = {\n\tbookmark = {}\n}\n", encoding="utf-8")
            with self.assertRaises(MenuEditorError):
                write_1939_visibility_override(mod, hidden=False)

    def test_country_selector_template_export_and_revert(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            game = root / "game"
            mod = root / "mod"
            gui = game / "interface/frontendgamesetupview.gui"
            gui.parent.mkdir(parents=True)
            gui.write_text(
                "guiTypes = {\n"
                "\tcontainerWindowType = {\n"
                "\t\tname = \"gamesetup_interesting_countries_window\"\n"
                "\t\tsize = { width=1225 height=717 }\n"
                "\t}\n"
                "}\n",
                encoding="utf-8",
            )

            written = write_country_selector_template(game, mod, "hero_3")
            out = mod / "interface/frontendgamesetupview.gui"
            self.assertIn(out, written)
            text = out.read_text(encoding="utf-8")
            self.assertIn("Country selector template: hero_3", text)
            self.assertIn("width=760 height=520", text)
            self.assertTrue(ensure_balanced(text))

            changed = revert_country_selector_template(mod)
            self.assertIn(out, changed)
            self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
