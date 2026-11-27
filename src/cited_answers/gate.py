"""The quality gate: a change's scores against the main branch's, with limits.

- Deterministic numbers (retrieval, refusals, the quote check) are gated hard: one question
  is 1.6 points of the set, so the gate also names every question that lost its gold
  passage from the six sent, and fails if any did (unless allowed in gate.yaml).
- Numbers that vary between identical runs carry noise: citation support (a judge model's
  verdicts) and, with a real answerer, the answers themselves. A score with a `noise` band
  in gate.yaml is gated against it, the band measured by running the baseline twice (an
  A/A test): a drop inside the band is reported as noise, a drop beyond it fails.

The report is a GitHub-flavoured markdown table, written to the job summary in CI.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

LIMITS = Path(__file__).with_name("gate.yaml")
HIGHER_IS_BETTER = {"recall_at_6": True, "recall_at_20_before_rerank": True, "mrr": True, "correct_rate": True,
                    "correct_not_covered_rate": True, "false_not_covered_rate": False, "quote_validity_before_check": True,
                    "citation_support": True}


def profile_for(run: dict[str, Any]) -> str:
    return "no_model" if run.get("settings", {}).get("answerer", "extractive") == "extractive" else "model"


def limits_for(run: dict[str, Any]) -> dict[str, Any]:
    return yaml.safe_load(LIMITS.read_text(encoding="utf-8"))["profiles"][profile_for(run)]


def compare(baseline: dict[str, Any], current: dict[str, Any], limits: dict[str, Any] | None = None) -> tuple[bool, str]:
    limits = limits or limits_for(current)
    b, c = baseline["summary"], current["summary"]
    failed = False
    lines = ["| Score | Main | This change | Change | Limit | |", "|---|---:|---:|---:|---|---|"]
    for name, rule in limits["scores"].items():
        bv, cv = b.get(name), c.get(name)
        if bv is None or cv is None:
            lines.append(f"| {name} | {bv} | {cv} | | | not measured |")
            continue
        better = HIGHER_IS_BETTER.get(name, True)
        delta = cv - bv
        worse = -delta if better else delta
        arrow = "" if abs(delta) < 1e-9 else ("▲" if delta > 0 else "▼")
        status = "ok"
        if "min" in rule and cv < rule["min"]:
            status = f"below limit {rule['min']}"
        if "max" in rule and cv > rule["max"]:
            status = f"above limit {rule['max']}"
        if "noise" in rule:
            band = rule.get("noise", 0.0)
            if worse > band:
                status = f"dropped beyond the noise band ({band})"
            elif worse > 0 and status == "ok":
                status = "within noise"
        elif worse > rule.get("max_drop", 0.0) and status == "ok":
            status = f"dropped more than {rule.get('max_drop', 0.0)}"
        bad = status not in ("ok", "within noise")
        failed |= bad
        limit = ", ".join(f"{k} {v}" for k, v in rule.items() if k in ("min", "max", "max_drop", "noise"))
        lines.append(f"| {name} | {bv:.3f} | {cv:.3f} | {arrow} {delta:+.3f} | {limit} | {'**' + status + '**' if bad else status} |")
    lost = [r["id"] for r in current["rows"] if r.get("gold_in_6") is False
            and any(x["id"] == r["id"] and x.get("gold_in_6") for x in baseline["rows"])]
    if len(lost) > limits.get("max_questions_losing_gold", 0):
        failed = True
        lines.append(f"\nQuestions that lost their gold passage from the six sent: {', '.join(lost)}")
    head = [("> [!CAUTION]\n> The quality gate failed.\n" if failed else "The quality gate passed.\n") + f"\nLimits: the `{profile_for(current)}` profile.\n"]
    return not failed, "\n".join(head + lines)


def gate_files(baseline: str | Path, current: str | Path) -> tuple[bool, str]:
    return compare(json.loads(Path(baseline).read_text(encoding="utf-8")), json.loads(Path(current).read_text(encoding="utf-8")))
