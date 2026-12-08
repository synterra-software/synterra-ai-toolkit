import json
import os
import unittest

import helpers
from dt import config, skills, state

T = "TAPLO-1"
ALL = helpers.SKILLS


class InstalledTest(helpers.HomeTestCase):
    def setUp(self):
        super().setUp()
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.home / "claude")
        self.project = config.load_project("taplo")

    def absent(self):
        return set(skills.absent(self.project))

    def test_everything_is_installed(self):
        helpers.install_skills()
        self.assertEqual(self.absent(), set())

    def test_nothing_is_installed(self):
        self.assertEqual(self.absent(), ALL)

    def test_old_version(self):
        helpers.install_skills(ALL - {"electron-engineering"})
        self.assertEqual(self.absent(), {"electron-engineering"})

    def test_turned_off(self):
        helpers.install_skills()
        (self.home / "claude" / "settings.json").write_text(json.dumps({"enabledPlugins": {"synterra-dev@m": False}}))
        self.assertEqual(self.absent(), ALL)

    def test_installed_only_for_another_project(self):
        helpers.install_skills(scope="project")
        self.assertEqual(self.absent(), ALL)

    def test_unreadable_files(self):
        helpers.install_skills()
        for name in ("settings.json", "plugins/installed_plugins.json"):
            (self.home / "claude" / name).write_text("{")
        self.assertEqual(self.absent(), ALL)


class NeededTest(unittest.TestCase):
    def setUp(self):
        self.project = config.load_project("taplo")

    def test_engineering_skills_of_the_repository(self):
        for role in ("test-author", "implementer", "verifier"):
            self.assertEqual(skills.for_role(self.project, role, "taplo-desktop"), [
                "synterra-dev:software-engineering", "synterra-dev:frontend-engineering",
                "synterra-dev:react-engineering", "synterra-dev:electron-engineering",
            ])
        self.assertIn("synterra-dev:nestjs-engineering", skills.for_role(self.project, "implementer", "taplo-backend"))

    def test_reviewer_also_reviews_by_the_skill(self):
        self.assertEqual(skills.for_role(self.project, "reviewer", "taplo-desktop")[-1], "synterra-dev:pr-review")


class CodeReviewTest(helpers.HomeTestCase):
    def call(self, **box):
        st = state.new("taplo", T, "Title", "u", "s1", "me")
        st["repos"] = {"taplo-desktop": dict({"worktree": "/w", "base_sha": "aaa", "head_sha": "bbb"}, **box)}
        return skills.code_review(st, "taplo-desktop")

    def test_reviews_exactly_the_commits_of_the_ticket(self):
        self.assertEqual(self.call()["args"], "xhigh git -C /w diff aaa..bbb")
        self.assertEqual(self.call(worktree="/my w")["args"], "xhigh git -C '/my w' diff aaa..bbb")

    def test_report_belongs_to_one_commit(self):
        self.assertEqual(self.call()["report"], str(config.ticket_dir("taplo", T) / "code-review" / "taplo-desktop-bbb.md"))
        self.assertNotEqual(self.call()["mark"], self.call(head_sha="ccc")["mark"])


class LoadedTest(helpers.HomeTestCase):
    def setUp(self):
        super().setUp()
        self.st = state.new("taplo", T, "Title", "u", "s1", "me")
        state.save(self.st)

    def test_every_agent_has_its_own_list(self):
        skills.remember(self.st, "", "synterra-dev:pr-description")
        skills.remember(self.st, "a1", "/react-engineering")
        self.assertEqual(skills.loaded(self.st), {"synterra-dev:pr-description"})
        self.assertEqual(skills.loaded(self.st, "a1"), {"synterra-dev:react-engineering"})
        self.assertEqual(skills.loaded(self.st, "a2"), set())

    def test_same_name_of_another_plugin_does_not_count(self):
        skills.remember(self.st, "", "pr-description:pr-description")
        self.assertNotIn("synterra-dev:pr-description", skills.loaded(self.st))

    def test_strange_names_cannot_forge_a_record(self):
        skills.remember(self.st, "a1", "x\na2 synterra-dev:pr-review")
        self.assertEqual(skills.loaded(self.st, "a2"), set())


if __name__ == "__main__":
    unittest.main()
