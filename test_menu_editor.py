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
    load_stateforge_bookmark,
    validate_bookmark_document,
    validate_menu_photo_source,
    write_bookmark_document,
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
            self.assertEqual(len(written), 2)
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


if __name__ == "__main__":
    unittest.main()
