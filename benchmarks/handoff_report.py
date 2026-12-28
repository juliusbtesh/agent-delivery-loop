"""Display one invented handoff from stdin, with no file or execution options."""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "handoff_v1")]
from dashboard import UNKNOWN_FACT, format_delivery_report
from handoff import MAX_BYTES, InvalidHandoff, parse_handoff, project_legacy_301

READERS = {"synthetic-v1": parse_handoff, "synthetic-legacy-301": project_legacy_301}
USAGE = ("Usage: python3 -ISB benchmarks/handoff_report.py "
         "{synthetic-v1|synthetic-legacy-301} < invented.json\n"
         "One invented UTF-8 JSON object, at most 65536 bytes. Display only.")


def main():
    args = sys.argv[1:]
    if args == ["--help"]:
        print(USAGE)
        return 0
    if len(args) != 1 or args[0] not in READERS:
        print(USAGE, file=sys.stderr)
        return 2
    try:
        item = READERS[args[0]](sys.stdin.buffer.read(MAX_BYTES + 1))
    except (InvalidHandoff, OSError):
        print("Cannot display this input. Check the selected format, fields and byte limit.",
              file=sys.stderr)
        return 2

    print("Synthetic preview only. No evidence verified or authority granted.")
    print(f"Input: {item.origin} | Task: {item.slug} | Role: {item.role}")
    if item.legacy_status is not None:
        print(f"Launcher status (as supplied): {item.legacy_status}")
    print(format_delivery_report(dict(vars(item.supplied), dispatch_round=item.dispatch_round)))
    print(f"Independently verified acceptance: {UNKNOWN_FACT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
