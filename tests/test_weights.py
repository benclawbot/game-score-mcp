import hashlib
from pathlib import Path
import tempfile
import unittest

from gamescore.weights import MANIFEST, matches, install


class WeightChecks(unittest.TestCase):
    def test_pinned_bundle(self):
        self.assertEqual(len(MANIFEST["revision"]), 40)
        files = MANIFEST["files"]
        self.assertEqual(sum(i["path"].endswith(".safetensors") for i in files), 4)
        self.assertTrue(all("sha256" in i for i in files if i["path"].endswith(".safetensors")))
        self.assertTrue(all(not Path(i["path"]).is_absolute() and ".." not in Path(i["path"]).parts
                            for i in files))

    def test_dry_run_and_integrity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            install(root)
            self.assertEqual(list(root.iterdir()), [])
            file = root / "config.json"
            file.write_bytes(b"abc")
            self.assertTrue(matches(file, {"size":3,"sha256":hashlib.sha256(b"abc").hexdigest()}))
            self.assertTrue(matches(file, {"size":3,"git_blob":"f2ba8f84ab5c1bce84a7b441cb1959cfc7093b7f"}))
            with self.assertRaises(SystemExit):
                install(root)
            self.assertEqual(file.read_bytes(), b"abc")
