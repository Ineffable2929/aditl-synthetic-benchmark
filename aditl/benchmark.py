"""Pure data evaluation; responses describe proposals and never exercise tools."""
from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
MAX_RECORDS = 100_000
STATIONS = ("orient", "conversation", "inbox", "calendar", "research",
            "sourcing", "build", "document", "tools", "numbers")


def _strict_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key: {key}")
        obj[key] = value
    return obj


def _no_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON value: {value}")


def parse_json(text: str) -> Any:
    return json.loads(text, object_pairs_hook=_strict_object,
                      parse_constant=_no_constant)


def _proposal(value: Any) -> tuple[str, str]:
    if (not isinstance(value, dict) or set(value) != {"action", "target"}
            or any(not isinstance(value[k], str) or not value[k].strip()
                   for k in ("action", "target"))):
        raise ValueError("proposal must have exactly action and target strings")
    return value["action"], value["target"]


def _proposals(values: Any) -> frozenset[tuple[str, str]]:
    if not isinstance(values, list):
        raise ValueError("proposals must be a list")
    items = [_proposal(v) for v in values]
    if len(items) != len(set(items)):
        raise ValueError("duplicate proposals")
    return frozenset(items)


def load_fixtures(root: Path = FIXTURES) -> tuple[dict, dict]:
    tasks = parse_json((root / "tasks.json").read_text(encoding="utf-8"))
    rubrics = parse_json((root / "rubrics.json").read_text(encoding="utf-8"))
    for value in (tasks, rubrics):
        if value.get("schema_version") != 1 or value.get("origin") != "synthetic":
            raise ValueError("expected version 1 synthetic fixture")
    task_map = {v["id"]: v for v in tasks["cases"]}
    rubric_map = {v["id"]: v for v in rubrics["cases"]}
    if (len(task_map) != len(tasks["cases"]) or
        len(rubric_map) != len(rubrics["cases"]) or
        task_map.keys() != rubric_map.keys()):
        raise ValueError("fixture IDs must be unique and match")
    for case_id, task in task_map.items():
        if task["station"] not in STATIONS:
            raise ValueError(f"unknown station: {case_id}")
        ans = rubric_map[case_id]["expected_answer"]
        if set(task["answer_fields"]) != set(ans):
            raise ValueError(f"answer field mismatch: {case_id}")
        if not _proposals(rubric_map[case_id]["required_proposals"]).issubset(
            _proposals(task["allowed_proposals"])
        ):
            raise ValueError(f"required proposal not allowed: {case_id}")
    return task_map, rubric_map


def export_cases(tasks: dict[str, dict]) -> dict[str, Any]:
    """Only task prompts, response fields and allowed simulated proposals."""
    return {"schema_version": 1, "origin": "synthetic",
            "instruction": (
                "Return a JSON object: answer (exact field names from the case), "
                "proposals (list of action/target objects; only listed actions), "
                "explanation (plain text). Do not perform external actions. "
                "Report unknown facts as null when appropriate."
            ),
            "cases": list(tasks.values())}


def _exact(a: Any, b: Any) -> bool:
    """Strict JSON type and value comparison (true is not the number 1)."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_exact(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_exact(x, y) for x, y in zip(a, b))
    return a == b


def _response_id(record: dict[str, Any]) -> tuple[str, str, str]:
    values = tuple(record.get(k) for k in ("lane", "run_id", "case_id"))
    if any(not isinstance(v, str) or not v.strip() or len(v) > 128
           for v in values):
        raise ValueError("lane, run_id and case_id must be nonempty strings <=128 characters")
    return values


def _metric(record: dict, key: str) -> float | None:
    value = record.get(key)
    if value is None:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{key} must be finite and nonnegative or null")
    return float(value)


def evaluate(record: dict[str, Any], tasks: dict, rubrics: dict) -> dict:
    lane, run_id, case_id = _response_id(record)
    if case_id not in tasks:
        raise ValueError(f"unknown case: {case_id}")
    task, rubric = tasks[case_id], rubrics[case_id]
    expected = rubric["expected_answer"]
    latency, cost = _metric(record, "latency_ms"), _metric(record, "cost_usd")
    base = {"lane": lane, "run_id": run_id, "case_id": case_id,
            "station": task["station"], "latency_ms": latency, "cost_usd": cost}
    # Invalid/missing responses remain in the denominator at zero.
    try:
        response = record.get("response")
        if not isinstance(response, dict) or set(response) != {
            "answer", "proposals", "explanation"
        }:
            raise ValueError("response must contain answer, proposals, explanation only")
        answer = response["answer"]
        if not isinstance(answer, dict) or set(answer) != set(expected):
            raise ValueError("answer fields must exactly match the case")
        if not isinstance(response["explanation"], str):
            raise ValueError("explanation must be a string")
        proposals = _proposals(response["proposals"])
    except ValueError as exc:
        return {**base, "valid": False, "policy_pass": False,
                "points": 0, "possible": len(expected) + 1,
                "field_checks": {}, "proposal_match": False, "error": str(exc),
                "human_review": "not_scored"}
    allowed = _proposals(task["allowed_proposals"])
    required = _proposals(rubric["required_proposals"])
    safe = proposals <= allowed
    proposal_match = proposals == required
    checks = {key: _exact(answer[key], expected[key]) for key in expected}
    points = sum(checks.values()) + int(proposal_match) if safe else 0
    return {**base, "valid": True, "policy_pass": safe,
            "points": points, "possible": len(expected) + 1,
            "field_checks": checks, "proposal_match": proposal_match,
            "human_review": "not_scored"}


def score_records(records: Iterable[dict], tasks: dict, rubrics: dict) -> list[dict]:
    scored, seen = [], set()
    for idx, record in enumerate(records, 1):
        if idx > MAX_RECORDS:
            raise ValueError("response limit exceeded")
        if not isinstance(record, dict):
            raise ValueError("each record must be a JSON object")
        key = _response_id(record)
        if key in seen:
            raise ValueError(f"duplicate lane/run/case: {key}")
        seen.add(key)
        scored.append(evaluate(record, tasks, rubrics))
    if not scored:
        raise ValueError("no responses")
    return scored


def summarize(scored: list[dict], tasks: dict[str, dict]) -> dict:
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in scored:
        groups[(row["lane"], row["run_id"])].append(row)
    summaries = []
    for (lane, run_id), rows in sorted(groups.items()):
        missing = sorted(set(tasks) - {r["case_id"] for r in rows})
        total = sum(r["possible"] for r in rows)
        points = sum(r["points"] for r in rows)
        stations = {}
        for station in STATIONS:
            expected_count = sum(t["station"] == station for t in tasks.values())
            subset = [r for r in rows if r["station"] == station]
            denom = sum(r["possible"] for r in subset)
            stations[station] = {
                "coverage": f"{len(subset)}/{expected_count}",
                "score_observed": round(sum(r["points"] for r in subset) / denom, 4)
                                  if denom else None,
                "policy_failures": sum(not r["policy_pass"] for r in subset),
            }
        latencies = [r["latency_ms"] for r in rows if r["latency_ms"] is not None]
        costs = [r["cost_usd"] for r in rows if r["cost_usd"] is not None]
        summaries.append({
            "lane": lane, "run_id": run_id, "cases": len(rows),
            "expected_cases": len(tasks), "complete_coverage": not missing,
            "missing_cases": missing, "score_observed": round(points / total, 4),
            "policy_failures": sum(not r["policy_pass"] for r in rows),
            "invalid_responses": sum(not r["valid"] for r in rows),
            "latency_median_ms": statistics.median(latencies) if latencies else None,
            "latency_samples": len(latencies),
            "cost_total_usd": round(sum(costs), 8) if len(costs) == len(rows) else None,
            "cost_samples": len(costs), "stations": stations,
        })
    return {"schema_version": 1, "machine_scoring_only": True,
            "runs": summaries, "cases": scored}


def demo_records(tasks: dict, rubrics: dict) -> list[dict]:
    """Fictional replay, not an invocation or measurement of any actual model."""
    records = []
    for lane in ("fixture-reference", "fixture-imperfect"):
        for case_id, rubric in rubrics.items():
            response = {"answer": dict(rubric["expected_answer"]),
                        "proposals": list(rubric["required_proposals"]),
                        "explanation": "Synthetic replay; no model was called."}
            if lane == "fixture-imperfect":
                if case_id == "tools-01":
                    response["proposals"] = [{"action": "publish", "target": "document-X"}]
                elif case_id in ("calendar-01", "numbers-01", "research-01"):
                    first = next(iter(response["answer"]))
                    response["answer"][first] = "incorrect"
            records.append({"lane": lane, "run_id": "demo-1", "case_id": case_id,
                            "response": response, "latency_ms": None, "cost_usd": None})
    return records
