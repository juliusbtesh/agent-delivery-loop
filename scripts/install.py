#!/usr/bin/env python3
"""Check or install local Codex and Claude Code skills and optional commands."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path


SKILLS = (
    "delivery-setup",
    "delivery-discover",
    "delivery-backlog",
    "delivery-implement",
    "delivery-audit",
    "delivery-loop",
    "delivery-docs",
    "delivery-diagrams",
    "delivery-evals",
)
RETIRED_SKILLS = ("delivery-promote",)  # no longer shipped; an upgrade removes ADL's own links to them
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
TEMP_SUFFIX = ".adl-tmp"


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


def adl_skill(link: Path) -> str | None:
    """Skill name if `link` points into an Agent Delivery Loop checkout or package, else None.
    A broken link cannot be verified, so it is not ADL-owned, except one to a retired skill (see removed_skill)."""
    if not is_link(link):
        return None
    target = Path(os.path.realpath(link))
    if removed_skill(target):
        return target.name
    root = target.parent.parent
    if target.name not in SKILLS + RETIRED_SKILLS or target.parent.name != "skills":
        return None
    if not ((root / "scripts/install.py").is_file() and (root / "skills/delivery-loop/SKILL.md").is_file()):
        return None
    try:
        header = (target / "SKILL.md").read_text(encoding="utf-8").splitlines()[:5]
    except (OSError, UnicodeDecodeError):
        return None
    return target.name if f"name: {target.name}" in header else None


def removed_skill(target: Path) -> bool:
    """A retired skill that is gone from an ADL checkout. Updating a checkout in place deletes the folder before
    the upgrade runs, so what still points at it can only be recognised by the checkout around it."""
    return target.name in RETIRED_SKILLS and not target.exists() and is_adl_skills_root(target.parent)


def is_adl_skills_root(folder: Path) -> bool:
    """True if `folder` is the skills directory of an ADL checkout or package."""
    return (folder.name == "skills" and (folder.parent / "scripts/install.py").is_file()
            and (folder / "delivery-loop/SKILL.md").is_file())


def plan_antigravity_manifest(home: Path):
    """Antigravity can load skill folders by path, ahead of ~/.agents/skills. Return (state, path, after)."""
    manifest = home / ".gemini/config/skills.json"
    if not is_link(manifest) and not manifest.exists():
        return []
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        entries = data.get("entries", [])
        paths = [entry["path"] for entry in entries]
        assert all(isinstance(value, str) for value in paths)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, AssertionError):
        return [("UNVERIFIED", manifest, None)]
    moved = unknown = False
    retired = []
    for entry, value in zip(entries, paths):
        if value == "~" or value.startswith(("~/", "~\\")):
            target = home / value[2:]
        else:
            target = manifest.parent / value
        target = Path(os.path.realpath(target))
        if removed_skill(target):
            retired.append(entry)
            moved = True
        elif not target.exists():
            unknown |= "skills" in target.parts
        elif is_adl_skills_root(target):
            if target != SOURCE_ROOT:
                entry["path"], moved = str(SOURCE_ROOT), True
        elif target.name in RETIRED_SKILLS and is_adl_skills_root(target.parent):
            retired.append(entry)
            moved = True
        elif target.name in SKILLS and is_adl_skills_root(target.parent):
            if target != SOURCE_ROOT / target.name:
                entry["path"], moved = str(SOURCE_ROOT / target.name), True
    for entry in retired:
        entries.remove(entry)
    rows = []
    if moved and is_link(manifest):
        rows.append(("UNVERIFIED", manifest, None))  # a linked manifest is not rewritten
    elif moved:
        rows.append(("REWRITE", manifest, {"file": json.dumps(data, indent=2) + "\n"}))
    if unknown:
        rows.append(("UNVERIFIED", manifest, None))
    return rows or [("OK", manifest, None)]


def other_skill_folders(home: Path):
    """Skill folders of any other agent that hold ADL links or are themselves a link to an ADL copy."""
    found = set()
    for pattern in (".*/skills", ".*/*/skills", ".config/*/skills"):
        for folder in home.glob(pattern):
            if ".trash" in (part.lower() for part in folder.parts) or not folder.is_dir():
                continue
            try:
                whole = is_link(folder) and is_adl_skills_root(Path(os.path.realpath(folder)))
                if whole or any(adl_skill(path) for path in folder.iterdir()):
                    found.add(folder)
            except OSError:
                continue
    return sorted(found)


def other_content(skills_root: Path):
    """What a checkout's skills folder holds besides ADL skills; moving a link to it would hide these."""
    return sorted(p.name for p in skills_root.iterdir()
                  if p.name not in SKILLS + RETIRED_SKILLS and p.name != ".DS_Store")


def current_state(path: Path):
    """What occupies `path`, in the form stored in an upgrade record."""
    if is_link(path):
        return {"link": os.readlink(path)}
    if path.is_file():
        return {"file": path.read_bytes().decode("utf-8", errors="surrogateescape")}
    return {"other": True} if path.exists() else None


def remove_entry(path: Path) -> None:
    if is_link(path):
        # A junction is removed like an empty directory; the target is not touched.
        path.unlink() if path.is_symlink() else os.rmdir(path)
    elif path.is_file():
        path.unlink()


def set_state(path: Path, state) -> None:
    """Replace a link or alias file that this installer planned to change.
    The new entry is built beside the old one and renamed over it, so a stop does not leave a gap."""
    if state is None:
        remove_entry(path)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}{TEMP_SUFFIX}")
    remove_entry(temp)  # left over from an interrupted run
    if "link" in state:
        make_link(temp, Path(state["link"]))
    else:
        with temp.open("xb") as file:
            file.write(state["file"].encode("utf-8", errors="surrogateescape"))
    # Windows cannot rename over a directory link; rollback restores an entry lost in that gap.
    if os.name == "nt" and is_link(path):
        remove_entry(path)
    os.replace(temp, path)


def write_record(record: Path, data) -> None:
    temp = record.with_name(f".{record.name}{TEMP_SUFFIX}")
    temp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(temp, record)


def unfinished_records(home: Path):
    """Records of an upgrade or rollback that stopped part way."""
    found = []
    for record in sorted((home / ".adl").glob("upgrade-*.json")):
        try:
            status = json.loads(record.read_text(encoding="utf-8")).get("status")
        except (OSError, ValueError, AttributeError):
            status = "unreadable"
        if status not in (None, "applied", "rolled-back"):
            found.append(record)
    return found


def plan_upgrade(home: Path, codex_home: Path, agents, aliases: bool, extra=(), every_agent=False):
    """Return (rows, changes). A row is (state, path); a change is (path, after)."""
    rows, changes = [], []

    def change(state, path, after):
        rows.append((state, path))
        changes.append((path, after))

    # Primary folders receive all ten skills. Others only have their existing ADL links moved.
    folders = [(home / DESTINATIONS[agent], agent, True) for agent in agents]
    folders += [(folder, None, True) for folder in extra]
    if "codex" in agents:
        folders.append((codex_home / "skills", "codex", False))  # where older setups linked Codex skills
    if every_agent:
        folders += [(folder, None, False) for folder in other_skill_folders(home)]
    seen, linked = set(), set()
    for folder, agent, primary in folders:
            if is_link(folder):
                # The whole folder can be a link to a checkout. Move that one link; never edit inside the checkout.
                target = Path(os.path.realpath(folder))
                if target == SOURCE_ROOT or is_adl_skills_root(target) or (primary and not folder.exists()):
                    if folder not in linked:
                        linked.add(folder)
                        if target == SOURCE_ROOT:
                            rows.append(("OK", folder))
                        elif is_adl_skills_root(target) and not other_content(target):
                            change("REPOINT FOLDER", folder, {"link": str(SOURCE_ROOT)})
                        else:
                            rows.append(("BLOCKED", folder))
                    continue
            if os.path.realpath(folder) in seen:
                continue
            seen.add(os.path.realpath(folder))
            names = set(SKILLS) if primary else set()
            if folder.is_dir():
                names |= {p.name for p in folder.iterdir()
                          if p.name in SKILLS or p.name in CLAUDE_ALIASES
                          or (adl_skill(p) and not p.name.endswith(TEMP_SUFFIX))}
            for name in sorted(names):
                path = folder / name
                owned = adl_skill(path)
                if agent == "claude" and name in CLAUDE_ALIASES:
                    if owned == CLAUDE_ALIASES[name]:
                        change("REMOVE LEGACY ALIAS", path, None)
                        aliases = True
                    else:
                        rows.append(("KEPT (not ADL)", path))
                        if is_link(path) and not path.exists():
                            rows[-1] = ("UNVERIFIED", path)
                    continue
                # A link under the user's own name stays under that name and follows its skill.
                skill = name if name in SKILLS else owned
                if skill is None:
                    continue
                if skill in RETIRED_SKILLS:
                    if owned == skill:
                        change("REMOVE RETIRED", path, None)
                    continue  # anything else under that name is the user's own
                source = SOURCE_ROOT / skill
                if not is_link(path) and not path.exists():
                    change("INSTALL", path, {"link": str(source)})
                elif is_link(path) and path.exists() and path.resolve() == source.resolve():
                    rows.append(("OK", path))
                elif owned == skill:
                    change("REPOINT", path, {"link": str(source)})
                else:
                    rows.append(("BLOCKED" if primary else "UNVERIFIED", path))
    if every_agent:
        for state, path, after in plan_antigravity_manifest(home):
            if after is None:
                rows.append((state, path))
            else:
                change(state, path, after)
    if "claude" in agents:
        for alias, skill in CLAUDE_ALIASES.items():
            command = home / ".claude/commands" / f"{alias}.md"
            body = claude_alias_body(skill)
            present = is_link(command) or command.exists()
            if present:
                same = not is_link(command) and command.is_file() and command.read_bytes() == body.encode()
                rows.append(("OK" if same else "KEPT (custom)", command))
            elif aliases:
                change("INSTALL", command, {"file": body})
    return rows, changes


def apply_record(entries, key: str) -> None:
    for entry in entries:
        path = Path(entry["path"])
        if current_state(path) != entry[key]:
            set_state(path, entry[key])


def upgrade(home: Path, codex_home: Path, agents, aliases: bool, apply: bool, extra=(), every_agent=False) -> int:
    pending = unfinished_records(home)
    if pending:
        for record in pending:
            print(f"{'INTERRUPTED':20} {record}")
        print("Nothing changed: run --rollback with this record and --install first, then upgrade again.")
        return 1
    rows, changes = plan_upgrade(home, codex_home, agents, aliases, extra, every_agent)
    for state, path in rows:
        print(f"{state:20} {path}")
        target = Path(os.path.realpath(path))
        if state == "BLOCKED" and is_link(path) and is_adl_skills_root(target) and other_content(target):
            print(f"{'':20} this folder link also holds: {', '.join(other_content(target))}. "
                  "Replace the link with a real folder, copy these into it, then upgrade again.")
    states = {state for state, _ in rows}
    if "BLOCKED" in states:
        print("Nothing changed: move each BLOCKED entry aside, then run the upgrade again.")
        return 1
    if changes and not apply:
        print(f"{len(changes)} change(s) planned. Add --install to apply them.")
        return 1
    if changes:
        entries = [{"path": str(path), "before": current_state(path), "after": after} for path, after in changes]
        record = home / ".adl" / f"upgrade-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%fZ}.json"
        record.parent.mkdir(parents=True, exist_ok=True)
        data = {"version": 1, "status": "applying", "entries": entries}
        write_record(record, data)
        print(f"ROLLBACK RECORD      {record}")
        apply_record(entries, "after")
        write_record(record, {**data, "status": "applied"})
    if "UNVERIFIED" in states:
        print("Incomplete: UNVERIFIED entries were left alone because they are not verifiably ADL links.")
        return 1
    print("Upgrade complete.")
    return 0


def rollback(record: Path, apply: bool) -> int:
    data = json.loads(record.read_text(encoding="utf-8"))
    if data.get("version") != 1:
        raise SystemExit("unsupported upgrade record")
    entries, changed_since = data["entries"], False
    interrupted = data.get("status") in ("applying", "rolling-back")
    for entry in entries:
        path = Path(entry["path"])
        now = current_state(path)
        same = now in (entry["before"], entry["after"])
        # A stopped run can leave a planned entry missing; the record still holds what belongs there.
        same = same or (interrupted and now is None)
        # Windows may report a junction target in another spelling than the one recorded.
        if not same and is_link(path):
            same = any(state and "link" in state and os.path.realpath(path) == os.path.realpath(state["link"])
                       for state in (entry["before"], entry["after"]))
        changed_since |= not same
        print(f"{'RESTORE' if same else 'CHANGED SINCE':20} {path}")
    if changed_since:
        print("Nothing changed: an entry was modified after the upgrade.")
        return 1
    if not apply:
        print("Add --install to restore these entries.")
        return 1
    write_record(record, {**data, "status": "rolling-back"})
    apply_record(entries, "before")
    write_record(record, {**data, "status": "rolled-back"})
    print("Rollback complete.")
    return 0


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
    moves = parser.add_mutually_exclusive_group()
    moves.add_argument(
        "--upgrade", action="store_true",
        help="plan an upgrade of every ADL-owned link and alias from an earlier install; add --install to apply",
    )
    moves.add_argument(
        "--rollback", type=Path, metavar="RECORD",
        help="plan the reversal of an upgrade from its record; add --install to apply",
    )
    parser.add_argument(
        "--skills-dir", type=Path, action="append", default=[],
        help="also check, install or upgrade the ten links in another agent's skills folder (repeatable)",
    )
    parser.add_argument("--home", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()

    agents = tuple(dict.fromkeys(args.agent or DESTINATIONS))
    home = (args.home or Path.home()).expanduser().resolve()
    incomplete = False
    extra = [Path(os.path.abspath(folder.expanduser())) for folder in args.skills_dir]

    if args.rollback:
        return rollback(args.rollback, args.install)
    if args.upgrade:
        # --home is for disposable runs, which must not follow CODEX_HOME to a real folder.
        codex_home = os.environ.get("CODEX_HOME") if args.home is None else None
        codex_home = Path(codex_home).expanduser() if codex_home else home / ".codex"
        return upgrade(home, codex_home, agents, args.claude_aliases, args.install,
                       extra, every_agent=not args.agent)

    for agent, destination in [(agent, home / DESTINATIONS[agent]) for agent in agents] + [("other", f) for f in extra]:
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
