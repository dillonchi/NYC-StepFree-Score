import tempfile
import unittest
from pathlib import Path

import h3

from src.app import settings_store
from src.pipeline import cell_names


class CellNameTest(unittest.TestCase):
    def test_words_are_distinct(self):
        self.assertEqual(len(cell_names.WORDS), 128)
        self.assertEqual(len(set(cell_names.WORDS)), 128)

    def test_name_round_trips_and_neighbours_differ(self):
        cells = h3.grid_disk("892a100d99bffff", 20)
        names = {cell: cell_names.name_for(cell) for cell in cells}
        self.assertEqual(len(set(names.values())), len(cells))
        for cell, name in names.items():
            self.assertEqual(cell_names.cell_for(name), cell)

    def test_name_is_stable(self):
        # Saved or shared names must keep pointing at the same cell.
        self.assertEqual(cell_names.name_for("892a100d99bffff"), cell_names.name_for("892a100d99bffff"))
        self.assertIsNone(cell_names.cell_for("not-a-name"))


class SettingsStoreTest(unittest.TestCase):
    def test_save_default_and_profiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "settings.json"
            self.assertEqual(settings_store.load(path), {"default": None, "profiles": []})
            settings_store.set_default({"w_ramp": 50}, path)
            settings_store.put_profile("Mine", {"w_ramp": 10}, path)
            settings_store.put_profile("Mine", {"w_ramp": 20}, path)  # same name replaces
            saved = settings_store.load(path)
            self.assertEqual(saved["default"], {"w_ramp": 50})
            self.assertEqual(saved["profiles"], [{"name": "Mine", "params": {"w_ramp": 20}}])
            settings_store.delete_profile("Mine", path)
            settings_store.set_default(None, path)
            self.assertEqual(settings_store.load(path), {"default": None, "profiles": []})

    def test_damaged_file_is_kept_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text("{broken")
            self.assertEqual(settings_store.load(path)["profiles"], [])
            settings_store.put_profile("Mine", {}, path)
            self.assertEqual(path.with_suffix(".damaged").read_text(), "{broken")


if __name__ == "__main__":
    unittest.main()
