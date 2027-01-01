"""README.md and its translations stay in step.

README.md is the source; README.zh.md, README.ja.md and README.ko.md translate it. A
translation keeps what is not prose: the headings and their levels, the badges, the tables,
the code blocks (line for line; only a shell comment, the labels of a diagram and the
descriptions in the tree of autopilot's directories are translated), and per section the code spans, the link targets and the number of list items. The checks here
fail when one of the four files drifts from that.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "README.md"
LANGUAGES = {"README.md": "English", "README.zh.md": "简体中文", "README.ja.md": "日本語", "README.ko.md": "한국어"}
TREE = "~/.local/state/autopilot/"
TAGLINE = "**Turn user intent into deliverable outcomes without a human in the loop**"
LINK = re.compile(r"\]\(([^)\s]+)\)")
SPAN = re.compile(r"`([^`]+)`")
ITEM = re.compile(r"\s*(?:- |\d+\. )")


def without_comment(line):
    """A shell line without its trailing comment.

    A # inside quotes or inside a word is not a comment, and a character after a backslash
    is taken literally (not inside single quotes, where a backslash is itself literal), so
    an escaped quote does not end a double-quoted string.
    """
    quote, escaped, boundary = None, False, True
    for index, character in enumerate(line):
        if character == "#" and boundary and not quote and not escaped:
            return line[:index].rstrip()
        boundary = character.isspace() and not quote and not escaped
        if escaped:
            escaped = False
        elif character == "\\" and quote != "'":
            escaped = True
        elif quote:
            quote = None if character == quote else quote
        elif character in "'\"":
            quote = character
    return line


def code_of(language, lines):
    """The lines of a code block without what a translation may change.

    A line is compared in full, with three exceptions, each named: the quoted labels of a
    Mermaid diagram, the trailing comment of a shell line, and the descriptions in the tree
    of autopilot's directories (the block that starts with TREE), where the path is kept.
    """
    if language == "mermaid":
        return tuple(re.sub(r'"[^"]*"', '""', line) for line in lines)
    if language == "sh":
        return tuple(without_comment(line) for line in lines)
    if lines[:1] == [TREE]:
        return tuple(re.match(r"\s*\S*", line).group() for line in lines)
    return tuple(lines)


def outline(markdown):
    """What a translation has to keep, in document order.

    ("heading", level), ("badge", line), ("row", cells) and ("code", language, lines), and
    after each section ("section", code spans, link targets, anchors, list items). Links to
    the language versions themselves are left out: every file omits its own.
    """
    items, block = [], None
    spans, targets, anchors, entries = set(), [], 0, 0

    def close():
        items.append(("section", tuple(sorted(spans)), tuple(sorted(targets)), anchors, entries))

    for line in markdown.splitlines():
        fence = line.strip().startswith("```")
        if block is not None:
            if fence:
                items.append(("code", block[0], code_of(block[0], block[1:])))
                block = None
            else:
                block.append(line)
            continue
        if fence:
            block = [line.strip()[3:]]
            continue
        if re.match(r"#+ ", line):
            close()
            spans, targets, anchors, entries = set(), [], 0, 0
            items.append(("heading", len(line.split()[0])))
        elif line.startswith("[!["):
            items.append(("badge", line))
        elif line.startswith("|"):
            items.append(("row", line.count("|") - 1))
        elif ITEM.match(line):
            entries += 1
        spans.update(SPAN.findall(line))
        for target in LINK.findall(line):
            if target.startswith("#"):
                anchors += 1
            elif target not in LANGUAGES:
                targets.append(target)
    close()
    return items


def slugs(markdown):
    """The anchors GitHub derives from the headings outside code blocks."""
    found, fenced = set(), False
    for line in markdown.splitlines():
        if line.strip().startswith("```"):
            fenced = not fenced
        elif not fenced and re.match(r"#+ ", line):
            title = re.sub(r"[^\w\- ]", "", line.lstrip("#").strip().lower())
            found.add(title.replace(" ", "-"))
    return found


def links(markdown):
    """Every link target outside code blocks."""
    found, fenced = [], False
    for line in markdown.splitlines():
        if line.strip().startswith("```"):
            fenced = not fenced
        elif not fenced:
            found.extend(LINK.findall(line))
    return found


def switcher(name):
    """The line that links the language versions; the file's own language is not a link."""
    return " · ".join(label if document == name else "[%s](%s)" % (label, document)
                      for document, label in LANGUAGES.items())


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


SAMPLE = """# Title

[![CI](https://example.org/badge.svg)](https://example.org/ci)

Run `tool start` first, see [the guide](docs/guide.md) and [below](#usage).

## Usage

- one
- two

| Question | Answer |
|---|---|
| Which? | `--all` |

```sh
tool start --all     # starts everything
```

```mermaid
flowchart LR
    you(["You"]) -- "a request" --> tool
```
"""


class OutlineTest(unittest.TestCase):
    def test_a_translation_changes_prose_comments_and_labels_only(self):
        translated = (SAMPLE.replace("Run `tool start` first, see [the guide]", "先运行 `tool start`，见[指南]")
                      .replace("[below]", "[下文]").replace("#usage", "#用法").replace("## Usage", "## 用法")
                      .replace("- one", "- 一").replace("| Question | Answer |", "| 问题 | 回答 |")
                      .replace("| Which? |", "| 哪些？ |").replace("# starts everything", "# 全部启动")
                      .replace('"You"', '"你"').replace('"a request"', '"一个请求"'))
        self.assertNotEqual(translated, SAMPLE)
        self.assertEqual(outline(translated), outline(SAMPLE))
        self.assertEqual(outline(SAMPLE), [
            ("section", (), (), 0, 0),
            ("heading", 1),
            ("badge", "[![CI](https://example.org/badge.svg)](https://example.org/ci)"),
            ("section", ("tool start",),
             ("docs/guide.md", "https://example.org/badge.svg", "https://example.org/ci"), 1, 0),
            ("heading", 2),
            ("row", 2), ("row", 2), ("row", 2),
            ("code", "sh", ("tool start --all",)),
            ("code", "mermaid", ("flowchart LR", '    you([""]) -- "" --> tool')),
            ("section", ("--all",), (), 0, 2)])

    def test_every_kind_of_drift_changes_the_outline(self):
        drifted = {
            "a heading level": SAMPLE.replace("## Usage", "### Usage"),
            "a dropped heading": SAMPLE.replace("## Usage\n", ""),
            "a changed badge": SAMPLE.replace("badge.svg", "other.svg"),
            "a dropped table row": SAMPLE.replace("| Which? | `--all` |\n", ""),
            "a dropped table column": SAMPLE.replace("| Question | Answer |", "| Question |"),
            "a changed command": SAMPLE.replace("tool start --all ", "tool stop --all "),
            "a changed code span": SAMPLE.replace("`tool start`", "`tool begin`"),
            "a dropped code block": SAMPLE.replace("```sh\ntool start --all     # starts everything\n```\n", ""),
            "a changed diagram edge": SAMPLE.replace("--> tool", "--> other"),
            "a changed link target": SAMPLE.replace("docs/guide.md", "docs/other.md"),
            "a dropped anchor link": SAMPLE.replace(" and [below](#usage)", ""),
            "a dropped list item": SAMPLE.replace("- two\n", ""),
        }
        for what, text in drifted.items():
            with self.subTest(what):
                self.assertNotEqual(outline(text), outline(SAMPLE))

    def test_a_code_line_is_compared_in_full(self):
        def block(language, *lines):
            return outline("```%s\n%s\n```\n" % (language, "\n".join(lines)))

        for language, one, other in (
                ("sh", "tool  start --all", "tool  delete --all"),
                ("sh", 'printf "a  b"', 'printf "a  DIFFERENT"'),
                ("sh", "printf 'a  # b' > x", "printf 'a  # c' > x"),
                ("sh", 'printf "it\'s  # b"', 'printf "it\'s  # c"'),
                ("sh", 'printf \'%s\\n\' "a\\" # first"', 'printf \'%s\\n\' "a\\" # second"'),
                ("sh", "tool a\\ # first", "tool a\\ # second"),
                ("sh", "tool \\# first", "tool \\# second"),
                ("sh", "tool start#1", "tool start#2"),
                ("", "tool start  # a note", "tool start  # another note"),
                ("", "| File  | State     |", "| File  | Status    |"),
                ("", "4 files:  3 succeeded", "4 files:  2 succeeded")):
            with self.subTest(one):
                self.assertNotEqual(block(language, one), block(language, other))

    def test_only_a_shell_comment_a_diagram_label_and_the_home_tree_are_translated(self):
        self.assertEqual(without_comment("make check     # tests, then lint"), "make check")
        self.assertEqual(without_comment("# a whole line"), "")
        self.assertEqual(without_comment("printf 'a # b' > x  # note"), "printf 'a # b' > x")
        self.assertEqual(without_comment('printf "unclosed # quote'), 'printf "unclosed # quote')
        self.assertEqual(without_comment('printf "a\\" # in" # note'), 'printf "a\\" # in"')
        self.assertEqual(without_comment("printf 'a\\' # note"), "printf 'a\\'")
        self.assertEqual(without_comment("tool a\\ # in  # note"), "tool a\\ # in")
        self.assertEqual(code_of("sh", ["tool start  # go", ""]), ("tool start", ""))
        self.assertEqual(code_of("mermaid", ['a -- "label" --> b']), ('a -- "" --> b',))
        self.assertEqual(code_of("", [TREE, "  cache/      shared cache", "  reports/index.html"]),
                         (TREE, "  cache/", "  reports/index.html"))
        self.assertEqual(code_of("", ["  cache/      shared cache"]), ("  cache/      shared cache",))
        self.assertEqual(code_of("", []), ())
        self.assertNotEqual(code_of("", [TREE, "  cache/  shared"]), code_of("", [TREE, "  other/  shared"]))

    def test_anchors_and_links_are_read_outside_code_blocks(self):
        text = "# One two\n\n## 支持的 CLI\n\n```\n## Not a heading\n[no](link.md)\n```\n[yes](a.md) [here](#one-two)\n"
        self.assertEqual(slugs(text), {"one-two", "支持的-cli"})
        self.assertEqual(links(text), ["a.md", "#one-two"])

    def test_the_switcher_leaves_the_own_language_unlinked(self):
        self.assertEqual(switcher("README.ja.md"),
                         "[English](README.md) · [简体中文](README.zh.md) · 日本語 · [한국어](README.ko.md)")


class ReadmeLanguagesTest(unittest.TestCase):
    def test_every_translation_has_the_structure_of_the_source(self):
        source = outline(read(SOURCE))
        self.assertIn(("code", "mermaid"), [item[:2] for item in source])
        for name in LANGUAGES:
            with self.subTest(name):
                self.assertEqual(outline(read(name)), source)

    def test_every_version_links_the_others_under_the_title(self):
        title = ('# <img src=".github/autopilot.svg" width="36" height="36" '
                 'align="absmiddle" alt=""> autopilot')
        self.assertTrue((ROOT / ".github/autopilot.svg").is_file())
        for name in LANGUAGES:
            with self.subTest(name):
                lines = read(name).splitlines()
                self.assertEqual(lines[:3], [title, "", switcher(name)])

    def test_the_tagline_stays_in_english_with_its_translation_below(self):
        below = {}
        for name in LANGUAGES:
            lines = read(name).splitlines()
            self.assertIn(TAGLINE, lines, name)
            below[name] = lines[lines.index(TAGLINE) + 2]
        for name in LANGUAGES:
            if name != SOURCE:
                with self.subTest(name):
                    self.assertTrue(below[name])
                    self.assertNotEqual(below[name], below[SOURCE])
                    self.assertFalse(below[name].isascii())

    def test_the_quick_start_shows_the_message_as_it_is_submitted(self):
        """The illustration begins with the goal command the supervisor types before it
        pastes the composed prompt, in every language version, and is the same block."""
        blocks = {}
        for name in LANGUAGES:
            found = [item[2] for item in outline(read(name))
                     if item[0] == "code" and "   ## Acceptance criteria" in item[2]]
            self.assertEqual(len(found), 1, name)
            self.assertTrue(found[0][0].startswith("   /goal Create the folder ~/autopilot-demo"), name)
            blocks[name] = found[0]
        self.assertEqual(len(set(blocks.values())), 1)
        from tests.support import SKILL  # the composer itself still writes no goal command
        composed = (SKILL / "lib" / "autopilot" / "prompt.py").read_text(encoding="utf-8")
        self.assertIn("is not part of the rendered text", composed)

    def test_every_shipped_launch_recipe_is_a_row_of_the_supported_clis(self):
        recipes = sorted(path.stem for path in
                         (ROOT / "skills" / "autopilot" / "playbook" / "entries").glob("launch-*.md"))
        self.assertEqual(recipes, ["launch-claude", "launch-codex", "launch-devin"])
        for name in LANGUAGES:
            with self.subTest(name):
                rows = [line for line in read(name).splitlines()
                        if line.startswith("|") and "playbook/entries/launch-" in line]
                self.assertEqual(sorted(re.search(r"\[(launch-[a-z0-9-]+)\]", row).group(1) for row in rows),
                                 recipes)

    def test_every_relative_link_and_anchor_resolves(self):
        for name in LANGUAGES:
            text = read(name)
            for target in links(text):
                if re.match(r"[a-z]+://", target):
                    continue
                with self.subTest(name + " " + target):
                    path, _, anchor = target.partition("#")
                    self.assertTrue((ROOT / path).exists())
                    if anchor:
                        self.assertIn(anchor, slugs(read(path) if path else text))
