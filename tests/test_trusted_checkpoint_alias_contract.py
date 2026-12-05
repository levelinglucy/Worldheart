"""Trusted, stationary same-directory symlink checkpoint contract (draft PR only).

All fixtures use isolated, synthetic Worldheart worlds; never load unknown pickle.
A symlink is not a security boundary against hostile concurrent directory edits.
These checks assert conservative behavior under ordinary use and injected changes.
"""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
from unittest import mock
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "worldheart_v02_1.py"
loader = importlib.machinery.SourceFileLoader("worldheart_alias_contract", str(SOURCE))
spec = importlib.util.spec_from_loader(loader.name, loader)
worldheart = importlib.util.module_from_spec(spec)
sys.modules[loader.name] = worldheart
loader.exec_module(worldheart)


@unittest.skipUnless(hasattr(os, "symlink"), "symlink support unavailable")
class TrustedCheckpointAliasContract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="worldheart-alias-contract-")
        old_cwd = os.getcwd()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(os.chdir, old_cwd)
        os.chdir(self.tmp.name)
        self.data = Path(worldheart.SAVE_DIR)
        self.data.mkdir()
        self.target = self.data / "original.wh"
        self.alias = self.data / worldheart.SAVE_FILE

    def create_fixture_link(self, path, target):
        # Windows can expose symlink() without granting creation privilege.
        # Only the known privilege failure (or missing implementation) is a
        # skip here; unexpected fixture errors must still surface.
        try:
            path.symlink_to(target)
        except NotImplementedError as exc:
            self.skipTest("symlink unavailable: %s" % exc)
        except OSError as exc:
            if getattr(exc, "winerror", None) != 1314:
                raise
            self.skipTest("symlink privilege unavailable: %s" % exc)

    def test_fixture_link_privilege_failure_is_skip(self):
        error = OSError("synthetic privilege failure")
        error.winerror = 1314
        with mock.patch.object(Path, "symlink_to", side_effect=error):
            with self.assertRaisesRegex(unittest.SkipTest, "privilege unavailable"):
                self.create_fixture_link(self.alias, "missing.wh")

    def test_fixture_link_unexpected_failure_is_not_skip(self):
        with mock.patch.object(Path, "symlink_to", side_effect=FileExistsError("unexpected collision")):
            with self.assertRaises(FileExistsError):
                self.create_fixture_link(self.alias, "missing.wh")

    def make_alias(self, seed=9801):
        w = worldheart.World(seed=seed)
        w.save(str(self.target))
        try:
            self.alias.symlink_to(self.target.name)
        except (OSError, NotImplementedError) as exc:
            self.skipTest("symlink unavailable: %s" % exc)
        return w

    def guarded_alias_supported(self):
        return hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_NONBLOCK")

    def assert_missing_guard_refusal(self):
        with self.assertRaisesRegex(OSError, "no safe descriptor flags"):
            worldheart.World.load()
        with self.assertRaisesRegex(OSError, "no safe descriptor flags"):
            worldheart.World(seed=9809).save()

    def test_world_api_resumes_and_saves_through_trusted_relative_alias(self):
        self.make_alias()
        original = self.target.read_bytes()
        if not self.guarded_alias_supported():
            self.assert_missing_guard_refusal()
            self.assertEqual(self.target.read_bytes(), original)
            self.assertTrue(self.alias.is_symlink())
            self.assertEqual(os.readlink(self.alias), self.target.name)
            self.assertFalse(Path(str(self.target) + ".tmp").exists())
            self.assertFalse(Path(str(self.alias) + ".tmp").exists())
            return
        resumed = worldheart.World.load()
        self.assertEqual(resumed.seed, 9801)
        resumed.tick += 1
        resumed.save()
        self.assertTrue(self.alias.is_symlink())
        self.assertEqual(os.readlink(self.alias), self.target.name)
        self.assertEqual(self.alias.read_bytes(), self.target.read_bytes())
        self.assertNotEqual(original, self.target.read_bytes())
        self.assertEqual(worldheart.World.load().tick, 1)

    def test_alias_target_must_not_be_unresolved_staging_evidence(self):
        # A valid checkpoint envelope can survive an interrupted publication
        # under *.tmp. An alias must not promote that evidence to a live
        # checkpoint and then overwrite it during a routine rolling save.
        source = self.data / "older_world.wh"
        worldheart.World(seed=9822).save(str(source))
        unresolved = self.data / "older_world.wh.tmp"
        source.rename(unresolved)
        before = unresolved.read_bytes()
        self.create_fixture_link(self.alias, unresolved.name)
        with self.assertRaisesRegex(OSError, "Unsafe checkpoint path"):
            worldheart.World.load()
        with self.assertRaisesRegex(OSError, "Unsafe checkpoint path"):
            worldheart.World(seed=9823).save()
        self.assertEqual(unresolved.read_bytes(), before)
        self.assertTrue(self.alias.is_symlink())
        self.assertEqual(os.readlink(self.alias), unresolved.name)
        self.assertFalse(Path(str(unresolved) + ".tmp").exists())

    def test_symlinked_ancestor_refuses_load_and_both_save_modes(self):
        # A regular immediate directory can still be reached through a
        # symlinked ancestor. Final-component-only checks must not authorize
        # a checkpoint read or publication through that redirected path.
        outside = self.data / "protected_history"
        nested = outside / "nested"
        nested.mkdir(parents=True)
        old = nested / worldheart.SAVE_FILE
        worldheart.World(seed=9890).save(str(old))
        before = old.read_bytes()
        alias_parent = self.data / "redirect"
        try:
            alias_parent.symlink_to(outside.name, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest("directory symlinks unavailable: %s" % exc)
        redirected = alias_parent / "nested" / worldheart.SAVE_FILE
        named = alias_parent / "nested" / "new_named.wh"
        local_alias = nested / "shortcut.wh"
        local_alias.symlink_to(worldheart.SAVE_FILE)

        with self.assertRaisesRegex(OSError, "Unsafe checkpoint path"):
            worldheart.World.load(str(redirected))
        with self.assertRaisesRegex(OSError, "Unsafe checkpoint path"):
            worldheart.World(seed=9891).save(str(redirected))
        with self.assertRaisesRegex(OSError, "Unsafe checkpoint path"):
            worldheart.World(seed=9892).save(str(named), replace_existing=False)
        with self.assertRaisesRegex(OSError, "Unsafe checkpoint path"):
            worldheart.World.load(str(alias_parent / "nested" / local_alias.name))
        self.assertEqual(old.read_bytes(), before)
        self.assertFalse(named.exists())
        self.assertFalse(Path(str(redirected) + ".tmp").exists())
        self.assertTrue(local_alias.is_symlink())

    def test_stale_target_temp_refuses_save_without_touching_history(self):
        self.make_alias(seed=9802)
        original = self.target.read_bytes()
        stale = Path(str(self.target) + ".tmp")
        stale.write_bytes(b"do not erase recovery evidence")
        if self.guarded_alias_supported():
            with self.assertRaises(FileExistsError):
                worldheart.World(seed=9803).save()
        else:
            self.assert_missing_guard_refusal()
        self.assertEqual(self.target.read_bytes(), original)
        self.assertEqual(stale.read_bytes(), b"do not erase recovery evidence")
        self.assertTrue(self.alias.is_symlink())

    def test_alias_name_temp_also_blocks_save(self):
        self.make_alias(seed=9810)
        before = self.target.read_bytes()
        stale = Path(str(self.alias) + ".tmp")
        stale.write_bytes(b"older alias temp evidence")
        if self.guarded_alias_supported():
            with self.assertRaises(FileExistsError):
                worldheart.World(seed=9811).save()
        else:
            self.assert_missing_guard_refusal()
        self.assertEqual(before, self.target.read_bytes())
        self.assertEqual(stale.read_bytes(), b"older alias temp evidence")
        self.assertFalse(Path(str(self.target) + ".tmp").exists())

    def test_alias_to_another_link_is_refused(self):
        self.make_alias(seed=9812)
        self.alias.unlink()
        middle = self.data / "middle.wh"
        middle.symlink_to(self.target.name)
        self.alias.symlink_to(middle.name)
        with self.assertRaisesRegex(OSError, "Unsafe checkpoint path"):
            worldheart.World.load()
        with self.assertRaisesRegex(OSError, "Unsafe checkpoint path"):
            worldheart.World(seed=9813).save()
        self.assertEqual(os.readlink(self.alias), middle.name)

    def test_alias_repoint_during_serialization_aborts_publication(self):
        self.make_alias(seed=9804)
        original = self.target.read_bytes()
        outsider = self.data / "other.wh"
        outsider.write_bytes(b"sentinel")
        if not self.guarded_alias_supported():
            with mock.patch.object(worldheart.pickle, "dumps") as dumps:
                self.assert_missing_guard_refusal()
                dumps.assert_not_called()
            self.assertEqual(self.target.read_bytes(), original)
            self.assertEqual(outsider.read_bytes(), b"sentinel")
            self.assertTrue(self.alias.is_symlink())
            self.assertEqual(os.readlink(self.alias), self.target.name)
            self.assertFalse(Path(str(self.target) + ".tmp").exists())
            self.assertFalse(Path(str(self.alias) + ".tmp").exists())
            return
        original_dumps = worldheart.pickle.dumps

        def swap_alias(*args, **kwargs):
            payload = original_dumps(*args, **kwargs)
            self.alias.unlink()
            self.alias.symlink_to(outsider.name)
            return payload

        with mock.patch.object(worldheart.pickle, "dumps", side_effect=swap_alias):
            with self.assertRaisesRegex(OSError, "Unsafe checkpoint path"):
                worldheart.World(seed=9805).save()
        self.assertEqual(self.target.read_bytes(), original)
        self.assertEqual(outsider.read_bytes(), b"sentinel")
        self.assertTrue(self.alias.is_symlink())

    def test_dangling_relative_alias_refused_and_retained(self):
        self.create_fixture_link(self.alias, "missing.wh")
        with self.assertRaises(OSError):
            worldheart.World.load()
        with self.assertRaises(OSError):
            worldheart.World(seed=9806).save()
        self.assertTrue(self.alias.is_symlink())
        self.assertEqual(os.readlink(self.alias), "missing.wh")

    def test_start_new_world_via_aliased_history_requires_separate_directory(self):
        self.make_alias(seed=9807)
        original = self.target.read_bytes()
        with mock.patch.object(worldheart, "genesis_screen"), mock.patch("builtins.input", side_effect=["n", "123"]):
            with self.assertRaises(SystemExit):
                worldheart.choose_world()
        self.assertEqual(self.target.read_bytes(), original)
        self.assertTrue(self.alias.is_symlink())


if __name__ == "__main__":
    unittest.main()
