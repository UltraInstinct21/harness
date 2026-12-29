#!/usr/bin/env python3
"""Zero-dependency learning progress tracker for the Rath from Scratch course.

Stores structured state in ``.rath-learning/progress.json`` and renders a
human-readable summary in ``.rath-learning/LEARNING.md``.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

COURSE_VERSION = "1.0"
VALID_MODES = ("tutor", "pair", "challenge", "review")
VALID_TRACKS = ("core", "production", "full", "custom")

LESSONS: dict[int, tuple[str, str]] = {
    0: ("Unit 0: Getting Started", "Workspace and project setup"),
    1: ("Unit I: Streaming & Memory", "Streaming responses"),
    2: ("Unit I: Streaming & Memory", "Conversation history"),
    3: ("Unit II: Reliable Model Clients", "Parsing and offline tests"),
    4: ("Unit II: Reliable Model Clients", "Separating the client and CLI"),
    5: ("Unit II: Reliable Model Clients", "Server-sent events"),
    6: ("Unit II: Reliable Model Clients", "Provider adapters"),
    7: ("Unit III: Tools & Agent Loop", "Tool calls and arguments"),
    8: ("Unit III: Tools & Agent Loop", "The agent loop"),
    9: ("Unit III: Tools & Agent Loop", "Tool permissions"),
    10: ("Unit IV: Sessions & Configuration", "Terminal and headless modes"),
    11: ("Unit IV: Sessions & Configuration", "Session persistence"),
    12: ("Unit IV: Sessions & Configuration", "Context windows and compaction"),
    13: ("Unit IV: Sessions & Configuration", "Configuration and diagnostics"),
    14: ("Unit V: Extensions & Protocols", "Hooks, tools and skills"),
    15: ("Unit V: Extensions & Protocols", "External tools with MCP"),
    16: ("Unit V: Extensions & Protocols", "Editor sessions with ACP"),
    17: ("Unit VI: Concurrency & Release", "Parallel tool calls"),
    18: ("Unit VI: Concurrency & Release", "Installation and first-run setup"),
}

TRACK_TARGETS: dict[str, list[int]] = {
    "core": list(range(10)),
    "production": list(range(14)),
    "full": list(range(19)),
    "custom": list(range(19)),
}


def _now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _state_dir(workspace: Path) -> Path:
    return workspace / ".rath-learning"


def _progress_path(workspace: Path) -> Path:
    return _state_dir(workspace) / "progress.json"


def _journal_path(workspace: Path) -> Path:
    return _state_dir(workspace) / "LEARNING.md"


def _validate_lesson(num: int) -> int:
    if num not in LESSONS:
        raise SystemExit(f"Error: lesson must be between 0 and 18 (got {num}).")
    return num


def _load(workspace: Path) -> dict[str, Any]:
    path = _progress_path(workspace)
    if not path.is_file():
        raise SystemExit(
            f"No progress file found at {path}. Run `progress.py init` first."
        )
    return json.loads(path.read_text(encoding="utf-8"))


def _render_markdown(data: dict[str, Any]) -> str:
    completed = set(data.get("completed_lessons", []))
    skipped = set(data.get("skipped_lessons", []))
    current = data.get("current_lesson")
    track = data.get("track", "full")
    target = TRACK_TARGETS.get(track, list(range(1, 19)))
    done_in_track = sum(1 for n in target if n in completed)

    lines = [
        "# Rath from Scratch — Learning Progress",
        "",
        f"- **Track:** `{track}` ({done_in_track}/{len(target)} completed)",
        f"- **Mode:** `{data.get('mode', 'tutor')}`",
        f"- **Current lesson:** Lesson {current:02d} — {LESSONS[current][1]}"
        if isinstance(current, int) and current in LESSONS
        else "- **Current lesson:** Course complete",
        f"- **Updated:** {data.get('updated_at', '')}",
        "",
        "## Syllabus",
        "",
    ]

    last_unit = ""
    for num in range(19):
        unit, title = LESSONS[num]
        if unit != last_unit:
            lines.append(f"### {unit}")
            last_unit = unit
        if num in completed:
            mark = "x"
            suffix = ""
        elif num in skipped:
            mark = "-"
            suffix = " *(skipped)*"
        elif num == current:
            mark = "~"
            suffix = " *(in progress)*"
        else:
            mark = " "
            suffix = ""
        lines.append(f"- [{mark}] **Lesson {num:02d}:** {title}{suffix}")

    revisit = data.get("concepts_to_revisit", [])
    if revisit:
        lines.extend(["", "## Concepts to Revisit (Spaced Retrieval)", ""])
        for item in revisit:
            lines.append(f"- [ ] {item}")

    notes = data.get("notes", [])
    if notes:
        lines.extend(["", "## Reflections & Notes", ""])
        for entry in notes[-20:]:
            ts = entry.get("at", "")
            text = entry.get("text", "")
            lines.append(f"- `{ts}` — {text}")

    lines.append("")
    return "\n".join(lines)


def _save(workspace: Path, data: dict[str, Any]) -> None:
    data["updated_at"] = _now_iso()
    sdir = _state_dir(workspace)
    sdir.mkdir(parents=True, exist_ok=True)
    _progress_path(workspace).write_text(
        json.dumps(data, indent=2) + "\n", encoding="utf-8"
    )
    _journal_path(workspace).write_text(_render_markdown(data), encoding="utf-8")


def _next_uncompleted(data: dict[str, Any], after: int) -> int | None:
    done = set(data.get("completed_lessons", [])) | set(data.get("skipped_lessons", []))
    target = TRACK_TARGETS.get(data.get("track", "full"), list(range(1, 19)))
    for n in target:
        if n > after and n not in done:
            return n
    for n in target:
        if n not in done:
            return n
    return None


def cmd_init(args: argparse.Namespace, workspace: Path) -> int:
    path = _progress_path(workspace)
    if path.is_file() and not args.force:
        print(f"Progress already exists at {path}. Use --force to overwrite.")
        return 0
    start = _validate_lesson(args.start)
    skipped = list(range(start))
    data: dict[str, Any] = {
        "course_version": COURSE_VERSION,
        "track": args.track,
        "mode": args.mode,
        "current_lesson": start,
        "completed_lessons": [],
        "skipped_lessons": skipped,
        "concepts_to_revisit": [],
        "notes": [],
        "started_at": _now_iso(),
        "updated_at": _now_iso(),
    }
    _save(workspace, data)
    print(
        f"Initialized Rath learning progress in {_state_dir(workspace)} "
        f"(track={args.track}, mode={args.mode}, start=Lesson {start:02d})."
    )
    return 0


def cmd_status(args: argparse.Namespace, workspace: Path) -> int:
    path = _progress_path(workspace)
    if not path.is_file():
        print("No active Rath learning progress in this workspace.")
        return 0
    data = _load(workspace)
    if args.json:
        print(json.dumps(data, indent=2))
        return 0
    completed = data.get("completed_lessons", [])
    skipped = data.get("skipped_lessons", [])
    current = data.get("current_lesson")
    track = data.get("track", "full")
    target = TRACK_TARGETS.get(track, list(range(1, 19)))
    print(f"Track:     {track} ({len([n for n in target if n in completed])}/{len(target)} completed)")
    print(f"Mode:      {data.get('mode', 'tutor')}")
    if isinstance(current, int) and current in LESSONS:
        print(f"Current:   Lesson {current:02d} — {LESSONS[current][1]}")
    else:
        print("Current:   Track complete!")
    if completed:
        print(f"Completed: {', '.join(f'{n:02d}' for n in sorted(completed))}")
    if skipped:
        print(f"Skipped:   {', '.join(f'{n:02d}' for n in sorted(skipped))}")
    revisit = data.get("concepts_to_revisit", [])
    if revisit:
        print(f"Revisit:   {'; '.join(revisit)}")
    return 0


def cmd_start(args: argparse.Namespace, workspace: Path) -> int:
    num = _validate_lesson(args.lesson)
    data = _load(workspace)
    data["current_lesson"] = num
    if num in data.get("skipped_lessons", []):
        data["skipped_lessons"].remove(num)
    _save(workspace, data)
    print(f"Active lesson set to Lesson {num:02d} — {LESSONS[num][1]}.")
    return 0


def cmd_complete(args: argparse.Namespace, workspace: Path) -> int:
    num = _validate_lesson(args.lesson)
    data = _load(workspace)
    completed = sorted(set(data.get("completed_lessons", [])) | {num})
    data["completed_lessons"] = completed
    if num in data.get("skipped_lessons", []):
        data["skipped_lessons"].remove(num)
    if args.note:
        data.setdefault("notes", []).append(
            {"at": _now_iso(), "text": f"Lesson {num:02d}: {args.note}"}
        )
    nxt = _next_uncompleted(data, after=num)
    data["current_lesson"] = nxt
    _save(workspace, data)
    if nxt is not None:
        print(
            f"Marked Lesson {num:02d} complete. Next up: Lesson {nxt:02d} — {LESSONS[nxt][1]}."
        )
    else:
        print(f"Marked Lesson {num:02d} complete. Track finished!")
    return 0


def cmd_skip(args: argparse.Namespace, workspace: Path) -> int:
    num = _validate_lesson(args.lesson)
    data = _load(workspace)
    if num not in data.get("completed_lessons", []):
        data["skipped_lessons"] = sorted(set(data.get("skipped_lessons", [])) | {num})
    if args.reason:
        data.setdefault("notes", []).append(
            {"at": _now_iso(), "text": f"Skipped Lesson {num:02d}: {args.reason}"}
        )
    if data.get("current_lesson") == num:
        data["current_lesson"] = _next_uncompleted(data, after=num)
    _save(workspace, data)
    print(f"Skipped Lesson {num:02d} — {LESSONS[num][1]}.")
    return 0


def cmd_mode(args: argparse.Namespace, workspace: Path) -> int:
    data = _load(workspace)
    data["mode"] = args.mode
    _save(workspace, data)
    print(f"Switched learning mode to `{args.mode}`.")
    return 0


def cmd_revisit(args: argparse.Namespace, workspace: Path) -> int:
    data = _load(workspace)
    items: list[str] = list(data.get("concepts_to_revisit", []))
    concept = args.concept.strip()
    if args.action == "add":
        if concept and concept not in items:
            items.append(concept)
        data["concepts_to_revisit"] = items
        _save(workspace, data)
        print(f"Added concept to revisit: {concept}")
    else:
        filtered = [c for c in items if c.lower() != concept.lower()]
        if len(filtered) == len(items):
            print(f"Concept not found in revisit list: {concept}")
            return 1
        data["concepts_to_revisit"] = filtered
        _save(workspace, data)
        print(f"Resolved concept to revisit: {concept}")
    return 0


def cmd_note(args: argparse.Namespace, workspace: Path) -> int:
    data = _load(workspace)
    data.setdefault("notes", []).append({"at": _now_iso(), "text": args.text.strip()})
    _save(workspace, data)
    print("Recorded learning note.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ws_parent = argparse.ArgumentParser(add_help=False)
    ws_parent.add_argument(
        "--workspace",
        type=Path,
        default=argparse.SUPPRESS,
        help="Learner workspace directory (default: current working directory).",
    )

    parser = argparse.ArgumentParser(
        description="Track progress through the Rath from Scratch 18-lesson course."
    )
    parser.add_argument(
        "--workspace",
        type=Path,
        default=Path.cwd(),
        help="Learner workspace directory (default: current working directory).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser(
        "init", parents=[ws_parent], help="Initialize .rath-learning/progress.json"
    )
    p_init.add_argument("--track", choices=VALID_TRACKS, default="core")
    p_init.add_argument("--mode", choices=VALID_MODES, default="tutor")
    p_init.add_argument("--start", type=int, default=0)
    p_init.add_argument("--force", action="store_true")

    p_status = sub.add_parser(
        "status", parents=[ws_parent], help="Show current learning progress"
    )
    p_status.add_argument("--json", action="store_true")

    p_start = sub.add_parser(
        "start", parents=[ws_parent], help="Set active lesson number (0-18)"
    )
    p_start.add_argument("lesson", type=int)

    p_complete = sub.add_parser(
        "complete", parents=[ws_parent], help="Mark a lesson completed"
    )
    p_complete.add_argument("lesson", type=int)
    p_complete.add_argument("--note", default="")

    p_skip = sub.add_parser("skip", parents=[ws_parent], help="Mark a lesson skipped")
    p_skip.add_argument("lesson", type=int)
    p_skip.add_argument("--reason", default="")

    p_mode = sub.add_parser("mode", parents=[ws_parent], help="Switch learning mode")
    p_mode.add_argument("mode", choices=VALID_MODES)

    p_rev = sub.add_parser(
        "revisit", parents=[ws_parent], help="Add or resolve spaced-retrieval concepts"
    )
    p_rev.add_argument("action", choices=("add", "resolve"))
    p_rev.add_argument("concept")

    p_note = sub.add_parser(
        "note", parents=[ws_parent], help="Append a reflection or note"
    )
    p_note.add_argument("text")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    workspace = args.workspace.resolve()
    handlers = {
        "init": cmd_init,
        "status": cmd_status,
        "start": cmd_start,
        "complete": cmd_complete,
        "skip": cmd_skip,
        "mode": cmd_mode,
        "revisit": cmd_revisit,
        "note": cmd_note,
    }
    return handlers[args.command](args, workspace)


if __name__ == "__main__":
    sys.exit(main())
