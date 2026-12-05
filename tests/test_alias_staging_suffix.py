"""Reserve every ASCII case spelling of .tmp for direct recovery, not aliases.

These resolver tests use actual files, not a case-insensitive lookup shim.
They do not require a World or deserialize any checkpoint data.
"""
import importlib.machinery
import importlib.util
import itertools
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader(
    "worldheart_alias_staging_suffix", str(ROOT / "worldheart_v02_1.py")
)
spec = importlib.util.spec_from_loader(loader.name, loader)
worldheart = importlib.util.module_from_spec(spec)
sys.modules[loader.name] = worldheart
loader.exec_module(worldheart)


class AliasStagingSuffixTests(unittest.TestCase):
    def make_alias(self, directory, name):
        target = directory / name
        target.write_bytes(b"synthetic recovery evidence")
        alias = directory / "latest.wh"
        try:
            os.symlink(name, alias)
        except (OSError, NotImplementedError) as exc:
            self.skipTest("symlinks unavailable: %s" % exc)
        return target, alias

    def test_all_case_spellings_reserved_for_aliases(self):
        for letters in itertools.product("tT", "mM", "pP"):
            name = "history.wh." + "".join(letters)
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                directory = Path(tmp).resolve()
                target, alias = self.make_alias(directory, name)
                with self.assertRaisesRegex(OSError, "unresolved checkpoint staging evidence"):
                    worldheart.checkpoint_target(str(alias))
                self.assertEqual(target.read_bytes(), b"synthetic recovery evidence")
                self.assertEqual(os.readlink(alias), name)

    def test_direct_staging_path_remains_resolvable(self):
        for letters in itertools.product("tT", "mM", "pP"):
            name = "history.wh." + "".join(letters)
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                target = Path(tmp).resolve() / name
                target.write_bytes(b"synthetic recovery evidence")
                self.assertEqual(worldheart.checkpoint_target(str(target)), (str(target), None))
                self.assertEqual(target.read_bytes(), b"synthetic recovery evidence")

    def test_nonreserved_alias_names(self):
        for name in ("history.wh", "history.TMP.wh", "history.tmpx", "history.Tm"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                target, alias = self.make_alias(Path(tmp).resolve(), name)
                resolved, binding = worldheart.checkpoint_target(str(alias))
                self.assertEqual(resolved, str(target))
                self.assertIsNotNone(binding)
                self.assertEqual(binding[2], name)


if __name__ == "__main__":
    unittest.main()
