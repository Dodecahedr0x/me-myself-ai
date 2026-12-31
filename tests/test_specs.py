"""Every feature has a specification, and each one keeps the format in docs/writing-specs.md."""

from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import check_specs

GOOD = """# Example

**Status** — Implemented. Covers [US-01](../user-stories.md).

## Purpose

The app sends one reply.

```mermaid
flowchart LR
    A --> B
```

## Acceptance criteria

1. The app sends the reply one time.
"""


class SpecRules(unittest.TestCase):
    def problems(self, text):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "docs" / "specs" / "example.md"
            path.parent.mkdir(parents=True)
            (path.parents[1] / "user-stories.md").write_text("# User stories\n")
            path.write_text(text)
            return [message for _, message in check_specs.check_file(path)]

    def assertProblem(self, text, expected):
        found = self.problems(text)
        self.assertTrue(any(expected in p for p in found), f"{expected!r} not in {found}")

    def test_a_correct_spec_has_no_problems(self):
        self.assertEqual(self.problems(GOOD), [])

    def test_required_parts(self):
        self.assertProblem(GOOD.replace("```mermaid", "```text"), "Mermaid")
        self.assertProblem(GOOD.replace("**Status**", "Status"), "Status")
        self.assertProblem(GOOD.replace("## Acceptance criteria", "## Other"), "Acceptance criteria")
        self.assertProblem(GOOD.replace("US-01", "a story"), "user story")

    def test_long_sentence(self):
        self.assertProblem(GOOD + "\n" + " ".join(["word"] * 26) + ".\n", "26 words")
        self.assertEqual(self.problems(GOOD + "\n" + " ".join(["word"] * 25) + ".\n"), [])

    def test_code_span_and_link_target_count_as_one_word(self):
        self.assertEqual(self.problems(GOOD + "\n" + " ".join(["word"] * 24) + " `a b c d e`.\n"), [])

    def test_table_cells_and_list_items_are_checked(self):
        self.assertProblem(GOOD + "\n| A | " + " ".join(["word"] * 26) + " |\n| --- | --- |\n", "26 words")
        self.assertProblem(GOOD + "\n- " + " ".join(["word"] * 26) + "\n", "26 words")

    def test_long_paragraph(self):
        self.assertProblem(GOOD + "\n" + "The app stops. " * 7 + "\n", "7 sentences")

    def test_punctuation_and_words(self):
        self.assertProblem(GOOD + "\nThe app stops; it starts.\n", "semicolon")
        self.assertProblem(GOOD + "\nThe app doesn't stop.\n", "contraction")
        self.assertProblem(GOOD + "\nThe app should stop.\n", "“should”")
        self.assertEqual(self.problems(GOOD + "\nThe value is `should; don't`.\n"), [])

    def test_quoted_interface_text_is_exempt(self):
        self.assertEqual(self.problems(GOOD + "\nThe row shows “This should stop; it doesn't”.\n"), [])

    def test_broken_links(self):
        self.assertProblem(GOOD + "\n[Other](missing.md)\n", "missing.md")
        self.assertProblem(GOOD + "\n[Other](#nowhere)\n", "#nowhere")
        self.assertEqual(self.problems(GOOD + "\n[Purpose](#purpose)\n"), [])


class Repository(unittest.TestCase):
    def test_specs_are_correct(self):
        self.assertEqual([f"{p.relative_to(ROOT)}:{line}: {m}" for p, line, m in check_specs.check_repository(ROOT)], [])


if __name__ == "__main__":
    unittest.main()
