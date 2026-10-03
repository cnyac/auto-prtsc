import json
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sonetto.storage_io import atomic_write_json, atomic_write_parquet


class AtomicWriteTests(unittest.TestCase):
    def test_json_failure_preserves_existing_file_and_removes_tmp(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text('{"status": "old"}', encoding="utf-8")

            with self.assertRaises(TypeError):
                atomic_write_json(path, {"bad": object()})

            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"status": "old"})
            self.assertFalse(Path(str(path) + ".tmp").exists())

    def test_parquet_replaces_destination_without_leaving_tmp(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "slice.parquet"
            frame = pd.DataFrame({"value": [1.0, 2.0]})

            atomic_write_parquet(path, frame, engine="pyarrow")

            pd.testing.assert_frame_equal(pd.read_parquet(path), frame)
            self.assertFalse(Path(str(path) + ".tmp").exists())


if __name__ == "__main__":
    unittest.main()
