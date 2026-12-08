import json
import os
import unittest

import helpers
from dt import discord, secrets, state

WEBHOOK = "https://discord.com/api/webhooks/111/very-secret"


class DiscordTestCase(helpers.HomeTestCase):
    def setUp(self):
        super().setUp()
        os.environ["DISCORD_WEBHOOK_URL"] = WEBHOOK
        self.calls = []
        self.slept = []
        self.st = state.new("taplo", "TAPLO-1", "Close button", "https://jira/TAPLO-1", "s", "octocat")
        self.st["stage"] = "verify"
        self.st["updated"] = 1765200000
        self.st["repos"] = {"taplo-desktop": {}}

    def send(self, answers):
        answers = list(answers)

        def fake(method, url, body):
            self.calls.append((method, url, body))
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        return fake

    def notify(self, answers, event=None, detail=""):
        discord.notify(self.st, event, detail, send=self.send(answers), sleep=self.slept.append)


class NotifyTest(DiscordTestCase):
    def test_first_notify_posts_and_stores_id(self):
        self.notify([(200, {"id": "42"}, {})])
        self.assertEqual(self.calls[0][:2], ("POST", WEBHOOK + "?wait=true"))
        self.assertEqual(self.st["discord"], {"message_id": "42", "error": None})

    def test_next_notify_edits_same_message(self):
        self.st["discord"]["message_id"] = "42"
        self.notify([(200, {"id": "42"}, {})])
        self.assertEqual(self.calls[0][:2], ("PATCH", WEBHOOK + "/messages/42"))

    def test_event_edits_status_and_posts_new(self):
        self.st["discord"]["message_id"] = "42"
        self.notify([(200, {"id": "42"}, {}), (200, {"id": "43"}, {})], "ready")
        self.assertEqual([c[0] for c in self.calls], ["PATCH", "POST"])
        self.assertEqual(self.st["discord"]["message_id"], "42")

    def test_event_is_sent_even_if_status_edit_fails(self):
        self.st["discord"]["message_id"] = "42"
        self.notify([(500, {}, {})] * 3 + [(200, {"id": "43"}, {})], "question")
        self.assertEqual([c[0] for c in self.calls], ["PATCH"] * 3 + ["POST"])
        self.assertIn("500", self.st["discord"]["error"])

    def test_deleted_message_is_recreated(self):
        self.st["discord"]["message_id"] = "42"
        self.notify([(404, {}, {}), (200, {"id": "50"}, {})])
        self.assertEqual([c[0] for c in self.calls], ["PATCH", "POST"])
        self.assertEqual(self.st["discord"]["message_id"], "50")

    def test_429_waits_retry_after_max_three(self):
        self.notify([(429, {"retry_after": 1.5}, {})] * 3)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.slept, [1.5, 1.5])
        self.assertIn("429", self.st["discord"]["error"])

    def test_retry_after_can_succeed(self):
        self.notify([(429, {}, {"Retry-After": "2"}), (200, {"id": "7"}, {})])
        self.assertEqual(self.slept, [2.0])
        self.assertEqual(self.st["discord"], {"message_id": "7", "error": None})

    def test_long_retry_after_does_not_hold_the_ticket(self):
        self.notify([(429, {"retry_after": 3600}, {})])
        self.assertEqual(self.slept, [])
        self.assertIn("429", self.st["discord"]["error"])

    def test_invalid_webhook_stops_trying(self):
        self.notify([(401, {}, {})])
        self.notify([])
        self.assertEqual(len(self.calls), 1)

    def test_deleted_webhook_stops_trying(self):
        self.st["discord"]["message_id"] = "42"
        self.notify([(404, {}, {}), (404, {}, {})])
        self.notify([])
        self.assertEqual(len(self.calls), 2)

    def test_temporary_error_is_retried_and_later_cleared(self):
        self.notify([(500, {}, {})] * 3)
        self.assertIn("500", self.st["discord"]["error"])
        self.notify([(200, {"id": "8"}, {})])
        self.assertEqual(self.st["discord"], {"message_id": "8", "error": None})

    def test_timeout_never_raises(self):
        self.notify([OSError("timed out")] * 3)
        self.assertTrue(self.st["discord"]["error"])

    def test_unexpected_answer_never_raises(self):
        self.notify([(200, {}, {})])
        self.assertTrue(self.st["discord"]["error"])

    def test_no_webhook_is_reported(self):
        del os.environ["DISCORD_WEBHOOK_URL"]
        os.environ["PATH"] = str(self.home)
        self.notify([])
        self.assertIn("webhook", self.st["discord"]["error"])

    def test_title_cannot_mention_or_overflow(self):
        self.st["title"] = "@everyone " + "x" * 3000
        self.notify([(200, {"id": "1"}, {}), (200, {"id": "2"}, {})], "question", "y" * 3000)
        for _, _, body in self.calls:
            self.assertEqual(body["allowed_mentions"], {"parse": []})
            self.assertLessEqual(len(body["content"]), 2000)

    def test_webhook_never_in_error(self):
        self.notify([OSError("cannot reach " + WEBHOOK)] * 3)
        self.assertNotIn("very-secret", json.dumps(self.st))


class TextTest(DiscordTestCase):
    def test_status_text(self):
        lines = discord.status_text(self.st).splitlines()
        self.assertEqual(lines[0], "TAPLO-1 · Close button")
        self.assertEqual(lines[1], "✅ Тести   ✅ Код   ⏳ Перевірка   ▫️ Рев'ю   ▫️ CI")
        self.assertEqual(lines[2], "desktop · виправлень: 0 з 3 · оновлено <t:1765200000:R> · octocat")
        self.assertEqual(lines[3], "<https://jira/TAPLO-1>")

    def test_stopped_ticket_shows_where_it_stopped(self):
        state.finish(self.st, "blocked")
        self.assertEqual(
            discord.status_text(self.st).splitlines()[1], "✅ Тести   ✅ Код   🛑 Перевірка   ▫️ Рев'ю   ▫️ CI"
        )

    def test_waiting_ticket_shows_question(self):
        state.finish(self.st, "needs_clarification")
        self.assertIn("❓ Перевірка", discord.status_text(self.st))

    def test_ready_ticket_is_all_done(self):
        self.st["stage"] = "ready"
        self.assertEqual(
            discord.status_text(self.st).splitlines()[1], "✅ Тести   ✅ Код   ✅ Перевірка   ✅ Рев'ю   ✅ CI"
        )

    def test_draft_pr_stage_waits_for_ci(self):
        self.st["stage"] = "draft_pr"
        self.assertIn("✅ Рев'ю   ⏳ CI", discord.status_text(self.st))

    def test_markdown_in_title_is_plain_text(self):
        self.st["title"] = "Fix `x` **bold**\nsecond [a](http://evil)"
        first = discord.status_text(self.st).splitlines()[0]
        self.assertEqual(first, "TAPLO-1 · Fix \\`x\\` \\*\\*bold\\*\\* second \\[a\\](http://evil)")

    def test_event_texts(self):
        self.st["repos"]["taplo-desktop"]["pr"] = {"number": 5, "url": "https://github.com/o/r/pull/5"}
        expected = {
            "question": "❓ TAPLO-1: потрібна відповідь",
            "pause_limit": "⏸ TAPLO-1: пауза, вичерпано ліміт Claude",
            "pause_permission": "⏸ TAPLO-1: Claude чекає на дозвіл у терміналі",
            "pause_error": "⏸ TAPLO-1: пауза, помилка Claude",
            "blocked": "🛑 TAPLO-1: зупинено",
            "cancelled": "🛑 TAPLO-1: скасовано",
            "ready": "🎉 TAPLO-1: PR готовий до рев'ю",
        }
        for event, first in expected.items():
            self.assertEqual(discord.event_text(self.st, event).splitlines()[0], first)
        self.assertEqual(
            discord.event_text(self.st, "ready").splitlines()[1:],
            ["<https://github.com/o/r/pull/5>", "<https://jira/TAPLO-1>"],
        )
        self.assertEqual(
            discord.event_text(self.st, "blocked", "CI недоступний").splitlines()[1:],
            ["CI недоступний", "<https://github.com/o/r/pull/5>", "<https://jira/TAPLO-1>"],
        )


class SecretsTest(helpers.HomeTestCase):
    def fake_security(self, script):
        tool = self.home / "security"
        tool.write_text("#!/bin/sh\n" + script)
        tool.chmod(0o755)
        os.environ["PATH"] = "{}:/usr/bin:/bin".format(self.home)
        for name in ("DISCORD_WEBHOOK_URL", "JIRA_EMAIL", "JIRA_API_TOKEN"):
            os.environ.pop(name, None)

    def test_environment_wins(self):
        self.fake_security("echo from-keychain")
        os.environ.update(DISCORD_WEBHOOK_URL=WEBHOOK, JIRA_EMAIL="a@b", JIRA_API_TOKEN="t")
        self.assertEqual(secrets.discord_webhook(), WEBHOOK)
        self.assertEqual(secrets.jira_credentials(), ("a@b", "t"))

    def test_keychain(self):
        self.fake_security(
            'case "$*" in\n'
            '*-w*deliver-ticket-discord*|*deliver-ticket-discord*-w*) echo "https://hook";;\n'
            '*jira-api-token*-w*|*-w*jira-api-token*) echo token;;\n'
            '*jira-api-token*) echo \'    "acct"<blob>="me@example.com"\';;\n'
            "esac\n"
        )
        self.assertEqual(secrets.discord_webhook(), "https://hook")
        self.assertEqual(secrets.jira_credentials(), ("me@example.com", "token"))

    def test_nothing_saved(self):
        self.fake_security("exit 44")
        self.assertIsNone(secrets.discord_webhook())
        self.assertIsNone(secrets.jira_credentials())


if __name__ == "__main__":
    unittest.main()
