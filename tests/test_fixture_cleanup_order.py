"""Exercise the actual fixture cleanup ordering without requiring Windows.

A synthetic sharing violation is raised if cleanup runs before cwd restoration.
The real temporary directory is always removed by the outer finally block.
"""
import os
import tempfile
import unittest
from unittest import mock

import test_fossil_preservation as fossils
import test_fossil_complete_publication as publication
import test_named_snapshot_preservation as named


class FixtureCleanupOrderTests(unittest.TestCase):
    def test_cleanup_order_on_success_skip_and_failure(self):
        for fixture in (
            fossils.FossilPreservationTests,
            publication.CompleteFossilPublicationTests,
            named.NamedSnapshotSafetyTests,
        ):
            for outcome in ("pass", "skip", "fail", "setup_skip", "setup_fail"):
                with self.subTest(fixture=fixture.__name__, outcome=outcome):
                    original_cwd = os.getcwd()
                    real_directory = tempfile.TemporaryDirectory
                    allocated = []
                    cleanup_cwds = []

                    def allocate(*args, **kwargs):
                        directory = real_directory(*args, **kwargs)
                        cleanup = directory.cleanup
                        allocated.append((directory, cleanup))

                        def checked_cleanup():
                            cleanup_cwds.append(os.getcwd())
                            if os.getcwd() != original_cwd:
                                raise PermissionError("synthetic cwd sharing violation")
                            cleanup()

                        directory.cleanup = checked_cleanup
                        return directory

                    def setup(case):
                        fixture.setUp(case)
                        if outcome == "setup_skip":
                            case.skipTest("synthetic setup skip")
                        if outcome == "setup_fail":
                            raise RuntimeError("synthetic setup failure")

                    def body(case):
                        if outcome == "skip":
                            case.skipTest("synthetic body skip")
                        if outcome == "fail":
                            case.fail("synthetic body failure")

                    probe = type("CleanupProbe", (fixture,), {
                        "setUp": setup, "runTest": body,
                    })("runTest")
                    result = unittest.TestResult()
                    try:
                        with mock.patch.object(tempfile, "TemporaryDirectory", side_effect=allocate):
                            probe.run(result)
                        self.assertEqual(os.getcwd(), original_cwd)
                        self.assertEqual(cleanup_cwds, [original_cwd])
                        self.assertEqual(len(allocated), 1)
                        self.assertFalse(os.path.exists(allocated[0][0].name))
                        self.assertEqual(len(result.errors), int(outcome == "setup_fail"))
                        self.assertEqual(len(result.failures), int(outcome == "fail"))
                        self.assertEqual(len(result.skipped), int(outcome in ("skip", "setup_skip")))
                        self.assertEqual(result.wasSuccessful(), outcome in ("pass", "skip", "setup_skip"))
                    finally:
                        os.chdir(original_cwd)
                        for _, cleanup in allocated:
                            cleanup()


if __name__ == "__main__":
    unittest.main()
