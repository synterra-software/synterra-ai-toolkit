import unittest

import helpers
from dt import config, jira


def text(value):
    return {"type": "text", "text": value}


def paragraph(*content):
    return {"type": "paragraph", "content": [text(c) if isinstance(c, str) else c for c in content]}


def bullets(*items, kind="bulletList"):
    return {
        "type": kind,
        "content": [
            {"type": "listItem", "content": [paragraph(i) if isinstance(i, str) else i for i in (item if isinstance(item, list) else [item])]}
            for item in items
        ],
    }


def doc(*content):
    return {"type": "doc", "version": 1, "content": list(content)}


class AdfTest(unittest.TestCase):
    def test_list_items_stay_on_separate_lines(self):
        self.assertEqual(
            jira.adf_to_text(doc(bullets("Given A, then B", "Given C, then D"))).splitlines(),
            ["- Given A, then B", "- Given C, then D"],
        )

    def test_numbered_nested_and_multi_paragraph_lists(self):
        tree = doc(bullets(["One", "more"], ["Two", bullets("inner")], kind="orderedList"))
        self.assertEqual(
            jira.adf_to_text(tree).splitlines(), ["1. One", "  more", "2. Two", "  - inner"]
        )

    def test_other_blocks(self):
        cell = lambda kind, value: {"type": kind, "content": [paragraph(value)]}
        tree = doc(
            {"type": "heading", "attrs": {"level": 3}, "content": [text("Scope")]},
            paragraph("a", {"type": "hardBreak"}, "b ", {"type": "mention", "attrs": {"text": "@Ann", "id": "1"}}),
            {"type": "codeBlock", "content": [text("x = 1\ny = 2")]},
            {"type": "table", "content": [
                {"type": "tableRow", "content": [cell("tableHeader", "K"), cell("tableHeader", "V")]},
                {"type": "tableRow", "content": [cell("tableCell", "1"), cell("tableCell", "2")]},
            ]},
            {"type": "panel", "content": [paragraph("note")]},
            {"type": "taskList", "content": [{"type": "taskItem", "content": [text("todo")]}]},
            paragraph({"type": "inlineCard", "attrs": {"url": "https://x"}}),
        )
        self.assertEqual(jira.adf_to_text(tree).splitlines(), [
            "### Scope", "a", "b @Ann", "x = 1", "y = 2", "K | V", "1 | 2", "note", "- todo", "https://x",
        ])

    def test_link_target_is_kept(self):
        link = {"type": "text", "text": "design", "marks": [{"type": "link", "attrs": {"href": "https://figma"}}]}
        self.assertEqual(jira.adf_to_text(doc(paragraph(link))), "design (https://figma)")

    def test_crossed_out_text_is_marked(self):
        old = {"type": "text", "text": "old way", "marks": [{"type": "strong"}, {"type": "strike"}]}
        self.assertEqual(jira.adf_to_text(doc(paragraph(old, " new way"))), "~~old way~~ new way")

    def test_list_stays_a_list_next_to_an_unknown_block(self):
        unknown = {"type": "extension", "attrs": {"extensionKey": "x"}}
        for kind in ("panel", "expand", "layoutColumn"):
            tree = doc({"type": kind, "content": [bullets("Given A, then B", "Given C, then D"), unknown]})
            self.assertEqual(jira.adf_to_text(tree).splitlines(), ["- Given A, then B", "- Given C, then D"])

    def test_empty_description(self):
        self.assertEqual(jira.adf_to_text(None), "")

    def test_text_round_trip(self):
        source = "Question one\nsecond line\n\n- first\n- second\n\nhttps://github.com/o/r/pull/5 end"
        self.assertEqual(
            jira.adf_to_text(jira.text_to_adf(source)).splitlines(),
            ["Question one", "second line", "- first", "- second", "https://github.com/o/r/pull/5 end"],
        )

    def test_mention_is_a_real_node(self):
        tree = jira.text_to_adf("Hello", mention={"id": "acc-1", "name": "Ann"})
        self.assertEqual(
            tree["content"][0]["content"][0], {"type": "mention", "attrs": {"id": "acc-1", "text": "@Ann"}}
        )


class JiraTestCase(helpers.HomeTestCase):
    def setUp(self):
        super().setUp()
        self.calls = []
        self.answers = []
        self.jira = jira.Jira(config.load_project("taplo"), "me@example.com", "secret-token", send=self.send)

    def send(self, method, url, headers, body):
        self.calls.append((method, url.replace("https://synterrasoftware.atlassian.net/rest/api/3", ""), body))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def status(self, value):
        return (200, {"fields": {"status": {"id": value}}})

    def comments(self, *items, total=None, start=0):
        return (200, {
            "startAt": start,
            "total": len(items) if total is None else total,
            "comments": [
                {"id": i, "author": {"accountId": "me", "displayName": "Me"}, "body": jira.text_to_adf(body)}
                for i, body in items
            ],
        })


class ReadTest(JiraTestCase):
    def test_me(self):
        self.answers = [(200, {"accountId": "acc", "displayName": "Ann"})]
        self.assertEqual(self.jira.me(), {"id": "acc", "name": "Ann"})

    def test_issue(self):
        self.answers = [(200, {"key": "TAPLO-1", "fields": {
            "summary": "Title", "description": doc(paragraph("Body")), "updated": "2026-12-08",
            "issuetype": {"name": "Task"}, "status": {"id": "1", "name": "To do", "statusCategory": {"key": "new"}},
            "assignee": None, "reporter": {"accountId": "r", "displayName": "Rep"}, "parent": {"key": "TAPLO-9"},
        }})]
        self.assertEqual(self.jira.issue("TAPLO-1"), {
            "key": "TAPLO-1", "title": "Title", "type": "Task", "text": "Body", "updated": "2026-12-08",
            "status": "1", "status_name": "To do", "done": False, "assignee": None,
            "reporter": {"id": "r", "name": "Rep"}, "parent": "TAPLO-9",
            "url": "https://synterrasoftware.atlassian.net/browse/TAPLO-1",
        })

    def test_replies_skip_own_comments_and_older_ones(self):
        self.answers = [self.comments(
            ("10", "before"), ("11", "[deliver-ticket] q1\n\nquestion"), ("12", "[deliver-ticket]\nmore"), ("13", "answer"),
        )]
        self.assertEqual(self.jira.replies("TAPLO-1", "11"), [{"id": "13", "author": "Me", "text": "answer"}])

    def test_replies_compare_ids_as_numbers(self):
        self.answers = [self.comments(("9", "old"), ("100", "new"))]
        self.assertEqual([r["id"] for r in self.jira.replies("TAPLO-1", "99")], ["100"])

    def test_replies_read_all_pages(self):
        self.answers = [
            self.comments(("1", "a"), ("2", "b"), total=3),
            self.comments(("3", "c"), total=3, start=2),
        ]
        self.assertEqual([r["id"] for r in self.jira.replies("TAPLO-1", "0")], ["1", "2", "3"])
        self.assertIn("startAt=2", self.calls[1][1])


class WriteTest(JiraTestCase):
    def test_transition_reads_back_status(self):
        self.answers = [self.status("1"), (204, {}), self.status("10895")]
        self.jira.transition("TAPLO-1", "in_progress")
        self.assertEqual(self.calls[1], ("POST", "/issue/TAPLO-1/transitions", {"transition": {"id": "21"}}))

    def test_transition_already_there_changes_nothing(self):
        self.answers = [self.status("10930")]
        self.jira.transition("TAPLO-1", "in_review")
        self.assertEqual([c[0] for c in self.calls], ["GET"])

    def test_transition_mismatch_is_error(self):
        self.answers = [self.status("1"), (204, {}), self.status("1")]
        with self.assertRaises(jira.JiraError):
            self.jira.transition("TAPLO-1", "in_progress")

    def test_transition_with_lost_answer_is_checked(self):
        self.answers = [self.status("1"), OSError("timeout"), self.status("10895")]
        self.jira.transition("TAPLO-1", "in_progress")

    def test_unknown_transition_refused(self):
        with self.assertRaises(KeyError):
            self.jira.transition("TAPLO-1", "done")
        self.assertEqual(self.calls, [])

    def test_assign(self):
        self.answers = [(204, {})]
        self.jira.assign("TAPLO-1", "acc")
        self.assertEqual(self.calls, [("PUT", "/issue/TAPLO-1/assignee", {"accountId": "acc"})])

    def test_comment_starts_with_marker_and_mentions_reporter(self):
        self.answers = [self.comments(), (201, {"id": "55"})]
        self.assertEqual(
            self.jira.comment("TAPLO-1", "Which colour?", mention={"id": "r", "name": "Rep"}, tag="q1"), "55"
        )
        body = jira.adf_to_text(self.calls[1][2]["body"]).splitlines()
        self.assertEqual(body, ["[deliver-ticket] q1", "@Rep Which colour?"])

    def test_comment_with_a_prepared_document(self):
        self.answers = [self.comments(), (201, {"id": "55"})]
        ready = doc(bullets("a"))
        self.jira.comment("TAPLO-1", ready, tag="q1")
        self.assertEqual(jira.adf_to_text(self.calls[1][2]["body"]).splitlines(), ["[deliver-ticket] q1", "- a"])
        self.assertEqual(ready, doc(bullets("a")))

    def test_same_comment_is_not_posted_twice(self):
        self.answers = [self.comments(("54", "[deliver-ticket] q10\n\nx"), ("55", "[deliver-ticket] q1\n\nx"))]
        self.assertEqual(self.jira.comment("TAPLO-1", "x", tag="q1"), "55")
        self.assertEqual([c[0] for c in self.calls], ["GET"])


class ErrorTest(JiraTestCase):
    def test_error_hides_token(self):
        for answer in ((401, {"errorMessages": ["secret-token"]}), OSError("secret-token")):
            self.answers = [answer]
            with self.assertRaises(jira.JiraError) as caught:
                self.jira.me()
            self.assertNotIn("secret-token", str(caught.exception))

    def test_unexpected_body_is_jira_error(self):
        self.answers = [(200, {})]
        with self.assertRaises(jira.JiraError):
            self.jira.me()


if __name__ == "__main__":
    unittest.main()
