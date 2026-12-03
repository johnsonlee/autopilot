#!/usr/bin/env python3
"""Run a checkout's own autopilot in a throwaway user home.

usage: python3 autopilot_sandbox.py --checkout <dir> --home <dir>
           [--set NAME=VALUE]... [--cwd <dir>] [--save <file>]
           -- <autopilot arguments...>

  --checkout <dir>   the repository checkout whose CLI runs:
                     <dir>/skills/autopilot/bin/autopilot, under the interpreter
                     that runs this script
  --home <dir>       the throwaway user home; made when it is missing
  --set NAME=VALUE   one more variable for the CLI's environment (repeatable)
  --cwd <dir>        where the CLI runs (default: the current directory)
  --save <file>      also keep the command, its exit status and its output there

HOME is set to that directory and the four XDG variables to their defaults
below it (XDG_STATE_HOME=<dir>/.local/state, XDG_DATA_HOME=<dir>/.local/share,
XDG_CONFIG_HOME=<dir>/.config, XDG_CACHE_HOME=<dir>/.cache), so the CLI runs
the layout it always has, in a home of its own: autopilot has no other layout.
The command line carries no assignment, and the arguments after `--` reach the
CLI as they are: no shell reads them.  The output is shown when the CLI ends,
and the exit status is the CLI's.

What is refused, before the CLI starts (exit status 2, nothing run):
  - a home that is a root of the real one: autopilot's directory below
    XDG_STATE_HOME, XDG_DATA_HOME, XDG_CONFIG_HOME or XDG_CACHE_HOME (each
    variable of this session when it is an absolute path, else its default
    below HOME: .local/state, .local/share, .config, .cache): given with
    --home, or reached through a symbolic link
  - a home that holds such a root (the real HOME does, so it is refused, also
    when --home is left out), or lies inside one anywhere but below
    tasks/<task-id>/ of the state root (the inner agent's own directory)
  - a home with content that an earlier run of this script did not make
  - a home in which any symbolic link, at any depth, leads out of the home,
    wherever to: a home is accepted only as a closed tree, so no path the CLI
    builds from it can leave it through a link that exists at that moment

What is not: this is a check made once, not an operating-system sandbox.
  - a link made after the check, by the CLI itself or by anything else, and a
    hard link to a file, are not seen
  - a path is followed where it leads when it comes from somewhere other than
    the home's tree: an argument you pass (`--dir`, `--repo`, a file to write),
    or a path that a record inside the home holds (a task's worktree, say)
  - only the home is throwaway: a tmux session the CLI starts, a branch it
    pushes and a pull request it opens are real
  - whatever the CLI starts sees that HOME too: an agent CLI, git or gh finds
    no login and no configuration of yours there unless --set passes the
    variable that names it
"""
import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

MARKER = ".autopilot-sandbox"
USAGE = 2
BASES = {"data": ("XDG_DATA_HOME", ".local/share"), "config": ("XDG_CONFIG_HOME", ".config"),
         "state": ("XDG_STATE_HOME", ".local/state"), "cache": ("XDG_CACHE_HOME", ".cache")}


def resolved(path):
    """``path`` with every symbolic link in it followed; a loop of links is left as written."""
    return Path(os.path.realpath(str(path)))


def real_roots(env):
    """``(what it is, directory, whether it holds the inner agents' task directories)`` for
    every root of the real home in this session: the four XDG roots as the CLI resolves
    them (a variable that is no absolute path means its default below HOME)."""
    user = Path(env.get("HOME") or os.path.expanduser("~"))
    roots = []
    for kind, (variable, default) in sorted(BASES.items()):
        value = env.get(variable, "")
        base = Path(value) if os.path.isabs(value) else user / default
        roots.append(("real %s root of autopilot" % kind, resolved(base / "autopilot"), kind == "state"))
    return roots


def protected(target, env):
    """Why the resolved path ``target`` belongs to a real home, empty when it does not."""
    for what, real, tasks in real_roots(env):
        if target == real:
            return "is the %s" % what
        if target in real.parents:
            return "holds the %s %s" % (what, real)
        if real in target.parents:
            inside = target.relative_to(real).parts
            if not tasks:
                return "lies inside the %s %s" % (what, real)
            if inside[0] != "tasks" or len(inside) < 3:
                return ("lies inside the %s %s: only a folder below tasks/<task-id>/ may be a "
                        "throwaway home there" % (what, real))
    return ""


def links(home):
    """Every symbolic link below ``home``, at any depth; none is followed to look further."""
    for folder, folders, files in os.walk(str(home)):
        for name in sorted(folders + files):
            if os.path.islink(os.path.join(folder, name)):
                yield Path(folder) / name


def refusal(home, env):
    """Why ``home`` cannot be a throwaway home, empty when it can.

    One invariant instead of a list of dangerous links: the home is a closed
    tree.  Its own path, links followed, is not a real home's; and every link
    below it leads to a place below it.  Whatever path the CLI then builds from
    the home, through whatever links exist at this moment, stays in the home.
    """
    target = resolved(home)
    seen = "%s (%s resolved)" % (target, home) if str(target) != str(home) else str(target)
    reason = protected(target, env)
    if reason:
        return "%s %s" % (seen, reason)
    if target.exists() and not target.is_dir():
        return "%s is not a directory" % seen
    if target.is_dir() and any(target.iterdir()) and not os.path.lexists(str(target / MARKER)):
        return "%s has content this script did not make (no %s in it)" % (seen, MARKER)
    for link in links(target):
        leads = resolved(link)
        if leads != target and target not in leads.parents:
            return ("%s holds the symbolic link %s, which leads out of it, to %s: a throwaway home "
                    "is accepted only when every link in it stays inside it"
                    % (seen, link.relative_to(target), leads))
    return ""


def environment(env, home, pairs):
    """The CLI's environment, or the message that says which --set is unusable."""
    child = dict(env)
    layout = {"HOME": str(home)}
    layout.update((variable, str(home / default)) for variable, default in BASES.values())
    for pair in pairs:
        name, separator, value = pair.partition("=")
        if not separator or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name):
            return None, "--set takes NAME=VALUE, not %r" % pair
        if name in layout:
            return None, "--set cannot name %s: the home is what --home says" % name
        child[name] = value
    child.update(layout)
    return child, ""


def main(argv=None, env=None, out=None, err=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    env = os.environ if env is None else env
    out, err = out or sys.stdout, err or sys.stderr
    if "--" not in argv:
        out.write(__doc__)
        return USAGE
    parser = argparse.ArgumentParser(prog="autopilot_sandbox.py", add_help=False)
    parser.add_argument("--checkout", required=True)
    parser.add_argument("--home", default="")
    parser.add_argument("--set", action="append", default=[], dest="pairs")
    parser.add_argument("--cwd", default="")
    parser.add_argument("--save", default="")
    args = parser.parse_args(argv[:argv.index("--")])
    command = argv[argv.index("--") + 1:]
    cli = Path(args.checkout) / "skills" / "autopilot" / "bin" / "autopilot"
    if not cli.is_file():
        err.write("error: %s is not a checkout of autopilot: no %s\n" % (args.checkout, cli))
        return USAGE
    home = args.home or env.get("HOME") or os.path.expanduser("~")
    reason = refusal(home, env)
    if reason:
        err.write("refused: %s%s\n" % ("" if args.home else "no --home was given, and ", reason))
        return USAGE
    home = resolved(home)
    child, problem = environment(env, home, args.pairs)
    if child is None:
        err.write("error: %s\n" % problem)
        return USAGE
    home.mkdir(parents=True, exist_ok=True)
    (home / MARKER).write_text("made by autopilot_sandbox.py: a throwaway user home\n",
                               encoding="utf-8")
    done = subprocess.run([sys.executable, str(cli.resolve())] + command, cwd=args.cwd or None,
                          env=child, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    status = done.returncode if done.returncode >= 0 else 128 - done.returncode
    printed = done.stdout.decode("utf-8", "replace")
    complained = done.stderr.decode("utf-8", "replace")
    out.write(printed)
    err.write(complained)
    if args.save:
        Path(args.save).write_text(
            "command: %r\nhome: %s\nexit status: %d\n\n-- stdout --\n%s\n-- stderr --\n%s"
            % ([str(cli)] + command, home, status, printed, complained), encoding="utf-8")
    return status


if __name__ == "__main__":
    sys.exit(main())
