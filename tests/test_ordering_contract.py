"""Test-first compatibility contract for the opt-in ordering repair.

Synthetic, trusted checkpoints only. This branch is deliberately red before
implementation; a passing historical-reader refusal must not be interpreted
as a safe unpickling guarantee.
"""
import ast
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import worldheart_v02_1 as wh

LEGACY = "legacy-set-v1"
CANONICAL = "canonical-neighbor-v2"
FORMAT = "worldheart-checkpoint-v2"


def historical_loader():
    # Execute only the unchanged historical load method, not its CLI.
    tree = ast.parse((ROOT / "Worldheart simulator").read_text(encoding="utf-8"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef)
               and n.name == "World")
    fn = next(n for n in cls.body if isinstance(n, ast.FunctionDef)
              and n.name == "load")
    fn.decorator_list = []
    scope = {k: getattr(wh, k) for k in ("os", "json", "pickle", "zlib",
                                         "stable_hash", "SAVE_DIR", "SAVE_FILE")}
    exec(compile(ast.Module(body=[fn], type_ignores=[]),
                 "<historical World.load>", "exec"), scope)
    return scope["load"]


class OrderingContract(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.legacy = self.root / "legacy"
        self.canonical = self.root / "canonical"
        for name, value in (("SAVE_DIR", str(self.legacy)),
                            ("CANONICAL_SAVE_DIR", str(self.canonical))):
            p = patch.object(wh, name, value, create=True)
            p.start()
            self.addCleanup(p.stop)

    def contents(self):
        return {str(p.relative_to(self.root)): p.read_bytes()
                for p in self.root.rglob("*") if p.is_file()}

    def canonical_world(self):
        return wh.World(17, ordering_mode=CANONICAL)

    def test_legacy_default_envelope_unchanged(self):
        world = wh.World(17)
        path = Path(world.save())
        self.assertEqual(path.parent, self.legacy)
        envelope = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(set(envelope), {"version", "seed", "tick", "hash", "payload"})
        self.assertEqual(wh.World.load(str(path)).seed, 17)
        self.assertFalse(self.canonical.exists())

    def test_unknown_genesis_refuses_before_writes(self):
        with self.assertRaises(ValueError):
            wh.World(17, ordering_mode="unknown")
        self.assertEqual(self.contents(), {})
        self.assertFalse(self.legacy.exists())
        self.assertFalse(self.canonical.exists())

    def test_opt_in_isolated_envelope_and_fork(self):
        legacy = wh.World(17)
        legacy.save()
        old = self.contents()
        world = self.canonical_world()
        path = Path(world.save())
        named = Path(world.save_named("research"))
        self.assertEqual(path.parent, self.canonical)
        self.assertEqual(named.parent, self.canonical)
        env = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(env["format"], FORMAT)
        self.assertEqual(env["ordering_mode"], CANONICAL)
        self.assertIn("state_payload", env)
        self.assertNotIn("payload", env)
        self.assertEqual(world.fork(False).ordering_mode, CANONICAL)
        restored = wh.World.load(str(path), ordering_mode=CANONICAL)
        self.assertEqual(restored.ordering_mode, CANONICAL)
        self.assertEqual(restored.rng.getstate(), world.rng.getstate())
        self.assertEqual({k: self.contents()[k] for k in old}, old)

    def test_historical_reader_rejects_before_unpickle(self):
        path = self.canonical_world().save()
        load = historical_loader()
        before = self.contents()
        with patch.object(wh.pickle, "loads", side_effect=AssertionError("decoded")) as decode:
            with self.assertRaises(KeyError):
                load(path)
            decode.assert_not_called()
        self.assertEqual(self.contents(), before)

    def test_wrong_mode_refuses_before_unpickle(self):
        old_path = wh.World(17).save()
        new_path = self.canonical_world().save()
        before = self.contents()
        with patch.object(wh.pickle, "loads", side_effect=AssertionError("decoded")) as decode:
            for path, mode in ((old_path, CANONICAL), (new_path, LEGACY)):
                with self.subTest(mode=mode), self.assertRaises(ValueError):
                    wh.World.load(path, ordering_mode=mode)
            decode.assert_not_called()
        self.assertEqual(self.contents(), before)

    def test_canonical_malformed_envelopes_refuse_before_unpickle(self):
        path = Path(self.canonical_world().save())
        valid = json.loads(path.read_text(encoding="utf-8"))
        variants = [
            {**valid, "format": "unknown"},
            {k: v for k, v in valid.items() if k != "ordering_mode"},
            {**valid, "ordering_mode": LEGACY},
            {**valid, "payload": valid["state_payload"]},
            {**valid, "hash": "bad"},
        ]
        for i, env in enumerate(variants):
            bad = path.parent / ("bad%d.wh" % i)
            bad.write_text(json.dumps(env), encoding="utf-8")
            before = self.contents()
            with self.subTest(i=i), patch.object(
                    wh.pickle, "loads", side_effect=AssertionError("decoded")) as decode:
                with self.assertRaises(ValueError):
                    wh.World.load(str(bad), ordering_mode=CANONICAL)
                decode.assert_not_called()
            self.assertEqual(self.contents(), before)

    def test_canonical_save_cannot_target_legacy_rolling_file(self):
        target = wh.World(17).save()
        world = self.canonical_world()
        before = self.contents()
        with self.assertRaises(ValueError):
            world.save(target)
        self.assertEqual(self.contents(), before)


if __name__ == "__main__":
    unittest.main()
