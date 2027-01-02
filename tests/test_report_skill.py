"""The report skill installs and reads on its own.

``npx skills add`` finds a skill by the ``name`` and ``description`` in the front matter of
``skills/<name>/SKILL.md`` and copies only that directory. The checks here fail when the
report skill could not be found that way, would not fit an agent's context the way the
autopilot skill's entrypoint has to, or depends on a file that is not installed with it.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "report"
MANIFEST = SKILL / "SKILL.md"
MAX_LINES = 200
MAX_BYTES = 14000
MAX_DESCRIPTION = 1024
FRONT = re.compile(r"\A---\n(.*?)\n---\n", re.S)
FIELD = re.compile(r"^([a-z-]+):\s*(.*)$", re.M)
LINK = re.compile(r"\]\(([^)\s]+)\)")


def front_matter(text):
    """The top-level fields of a SKILL.md's front matter, unquoted."""
    found = FRONT.match(text)
    if not found:
        return {}
    return {key: value.strip().strip("\"'") for key, value in FIELD.findall(found.group(1))}


class ReportSkill(unittest.TestCase):
    def setUp(self):
        self.raw = MANIFEST.read_bytes()
        self.text = self.raw.decode("utf-8")
        self.fields = front_matter(self.text)

    def test_the_installer_can_identify_it(self):
        self.assertEqual(self.fields.get("name"), SKILL.name)
        description = self.fields.get("description", "")
        self.assertTrue(description)
        self.assertLessEqual(len(description), MAX_DESCRIPTION)
        self.assertNotIn("\r", self.text)

    def test_it_fits_one_read(self):
        self.assertLessEqual(len(self.text.splitlines()), MAX_LINES)
        self.assertLessEqual(len(self.raw), MAX_BYTES)

    def test_it_has_a_body(self):
        body = self.text[FRONT.match(self.text).end():]
        self.assertRegex(body, r"(?m)^# \S")

    def test_it_needs_nothing_outside_its_directory(self):
        for link in LINK.findall(self.text):
            if "://" in link:
                continue
            target = (SKILL / link.partition("#")[0]).resolve()
            self.assertTrue(target.is_file(), link)
            self.assertIn(SKILL.resolve(), target.parents, link)
        self.assertNotIn("autopilot", self.text.lower())

    def test_front_matter_needs_the_delimiters(self):
        self.assertEqual(front_matter("name: report\n"), {})


if __name__ == "__main__":
    unittest.main()
