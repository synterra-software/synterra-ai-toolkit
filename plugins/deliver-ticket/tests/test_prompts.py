import json
import re
import unittest

import helpers
from dt import config, flow, roles, skills

AGENTS = helpers.PLUGIN / "agents"
SKILL = helpers.PLUGIN / "skills" / "deliver-ticket" / "SKILL.md"
COMMAND = re.compile(r"dt\.py ([a-z][a-z-]*)")


def frontmatter(path):
    match = re.match(r"---\n(.*?)\n---\n", path.read_text(encoding="utf-8"), re.DOTALL)
    return dict(line.split(": ", 1) for line in match.group(1).splitlines())


def cli_commands():
    source = (helpers.PLUGIN / "scripts" / "dt.py").read_text(encoding="utf-8")
    table = source[source.index("COMMANDS = {"):source.index("\n}\n")]
    return set(re.findall(r'^    "([a-z-]+)":', table, re.MULTILINE)) | {"preflight"}


class PromptsTest(unittest.TestCase):
    def test_agents_frontmatter(self):
        self.assertEqual({p.stem for p in AGENTS.glob("*.md")}, set(roles.ROLES))
        for role in roles.ROLES:
            head = frontmatter(AGENTS / (role + ".md"))
            self.assertEqual((head["name"], head["model"], head["effort"]), (role, "opus", "xhigh"))
            tools = {t.strip() for t in head["tools"].split(",")}
            self.assertEqual({"Edit", "Write"} & tools, set() if role in ("verifier", "reviewer") else {"Edit", "Write"})
            self.assertNotIn("Agent", tools)

    def test_claude_never_starts_it_itself(self):
        self.assertEqual(frontmatter(SKILL)["disable-model-invocation"], "true")
        for role in roles.ROLES:
            self.assertIn("Never start it yourself", frontmatter(AGENTS / (role + ".md"))["description"])

    def test_agents_load_the_skills_they_are_given(self):
        for role in roles.ROLES:
            self.assertIn("Skill", [t.strip() for t in frontmatter(AGENTS / (role + ".md"))["tools"].split(",")])
            self.assertRegex((AGENTS / (role + ".md")).read_text(encoding="utf-8"), r"Load\s+those\s+skills\s+first", role)

    def test_orchestrator_loads_its_skills(self):
        text = SKILL.read_text(encoding="utf-8")
        for name in (skills.PULL_REQUEST, skills.TEST_PLAN):
            self.assertIn("Load `{}`".format(skills.full(name)), text)
        self.assertIn(flow.TEST_PLAN_FILE, text)

    def test_review_includes_code_review(self):
        self.assertIn('`skill: "code-review"`', SKILL.read_text(encoding="utf-8"))
        text = (AGENTS / "reviewer.md").read_text(encoding="utf-8")
        self.assertIn("`code_review`", text)
        self.assertIn("`{}`".format(skills.full(skills.REVIEW)), text)

    def test_agents_do_not_run_the_orchestrator_commands(self):
        for role in roles.ROLES:
            self.assertEqual(COMMAND.findall((AGENTS / (role + ".md")).read_text(encoding="utf-8")), [])

    def test_skill_uses_only_real_commands(self):
        used = set(COMMAND.findall(SKILL.read_text(encoding="utf-8")))
        self.assertTrue(used)
        self.assertEqual(used - cli_commands(), set())

    def test_skill_explains_every_command_the_orchestrator_needs(self):
        used = set(COMMAND.findall(SKILL.read_text(encoding="utf-8")))
        self.assertEqual(cli_commands() - used, {"allow-more-fixes"})

    def test_answers_say_which_repository_they_are_about(self):
        for role in ("test-author", "verifier"):
            text = (AGENTS / (role + ".md")).read_text(encoding="utf-8")
            example = json.loads(re.search(r"```json\n(.*?)\n```", text, re.DOTALL).group(1))
            self.assertIn("repo", example[0], role)

    def test_example_plan_is_valid(self):
        text = SKILL.read_text(encoding="utf-8")
        example = json.loads(re.search(r"```json\n(\{\"type\".*?)\n```", text, re.DOTALL).group(1))
        flow._check_plan(config.load_project("taplo"), example)
        self.assertGreater(len(example["repos"]), 1)

    def test_skill_names_every_role(self):
        text = SKILL.read_text(encoding="utf-8")
        for role in roles.ROLES:
            self.assertIn("deliver-ticket:" + role, text)

    def test_skill_frontmatter(self):
        head = frontmatter(SKILL)
        self.assertEqual((head["name"], head["disable-model-invocation"]), ("deliver-ticket", "true"))

    def test_skill_gives_the_session(self):
        self.assertIn("${CLAUDE_SESSION_ID}", SKILL.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
