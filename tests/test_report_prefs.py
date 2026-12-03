"""The reports' brand, and the one inline script that remembers language and theme.

Both kinds of page (the per-task report and the cross-task report) come from one
template.  Its script keeps ``{"lang": ..., "theme": ...}`` under the
``localStorage`` key ``autopilot.report.prefs`` and does nothing else: the
switches themselves stay CSS-only, nothing is loaded and nothing leaves the page.

The markup tests always run.  The behaviour tests run the script itself, taken
from a rendered page, against a minimal document in Node.js, and are skipped
where there is no ``node``; a real browser engine is driven outside the unit
tests (see the pull request that added this file).
"""
import json
import re
import shutil
import subprocess
import unittest
from html.parser import HTMLParser

from tests.support import SKILL
from tests.test_cli import CliCase
from tests.test_retro import RetroCase

KEY = "autopilot.report.prefs"
LANGUAGES = ("en", "ja", "ko", "zh")
THEMES = ("auto", "light", "dark")
NODE = shutil.which("node")
RADIO = re.compile(r'<input type="radio" name="(\w+)" value="([\w-]+)" id="([\w-]+)"( checked)?>')

# A document with only what the script touches, and a storage area of each kind
# a browser can present.  It prints, per step, what is checked after the page
# loaded, any error that escaped the script, and what the storage then holds.
HARNESS = r"""
const fs = require("fs"), vm = require("vm");
const spec = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));

function page(inputs) {
  const nodes = [];
  inputs.forEach(function (input) {
    const node = {name: input.name, value: input.value, listeners: [], on: input.checked,
                  addEventListener: function (type, listener) { this.listeners.push([type, listener]); }};
    Object.defineProperty(node, "checked", {
      get: function () { return this.on; },
      set: function (value) {  // a radio group: checking one unchecks the others
        if (value) nodes.forEach(function (other) { if (other.name === node.name) other.on = false; });
        this.on = Boolean(value);
      }});
    nodes.push(node);
  });
  return {nodes: nodes, document: {querySelectorAll: function (selector) {
    if (selector !== ".switch input") throw new Error("unexpected selector: " + selector);
    return nodes;
  }}};
}

function sandbox(kind, store, document) {
  const area = {
    getItem: function (key) { return Object.prototype.hasOwnProperty.call(store, key) ? store[key] : null; },
    setItem: function (key, value) {
      if (kind === "full") throw new Error("QuotaExceededError");
      store[key] = String(value);
    }};
  const globals = {document: document};
  if (kind === "throws") {
    Object.defineProperty(globals, "localStorage", {get: function () { throw new Error("SecurityError"); }});
  } else if (kind === "null") {
    globals.localStorage = null;
  } else if (kind !== "absent") {
    globals.localStorage = area;
  }
  return vm.createContext(globals);
}

function checked(nodes) {
  const state = {};
  nodes.forEach(function (node) { if (node.checked) (state[node.name] = state[node.name] || []).push(node.value); });
  return state;
}

const results = spec.scenarios.map(function (scenario) {
  const store = {};
  if (scenario.initial !== null) store[spec.key] = scenario.initial;
  return scenario.steps.map(function (step) {
    const loaded = page(spec.pages[step.page]);
    const result = {error: null};
    try {
      vm.runInContext(spec.script, sandbox(scenario.storage, store, loaded.document));
      result.loaded = checked(loaded.nodes);
      if (step.choose) {
        const node = loaded.nodes.filter(function (n) {
          return n.name === step.choose[0] && n.value === step.choose[1]; })[0];
        node.checked = true;
        node.listeners.forEach(function (entry) { if (entry[0] === "change") entry[1].call(node, {type: "change"}); });
      }
    } catch (error) {
      result.error = String(error);
    }
    result.after = checked(loaded.nodes);
    result.stored = Object.prototype.hasOwnProperty.call(store, spec.key) ? store[spec.key] : null;
    result.keys = Object.keys(store);
    return result;
  });
});
process.stdout.write(JSON.stringify(results));
"""


def script_of(html):
    """The page's one script: no attribute (so no ``src``), its code inline."""
    found = re.findall(r"<script([^>]*)>(.*?)</script>", html, flags=re.S)
    assert len(found) == 1 and found[0][0] == "", found
    return found[0][1]


def code_of(script):
    return re.sub(r"/\*.*?\*/", "", script, flags=re.S)


def switches(html):
    return [{"name": name, "value": value, "id": ident, "checked": bool(mark)}
            for name, value, ident, mark in RADIO.findall(html)]


class Elements(HTMLParser):
    """Every element and attribute of a page, and the text a reader sees."""

    HIDDEN = ("head", "style", "script", "code")

    def __init__(self):
        super().__init__()
        self.tags, self.attributes, self.text, self.inside = [], [], [], []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attributes.extend((tag, name, value) for name, value in attrs)
        if tag in self.HIDDEN:
            self.inside.append(tag)

    def handle_endtag(self, tag):
        if tag in self.HIDDEN:
            self.inside.remove(tag)

    def handle_data(self, data):
        if not self.inside:
            self.text.append(data)


def elements(html):
    parser = Elements()
    parser.feed(html)
    parser.close()
    return parser


class PrefsCase(CliCase, RetroCase):
    def pages(self, *codes, task="t1"):
        """Both kinds of page as the CLI writes them (redacted), in English and ``codes``."""
        self.ok("task", "new", "--title", "Demo " + task, "--id", task, "--agent", "claude")
        self.ok("report", task, *[word for code in codes for word in ("--lang", code)])
        self.close("closed-" + task, 1000, sightings=[("slow-ci", "blocked", 45.0, "r1")])
        app = self.app()
        retro = app.retro
        retro.scope(task, languages=list(codes))
        app._refresh(retro, rollover=False)
        return {"task": self.home.report(task).read_text(encoding="utf-8"),
                "cross": (self.home.retro / task / "index.html").read_text(encoding="utf-8")}


class BrandTest(PrefsCase):
    def test_the_visible_brand_is_Autopilot_on_both_kinds_of_page_in_every_language(self):
        version = self.app().installed.version
        for kind, html in self.pages("zh", "ja", "ko").items():
            self.assertEqual(sorted(s["value"] for s in switches(html) if s["name"] == "lang"), list(LANGUAGES), kind)
            self.assertEqual(re.findall(r'<div class="brand">.*?<b>([^<]*)</b>', html, flags=re.S), ["Autopilot"], kind)
            for code in LANGUAGES:
                words = json.loads((SKILL / "assets" / "locales" / (code + ".json")).read_text(encoding="utf-8"))
                generated = words["footer.generated"].split("{time}")[0].format(version=version)
                self.assertIn("Autopilot " + version, generated, code)
                self.assertIn('<span data-l="%s">%s' % (code, generated), html, "%s %s" % (kind, code))
            # What stays lower case is not the brand: a command a reader types (in <code>, or
            # between backticks in the cross-task report's notes), and identifiers outside the
            # visible text (the generator meta tag).
            visible = "".join(elements(html).text)
            self.assertNotIn("autopilot", re.sub(r"`autopilot [^`]*`", "", visible), kind)
            self.assertEqual(visible.count("Autopilot"), 1 + len(LANGUAGES), kind)
            self.assertIn('<meta name="generator" content="autopilot %s">' % version, html, kind)
        self.assertIn("`autopilot retro fixture`", html)  # the command keeps its name
        self.assertIn("<code>autopilot ledger closed-t1</code>", html)

    def test_every_bundled_language_names_the_brand_in_its_footer(self):
        for path in sorted((SKILL / "assets" / "locales").glob("*.json")):
            generated = json.loads(path.read_text(encoding="utf-8"))["footer.generated"]
            self.assertIn("Autopilot {version}", generated, path.name)


class MarkupTest(PrefsCase):
    def test_the_script_is_inline_and_the_page_loads_nothing(self):
        template = (SKILL / "assets" / "report" / "template.html").read_text(encoding="utf-8")
        for kind, html in self.pages("zh").items():
            page = elements(html)
            self.assertEqual(page.tags.count("script"), 1, kind)
            self.assertEqual([a for a in page.attributes if a[0] == "script"], [], kind)  # no src, no type
            self.assertEqual(script_of(html), script_of(template), kind)  # the redactor leaves it whole
            for tag in ("link", "img", "image", "use", "iframe", "frame", "object", "embed", "video", "audio",
                        "source", "track", "form", "base", "picture"):
                self.assertNotIn(tag, page.tags, "%s <%s>" % (kind, tag))
            loading = [a for a in page.attributes
                       if a[1] in ("src", "srcset", "action", "data", "poster", "background", "ping", "http-equiv",
                                   "xlink:href", "formaction", "manifest") or a[1].startswith("on")]
            self.assertEqual(loading, [], kind)
            # The only addresses are links a reader follows, to a task's own records page.
            links = [a for a in page.attributes if a[1] == "href"]
            self.assertTrue(all(tag == "a" and re.fullmatch(r"\.\./\.\./[\w.-]+/records\.html", value)
                                for tag, _, value in links), links)
            self.assertEqual(len(links) > 0, kind == "cross")
            css = re.search(r"<style>(.*?)</style>", html, flags=re.S).group(1)
            for loader in ("url(", "@import", "@font-face", "image-set("):
                self.assertNotIn(loader, css, kind)
            self.assertNotRegex(re.sub(r'xmlns="http://www\.w3\.org/2000/svg"', "", html), r"(?i)https?:|//[a-z]", kind)

    def test_the_script_reads_and_writes_one_storage_key_and_reaches_nothing_else(self):
        script = script_of(self.pages("zh")["task"])
        code = code_of(script)
        self.assertEqual(re.findall(r'"([^"]*)"', code).count(KEY), 1)
        self.assertEqual(re.findall(r"localStorage\.\w+\([^)]*", code),
                         ["localStorage.getItem(KEY", "localStorage.setItem(KEY, JSON.stringify(saved"])
        self.assertEqual(code.count("localStorage"), 2)
        self.assertEqual(code.count("try {"), 2)  # both accesses are guarded
        self.assertEqual(code.count("catch (unavailable)"), 2)
        for reach in ("fetch", "XMLHttpRequest", "WebSocket", "EventSource", "sendBeacon", "import", "cookie",
                      "sessionStorage", "indexedDB", "location", "navigator", "postMessage", "open(", "eval",
                      "Function(", "createElement", "innerHTML", "write", "src", "href", "http", "//", "$"):
            self.assertNotIn(reach, code, reach)
        self.assertLess(len(script), 2048)  # small: comment included
        # ... and it says so itself, where a reader of the page's source finds it.
        for said in ("localStorage key", "no network, no cookie, nothing leaves the page", "before the first\n   paint"):
            self.assertIn(said, script)

    def test_without_scripting_the_defaults_and_the_css_only_switches_are_in_the_markup(self):
        for kind, html in self.pages("zh").items():
            found = switches(html)
            self.assertEqual([(s["name"], s["value"]) for s in found if s["checked"]],
                             [("lang", "en"), ("theme", "auto")], kind)
            self.assertEqual([(s["name"], s["value"]) for s in found],
                             [("lang", "en"), ("lang", "zh")] + [("theme", theme) for theme in THEMES], kind)
            self.assertTrue(all(s["id"] == "%s-%s" % (s["name"], s["value"]) for s in found), kind)
            for rule in (':root:has(#lang-en:checked) [data-l]:not([data-l="en"]) { display: none; }',
                         ':root:has(#lang-zh:checked) [data-l]:not([data-l="zh"]) { display: none; }',
                         ":root:has(#theme-dark:checked) {", ":root:has(#theme-auto:checked) {",
                         "@media (prefers-color-scheme: dark) {"):
                self.assertIn(rule, html, kind)
            # After the switches it checks, before any content: nothing is painted in the
            # default language or theme first.
            self.assertLess(html.rindex('<input type="radio"'), html.index("<script>"), kind)
            self.assertLess(html.index("</script>"), html.index("<main"), kind)

    def test_a_report_in_one_language_keeps_the_theme_switch_and_the_script(self):
        html = self.pages()["task"]
        self.assertEqual([(s["name"], s["value"]) for s in switches(html)], [("theme", theme) for theme in THEMES])
        self.assertEqual(html.count("<script>"), 1)


@unittest.skipUnless(NODE, "needs node to run the page's script")
class BehaviourTest(PrefsCase):
    """The script itself, from a rendered page, against each kind of storage."""

    def setUp(self):
        super().setUp()
        two = self.pages("zh")
        other = self.pages("ja", task="t2")
        four = self.pages("zh", "ja", "ko", task="t3")
        self.script = script_of(two["task"])
        self.inputs = {"zh": switches(two["task"]), "zh-cross": switches(two["cross"]),
                       "ja": switches(other["task"]), "ja-cross": switches(other["cross"]),
                       "all": switches(four["task"]), "all-cross": switches(four["cross"])}

    def play(self, *scenarios):
        spec = self.root / "spec.json"
        harness = self.root / "harness.js"
        harness.write_text(HARNESS, encoding="utf-8")
        spec.write_text(json.dumps({
            "key": KEY, "script": self.script, "pages": self.inputs,
            "scenarios": [{"storage": storage, "initial": initial,
                           "steps": [{"page": page, "choose": choose} for page, choose in steps]}
                          for storage, initial, steps in scenarios]}), encoding="utf-8")
        done = subprocess.run([NODE, str(harness), str(spec)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        return json.loads(done.stdout.decode("utf-8"))

    def assert_shown(self, step, lang, theme, message=""):
        """One language and one theme are selected, so content is visible, and nothing escaped."""
        self.assertIsNone(step["error"], message)
        self.assertEqual(step["loaded"], {"lang": [lang], "theme": [theme]}, message)

    def test_each_language_and_each_theme_is_shown_again_after_a_reload(self):
        for page in ("all", "all-cross"):
            choices = [("lang", code) for code in LANGUAGES] + [("theme", theme) for theme in THEMES]
            runs = self.play(*[("ok", None, [(page, choice), (page, None)]) for choice in choices])
            for (name, value), (first, reloaded) in zip(choices, runs):
                self.assert_shown(first, "en", "auto", value)
                expected = {"lang": "en", "theme": "auto", name: value}
                self.assert_shown(reloaded, expected["lang"], expected["theme"], "%s %s" % (page, value))
                self.assertEqual(json.loads(reloaded["stored"]), {name: value})
                self.assertEqual(reloaded["keys"], [KEY])  # one key, nothing else

    def test_both_choices_are_kept_together_and_auto_is_a_choice_like_any_other(self):
        (steps,) = self.play(("ok", None, [("zh", ("lang", "zh")), ("zh", ("theme", "dark")), ("zh-cross", None),
                                           ("zh", ("theme", "auto")), ("zh", None)]))
        self.assert_shown(steps[2], "zh", "dark")  # the other kind of page reads the same choice
        self.assertEqual(json.loads(steps[2]["stored"]), {"lang": "zh", "theme": "dark"})
        self.assert_shown(steps[4], "zh", "auto")  # back to the system setting, by CSS
        self.assertEqual(json.loads(steps[4]["stored"]), {"lang": "zh", "theme": "auto"})

    def test_absent_and_blocked_storage_fall_back_to_the_defaults_without_an_error(self):
        kinds = ("absent", "null", "throws", "full")
        runs = self.play(*[(kind, None, [("zh", ("lang", "zh")), ("zh", ("theme", "dark")), ("zh-cross", None)])
                           for kind in kinds])
        for kind, steps in zip(kinds, runs):
            for step in steps:
                self.assert_shown(step, "en", "auto", kind)  # nothing was kept: the defaults, every time
                self.assertIsNone(step["stored"], kind)
            # The choice still holds in the open page: the switch is CSS, not the script.
            self.assertEqual([steps[0]["after"]["lang"], steps[1]["after"]["theme"]], [["zh"], ["dark"]], kind)

    def test_an_invalid_stored_value_falls_back_to_the_defaults_without_an_error(self):
        invalid = ("", "not json", "null", "5", "true", '"dark"', "[]", '["zh", "dark"]', "{}",
                   '{"lang": 5, "theme": ["dark"]}', '{"lang": "xx", "theme": "sepia"}',
                   '{"lang": "ZH", "theme": "Dark"}', '{"lang": "theme", "theme": "zh"}',
                   '{"lang": null, "theme": {"dark": true}}', '{"__proto__": {"lang": "zh"}}', "{" * 5000)
        runs = self.play(*[("ok", value, [(page, None)]) for value in invalid for page in ("zh", "zh-cross")])
        for (step,) in runs:
            self.assert_shown(step, "en", "auto", step["stored"][:40])
        # One valid half is used; the invalid half falls back alone, and choosing repairs the value.
        (steps,) = self.play(("ok", '{"lang": "xx", "theme": "dark", "more": 1}', [("zh", ("lang", "zh")), ("zh", None)]))
        self.assert_shown(steps[0], "en", "dark")
        self.assert_shown(steps[1], "zh", "dark")
        (steps,) = self.play(("ok", "not json", [("zh", ("theme", "light")), ("zh", None)]))
        self.assert_shown(steps[1], "en", "light")
        self.assertEqual(json.loads(steps[1]["stored"]), {"theme": "light"})

    def test_a_saved_language_another_report_lacks_falls_back_there_and_is_not_lost(self):
        (steps,) = self.play(("ok", None, [
            ("zh", ("lang", "zh")),        # a report in English and Chinese: the reader picks Chinese
            ("ja", None),                  # a report in English and Japanese has no Chinese
            ("ja-cross", ("theme", "dark")),  # ... and a choice made there keeps the saved language
            ("zh-cross", None),            # back on a page that has Chinese
            ("ja", ("lang", "ja")),        # choosing a language there replaces the saved one
            ("zh", None)]))                # which the first report does not offer in turn
        self.assert_shown(steps[1], "en", "auto")
        self.assertEqual(json.loads(steps[1]["stored"]), {"lang": "zh"})
        self.assert_shown(steps[2], "en", "auto")
        self.assert_shown(steps[3], "zh", "dark")
        self.assert_shown(steps[5], "en", "dark")
        self.assertEqual(json.loads(steps[5]["stored"]), {"lang": "ja", "theme": "dark"})
