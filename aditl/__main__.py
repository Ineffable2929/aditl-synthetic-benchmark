"""Offline command line entry point."""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path
from .benchmark import export_cases, load_fixtures, parse_json, score_records, summarize, demo_records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ADITL synthetic workflow benchmark")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("export", help="export synthetic cases without expected answers")
    sub.add_parser("demo", help="score two fictional replay lanes (no model calls)")
    score = sub.add_parser("score", help="score local JSONL responses")
    score.add_argument("responses", type=Path)
    args = parser.parse_args(argv)
    try:
        tasks, rubrics = load_fixtures()
        if args.cmd == "export":
            result = export_cases(tasks)
        else:
            if args.cmd == "demo":
                rows = demo_records(tasks, rubrics)
            else:
                with args.responses.open(encoding="utf-8") as infile:
                    scored = score_records(
                        (parse_json(line) for line in infile if line.strip()),
                        tasks, rubrics)
                rows = None
            if rows is not None:
                scored = score_records(rows, tasks, rubrics)
            result = summarize(scored, tasks)
            result["synthetic_replay"] = args.cmd == "demo"
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
        return 0
    except (ValueError, OSError, KeyError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
