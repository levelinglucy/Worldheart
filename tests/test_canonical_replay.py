"""Exercise the actual opt-in ordering implementation, without monkeypatching physics.

Trusted synthetic checkpoint fixtures only. Snapshot normalization follows the
research-only test_environment_replay_diagnostic.py in PR #15. Equality excludes
the disk-write flag and checkpoint events, not RNG state or observer fields.
Same interpreter only; Python's random algorithms may change across versions:
https://docs.python.org/3/library/random.html#notes-on-reproducibility
"""
from dataclasses import asdict
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import worldheart_v02_1 as wh


def snapshot(world):
    # Include all instance fields, retaining insertion order where used by
    # evolution. Exclude only the disk-write flag and checkpoint event itself.
    state = vars(world).copy()
    state.pop("_disk_writes_enabled", None)
    state["rng"] = world.rng.getstate()
    state["nodes"] = [(n.value, n.charge, n.mark, sorted(n.edges))
                      for n in world.nodes]
    state["structures"] = [(sid, asdict(s)) for sid, s in world.structures.items()]
    state["events"] = [e for e in world.events if e["kind"] != "CHECKPOINT"]
    # Independent deep snapshot, including observer dictionaries/counters.
    import copy
    return copy.deepcopy(state)



class CanonicalReplay(unittest.TestCase):
    def test_full_transition_fork_and_checkpoint(self):
        for seed in range(8):
            with self.subTest(seed=seed), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                with patch.object(wh, "SAVE_DIR", str(root / "legacy")), patch.object(
                        wh, "CANONICAL_SAVE_DIR", str(root / "canonical")):
                    direct = wh.World(seed, ordering_mode=wh.CANONICAL_ORDERING)
                    for _ in range(10):
                        direct.transition()
                    fork = direct.fork(False)
                    twin = direct.fork(False)
                    recovered = wh.World.load(direct.save(), ordering_mode=wh.CANONICAL_ORDERING)
                    direct._disk_writes_enabled = False
                    recovered._disk_writes_enabled = False
                    for candidate in (fork, twin, recovered):
                        self.assertEqual(snapshot(direct), snapshot(candidate))
                    for step in range(1, 26):
                        for world in (direct, fork, twin, recovered):
                            world.transition()
                        d, f, t, r = map(snapshot, (direct, fork, twin, recovered))
                        for label, left, right in (("fork", d, f), ("load", d, r), ("twin", f, t)):
                            self.assertTrue(left == right, (seed, step, label))
                    self.assertFalse((root / "legacy").exists())

    def test_canonical_metadata_must_match_decoded_state(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with patch.object(wh, "SAVE_DIR", str(root / "legacy")), patch.object(
                    wh, "CANONICAL_SAVE_DIR", str(root / "canonical")):
                world = wh.World(17, ordering_mode=wh.CANONICAL_ORDERING)
                path = Path(world.save())
                original = path.read_bytes()
                env = json.loads(original)
                for key in ("seed", "tick"):
                    with self.subTest(key=key):
                        bad = path.parent / (key + ".wh")
                        bad.write_text(json.dumps({**env, key: env[key] + 1}), encoding="utf-8")
                        before = bad.read_bytes()
                        with self.assertRaisesRegex(ValueError, "metadata mismatch"):
                            wh.World.load(str(bad), ordering_mode=wh.CANONICAL_ORDERING)
                        self.assertEqual(bad.read_bytes(), before)
                        self.assertEqual(path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
