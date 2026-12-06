#!/usr/bin/env python3
"""Check or install local Codex and Claude Code skills and optional commands."""

import argparse
import os
import subprocess
from pathlib import Path


SKILLS = (
    "delivery-setup",
    "delivery-discover",
    "delivery-backlog",
    "delivery-implement",
    "delivery-audit",
    "delivery-loop",
    "delivery-promote",
    "delivery-docs",
    "delivery-diagrams",
    "delivery-evals",
)
CLAUDE_ALIASES = {
    "backlog": "delivery-backlog",
    "implement": "delivery-implement",
    "audit": "delivery-audit",
}
DESTINATIONS = {
    "codex": Path(".agents/skills"),
    "claude": Path(".claude/skills"),
}
SOURCE_ROOT = Path(__file__).resolve().parent.parent / "skills"


def is_link(path: Path) -> bool:
    """True for a symbolic link or a Windows directory junction, including a broken one."""
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction and is_junction())


def make_link(link: Path, source: Path) -> str:
    """Link `link` to `source`. Windows refuses symbolic links without elevated rights or Developer Mode,
    so fall back to a directory junction there: it needs no privilege and behaves the same for a local folder."""
    try:
        link.symlink_to(source, target_is_directory=True)
        return "INSTALLED"
    except OSError:
        if os.name != "nt":
            raise
    result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(source)], capture_output=True, text=True)
    if result.returncode != 0:
        raise OSError(f"could not create a symbolic link or a junction at {link}: {result.stderr.strip() or result.stdout.strip()}")
    return "INSTALLED (junction)"


def claude_alias_body(skill: str) -> str:
    return (
        f"---\ndescription: Shortcut for /{skill}\n"
        "disable-model-invocation: true\n---\n\n"
        f"Invoke the `{skill}` skill with the arguments below and follow its instructions.\n\n"
        "$ARGUMENTS\n"
    )


def claude_alias_state(path: Path, skill: str, install: bool) -> str:
    expected = claude_alias_body(skill)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        return "CONFLICT"
    if path.is_file():
        return "OK" if path.read_text(encoding="utf-8") == expected else "CONFLICT"
    if not install:
        return "MISSING"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as file:
        file.write(expected)
    return "INSTALLED"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", action="store_true", help="create missing links and requested commands; preserve existing entries")
    parser.add_argument(
        "--claude-aliases", action="store_true",
        help="also check or install the optional /backlog, /implement, and /audit shortcuts",
    )
    parser.add_argument(
        "--agent", choices=tuple(DESTINATIONS), action="append",
        help="agent to check or install (repeatable; default: both)",
    )
    parser.add_argument("--home", type=Path, default=Path.home(), help=argparse.SUPPRESS)
    args = parser.parse_args()

    agents = tuple(dict.fromkeys(args.agent or DESTINATIONS))
    home = args.home.expanduser().resolve()
    incomplete = False

    for agent in agents:
        destination = home / DESTINATIONS[agent]
        for name in SKILLS:
            source = SOURCE_ROOT / name
            if not (source / "SKILL.md").is_file():
                parser.error(f"source skill is missing: {source}")
            link = destination / name
            if is_link(link) and link.exists() and link.resolve() == source.resolve():
                state = "OK"
            elif is_link(link) or link.exists():
                state = "CONFLICT"
                incomplete = True
            elif args.install:
                destination.mkdir(parents=True, exist_ok=True)
                state = make_link(link, source)
            else:
                state = "MISSING"
                incomplete = True
            print(f"{agent:6} {state:20} {link}")

    if "claude" in agents:
        for alias, skill in CLAUDE_ALIASES.items():
            legacy = home / DESTINATIONS["claude"] / alias
            command = home / ".claude/commands" / f"{alias}.md"
            if is_link(legacy) and legacy.resolve() == (SOURCE_ROOT / skill).resolve():
                print(f"claude LEGACY ALIAS         {legacy} shadows the full command. Move the link out of skills.")
                incomplete = True
            elif args.claude_aliases:
                state = ("CONFLICT" if is_link(legacy) or legacy.exists()
                         else claude_alias_state(command, skill, args.install))
                print(f"claude {state:20} {command}")
                incomplete |= state != "OK" and state != "INSTALLED"

    return 1 if incomplete else 0


if __name__ == "__main__":
    raise SystemExit(main())
