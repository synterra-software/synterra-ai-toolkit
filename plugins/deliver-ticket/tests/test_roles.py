import unittest

import helpers
from dt import config, roles

GLOBS = ["src/**/*.test.tsx", "test/**"]


class RolesTest(unittest.TestCase):
    def test_role_paths(self):
        self.assertTrue(roles.may_write("test-author", "src/a/b.test.tsx", GLOBS))
        self.assertFalse(roles.may_write("test-author", "src/a/b.tsx", GLOBS))
        self.assertTrue(roles.may_write("implementer", "src/a/b.tsx", GLOBS))
        self.assertFalse(roles.may_write("implementer", "test/x.ts", GLOBS))
        for role in ("verifier", "reviewer", "Explore", ""):
            self.assertFalse(roles.may_write(role, "src/a.ts", GLOBS))

    def test_glob_matches_file_directly_under_prefix(self):
        self.assertTrue(roles.is_test("src/x.test.tsx", GLOBS))
        self.assertTrue(roles.is_test("test/deep/er/x.ts", GLOBS))

    def test_glob_is_anchored(self):
        for path in ("lib/src/x.test.tsx", "src/x.test.tsx.bak", "src/xtest.tsx", "test", "latest/x.ts"):
            self.assertFalse(roles.is_test(path, GLOBS), path)

    def test_single_star_stays_in_one_folder(self):
        self.assertTrue(roles.is_test("a/x.ts", ["a/*.ts"]))
        self.assertFalse(roles.is_test("a/b/x.ts", ["a/*.ts"]))

    def test_violations_ignore_files_changed_by_earlier_role(self):
        before = {":head": "1", "src/a.test.tsx": "t1"}
        after = {":head": "1", "src/a.test.tsx": "t1", "src/a.tsx": "c1"}
        self.assertEqual(roles.violations("implementer", before, after, GLOBS), [])

    def test_violations_see_changed_removed_and_new_files(self):
        before = {":head": "1", "src/a.test.tsx": "t1", "src/b.test.tsx": "t1"}
        after = {":head": "1", "src/a.test.tsx": "t2", "src/c.test.tsx": "t1"}
        self.assertEqual(
            roles.violations("implementer", before, after, GLOBS),
            ["src/a.test.tsx", "src/b.test.tsx", "src/c.test.tsx"],
        )

    def test_reviewer_changes_nothing(self):
        self.assertEqual(roles.violations("reviewer", {":head": "1"}, {":head": "1", "x": "1"}, GLOBS), ["x"])

    def test_commit_inside_a_role_is_a_violation(self):
        found = roles.violations("implementer", {":head": "1"}, {":head": "2"}, GLOBS)
        self.assertEqual(len(found), 1)
        self.assertIn("коміт", found[0])

    def test_every_taplo_repo_has_test_globs(self):
        for repo in config.load_project("taplo")["repos"].values():
            self.assertTrue(roles.is_test("src/a.test.ts", repo["tests"]) or roles.is_test("src/a.spec.ts", repo["tests"]))


if __name__ == "__main__":
    unittest.main()
