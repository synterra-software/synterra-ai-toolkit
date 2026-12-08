import json
import unittest

import helpers  # noqa: F401  (import path)
from dt import jira, markdown


def blocks(text):
    return markdown.to_adf(text)["content"]


def one(text):
    found = blocks(text)
    assert len(found) == 1, found
    return found[0]


def inline(text):
    """[(text, {marks})], with "\\n" for a line break."""
    return [
        ("\n", set()) if node["type"] == "hardBreak"
        else (node["text"], {m["attrs"]["href"] if m["type"] == "link" else m["type"] for m in node.get("marks", [])})
        for node in one(text)["content"]
    ]


class InlineTest(unittest.TestCase):
    def test_bold_code_and_links(self):
        self.assertEqual(inline("Click **Manage `x`** or [the PR](https://x.com/a_(b)), then `a|b`"), [
            ("Click ", set()), ("Manage ", {"strong"}), ("x", {"code"}), (" or ", set()),
            ("the PR", {"https://x.com/a_(b)"}), (", then ", set()), ("a|b", {"code"}),
        ])

    def test_plain_address_is_a_link_without_the_full_stop(self):
        self.assertEqual(inline("See https://x.com/1."), [
            ("See ", set()), ("https://x.com/1", {"https://x.com/1"}), (".", set()),
        ])

    def test_link_named_by_its_address(self):
        self.assertEqual(inline("[https://x.com/1](https://x.com/1)"), [("https://x.com/1", {"https://x.com/1"})])

    def test_picture_is_a_link(self):
        self.assertEqual(inline("![Before](https://x.com/1.png)"), [("Before", {"https://x.com/1.png"})])
        self.assertEqual(inline("![](https://x.com/1.png)"), [("https://x.com/1.png", {"https://x.com/1.png"})])

    def test_only_web_links(self):
        self.assertEqual(inline("[x](javascript:alert)"), [("[x](javascript:alert)", set())])

    def test_identifiers_and_lonely_signs_stay(self):
        self.assertEqual(inline("a_b_c 2 * 3 ** 4 `x"), [("a_b_c 2 * 3 ** 4 `x", set())])

    def test_escaped_signs(self):
        self.assertEqual(inline(r"\*\*x\*\*"), [("**x**", set())])

    def test_lines_of_a_paragraph_stay_lines(self):
        self.assertEqual(inline("Date: 1\nAuthor: 2"), [("Date: 1", set()), ("\n", set()), ("Author: 2", set())])


class BlockTest(unittest.TestCase):
    def test_headings_and_rule(self):
        self.assertEqual(
            [(b["type"], (b.get("attrs") or {}).get("level")) for b in blocks("# A\ntext\n### B\n\n---\n")],
            [("heading", 1), ("paragraph", None), ("heading", 3), ("rule", None)],
        )

    def test_nested_lists(self):
        tree = one("1. One\n   - inner\n   - second\n2. Two")
        self.assertEqual((tree["type"], tree["attrs"]), ("orderedList", {"order": 1}))
        self.assertEqual([b["type"] for b in tree["content"][0]["content"]], ["paragraph", "bulletList"])
        self.assertEqual(jira.adf_to_text({"content": [tree]}).splitlines(), ["1. One", "  - inner", "  - second", "2. Two"])

    def test_numbers_go_on_after_a_gap(self):
        self.assertEqual([b["attrs"]["order"] for b in blocks("1. a\n\n2. b")], [1, 2])

    def test_wrapped_item_and_checkbox(self):
        self.assertEqual(jira.adf_to_text({"content": blocks("- [ ] first\n  goes on\n- [x] second")}).splitlines(), ["- first goes on", "- second"])

    def test_item_that_starts_deeper(self):
        self.assertEqual(jira.adf_to_text({"content": blocks("    - a\n- b\n  text")}).splitlines(), ["- a", "- b text"])

    def test_code(self):
        tree = one("```js\n# no heading\n- no list\n```")
        self.assertEqual((tree["type"], tree["content"][0]["text"]), ("codeBlock", "# no heading\n- no list"))
        self.assertEqual(blocks("```\n```\nx")[0], {"type": "codeBlock"})

    def test_code_that_is_not_closed(self):
        self.assertEqual(one("```\nx")["content"][0]["text"], "x")

    def test_table(self):
        tree = one("| ID | Steps |\n|:---|---|\n| TC-01 | 1. Open **X**<br>2. Type `a\\|b` |\n| TC-02 |\n| TC-03 | a | b |")
        self.assertEqual(tree["type"], "table")
        kinds = [[cell["type"] for cell in row["content"]] for row in tree["content"]]
        self.assertEqual(kinds, [["tableHeader"] * 2] + [["tableCell"] * 2] * 3)
        steps = tree["content"][1]["content"][1]["content"][0]["content"]
        self.assertEqual([n.get("text", "\n") for n in steps], ["1. Open ", "X", "\n", "2. Type ", "a|b"])
        empty = tree["content"][2]["content"][1]["content"][0]
        self.assertEqual(empty, {"type": "paragraph", "content": []})
        self.assertEqual(tree["content"][3]["content"][1]["content"][0]["content"][0]["text"], "a | b")

    def test_text_next_to_a_table(self):
        self.assertEqual([b["type"] for b in blocks("Before\n| A |\n|---|\n| 1 |\nAfter")], ["paragraph", "table", "paragraph"])

    def test_pipe_without_a_table(self):
        self.assertEqual([b["type"] for b in blocks("| not a table")], ["paragraph"])

    def test_every_text_is_kept_and_never_empty(self):
        tree = markdown.to_adf("# \n\n**\n\n- x\n\n>\n\n| A | |\n|---|---|\n| | |\n\n[]( ) ****")

        def check(node):
            if node["type"] == "text":
                self.assertTrue(node["text"])
            for child in node.get("content", []):
                check(child)

        check(tree)
        json.dumps(tree)


if __name__ == "__main__":
    unittest.main()
