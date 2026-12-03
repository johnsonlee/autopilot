#!/usr/bin/env python3
"""Run a `gh` command that prints JSON and pick named fields from its answer.

usage: python3 gh_fields.py --fields <a,b.c,...> [--list <key>]
           [--where FIELD=VALUE]... [--unless FIELD=VALUE]...
           -- gh <arguments...>

  --fields a,b.c     the fields to print, one tab-separated line per item
  --list <key>       where the items are, when the answer is an object that
                     holds them (`workflow_runs`, `data.repository.issues.nodes`)
  --where F=V        keep only the items whose field F is V (repeatable)
  --unless F=V       leave out the items whose field F is V (repeatable)

It does what `--jq` is used for without a filter on the command line: every
argument is a plain word, and the arguments after `--` reach gh as they are, no
shell reads them.  The answer may be one object, one array, or the several
documents `--paginate` prints.

A field is a path of keys joined by dots.  At an array, a number picks one
element (`labels.0.name`) and a key is taken from every element (`labels.name`).
Text is printed as it is, anything else as JSON (`null`, `true`, `12`, `["a"]`);
a value is compared with V in that same form.

Exit status: gh's own when gh fails (its messages are passed on); 65 when the
answer cannot be used, with the reason on standard error and nothing printed:
it is not JSON, or an item lacks a requested field or the --list key; 2 for a
usage error; 0 otherwise, also when no item is left (said on standard error).
An error names keys of the answer, never its values.
"""
import argparse
import json
import os
import subprocess
import sys

USAGE, UNUSABLE, NOT_FOUND = 2, 65, 127


class Unusable(Exception):
    """The answer cannot give what was asked for."""


def documents(text):
    """Every JSON document in ``text``: one, or one per page of `--paginate`."""
    decoder, found, position = json.JSONDecoder(), [], 0
    text = text.strip()
    while position < len(text):
        try:
            value, position = decoder.raw_decode(text, position)
        except ValueError:
            raise Unusable("the answer is not JSON (%d characters; run the gh command by "
                           "itself to read it)" % len(text))
        found.append(value)
        while position < len(text) and text[position].isspace():
            position += 1
    if not found:
        raise Unusable("the answer is not JSON: gh printed nothing")
    return found


def dig(value, parts, path):
    """The value at ``parts`` inside ``value``; a missing step is an error, never a blank."""
    if not parts:
        return value
    if isinstance(value, list):
        if not parts[0].isdigit():
            return [dig(item, parts, path) for item in value]
        if int(parts[0]) < len(value):
            return dig(value[int(parts[0])], parts[1:], path)
    elif isinstance(value, dict) and parts[0] in value:
        return dig(value[parts[0]], parts[1:], path)
    if isinstance(value, dict):
        has = "it has: " + ", ".join(sorted(value))
    else:
        has = "`%s` was looked for in %s" % (
            parts[0], "an array of %d" % len(value) if isinstance(value, list)
            else "a value that is not an object")
    raise Unusable("no field `%s` (%s)" % (path, has))


def field(value, path):
    return dig(value, path.split("."), path)


def shown(value):
    """Text as it is unless that would break the line; anything else as compact JSON."""
    if isinstance(value, str) and not set(value) & set("\t\r\n"):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def rows(answer, fields, list_key, where, unless):
    items = []
    for document in documents(answer):
        found = field(document, list_key) if list_key else document
        items.extend(found if isinstance(found, list) else [found])
    lines = []
    for number, item in enumerate(items, 1):
        try:
            if all(shown(field(item, name)) == value for name, value in where) and \
                    not any(shown(field(item, name)) == value for name, value in unless):
                lines.append("\t".join(shown(field(item, name)) for name in fields))
        except Unusable as problem:
            raise Unusable("item %d of %d: %s" % (number, len(items), problem))
    return lines


def conditions(pairs):
    found = []
    for pair in pairs:
        name, separator, value = pair.partition("=")
        if not separator or not name:
            return None
        found.append((name, value))
    return found


def main(argv=None, env=None, out=None, err=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    env = os.environ if env is None else env
    out, err = out or sys.stdout, err or sys.stderr
    if "--" not in argv:
        out.write(__doc__)
        return USAGE
    parser = argparse.ArgumentParser(prog="gh_fields.py", add_help=False)
    parser.add_argument("--fields", required=True)
    parser.add_argument("--list", default="", dest="list_key")
    parser.add_argument("--where", action="append", default=[])
    parser.add_argument("--unless", action="append", default=[])
    args = parser.parse_args(argv[:argv.index("--")])
    command = argv[argv.index("--") + 1:]
    fields = [name for name in args.fields.split(",") if name]
    where, unless = conditions(args.where), conditions(args.unless)
    if command[:1] != ["gh"] or not fields or where is None or unless is None:
        err.write("error: the command after `--` starts with gh, --fields names at least one "
                  "field, and --where and --unless take FIELD=VALUE\n")
        return USAGE
    try:
        done = subprocess.run(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except FileNotFoundError:
        err.write("error: gh is not installed, or not on the PATH\n")
        return NOT_FOUND
    err.write(done.stderr.decode("utf-8", "replace"))
    if done.returncode:
        out.write(done.stdout.decode("utf-8", "replace"))
        return done.returncode if done.returncode > 0 else 128 - done.returncode
    try:
        lines = rows(done.stdout.decode("utf-8", "replace"), fields, args.list_key, where, unless)
    except Unusable as problem:
        err.write("error: %s\n" % problem)
        return UNUSABLE
    if not lines:
        err.write("no item: the answer holds none, or none passed --where and --unless\n")
    out.write("".join(line + "\n" for line in lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
