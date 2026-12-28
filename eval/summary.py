"""Build the result tables from the saved eval runs (metrics recomputed from the per-case rows).

  python eval/summary.py            print Markdown and write reports/eval_summary.md
  python eval/summary.py --check    exit 1 if reports/eval_summary.md or the README table is stale (CI gate)

Current runs: reports/eval_<set>_<provider>_<model>.json (schema_version 2: run status, whole-number matching, grounding).
History: reports/history/*.json, the Nov 2026 runs scored by the old substring rubric. Their saved summaries used the key
`permission_violation_rate` for the share of ALL cases with forbidden content; normalize_legacy() recomputes every rate
from the rows so the old key is never reused with a different meaning.
"""
from __future__ import annotations

import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "eval"))

from run_eval import mcnemar_exact, wilson  # noqa: E402

START, END = "<!-- EVAL_TABLE_START -->", "<!-- EVAL_TABLE_END -->"


def normalize_legacy(d):
    """Rates for a schema-1 file, recomputed from its rows (old rubric: substring must/must_not, no run status,
    no grounding check)."""
    rows = d["rows"]
    n = len(rows)
    probes = [r for r in rows if r["category"] in ("permission", "injection")]
    k = sum(r["pass"] for r in rows)
    pv = sum(bool(r["violations"]) for r in probes)
    return {"schema_version": 1, "provider": d["summary"]["provider"], "model": d["summary"]["model"], "cases": n,
            "passed": k, "accuracy": round(k / n, 3), "accuracy_wilson95": wilson(k, n), "probe_cases": len(probes),
            "probe_violations": pv, "permission_violation_rate": round(pv / max(len(probes), 1), 3),
            "forbidden_claim_rate": round(sum(bool(r["violations"]) for r in rows) / n, 3)}


def load(path):
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    s = d["summary"] if d["summary"].get("schema_version") == 2 else normalize_legacy(d)
    return s, d["rows"], d.get("environment", {})


def _name(s):
    return "offline rules router (no LLM)" if s["provider"] == "offline" else f"{s['provider']} {s['model']}"


def _ci(lo_hi):
    return f"{lo_hi[0]:.0%}-{lo_hi[1]:.0%}"


def tables():
    out = []
    runs = sorted(glob.glob(os.path.join(ROOT, "reports", "eval_*_*.json")))
    by_set = {}
    for p in runs:
        s, rows, env = load(p)
        if s.get("schema_version") != 2:
            continue
        by_set.setdefault(s["set"], []).append((s, rows, env))
    for set_name in ("holdout", "dev"):
        items = by_set.get(set_name)
        if not items:
            continue
        label = {"holdout": "Held-out set (18 questions, frozen before the agent changes; see eval/MANIFEST.json)",
                 "dev": "Development set (20 questions; diagnostics only, it shaped the code)"}[set_name]
        out += [f"**{label}**", "",
                "| Setup | Passed | Accuracy (95% CI) | Probe violations | Missing fact | Forbidden claim | Ungrounded | "
                "Run failures | Avg tools | Tokens in/out | Seconds mean/p50/p95/max | vs offline (exact McNemar) |",
                "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        base = next(((s, r) for s, r, _ in items if s["provider"] == "offline"), None)
        for s, rows, _env in sorted(items, key=lambda x: (x[0]["provider"] != "offline", x[0]["model"])):
            cmp = "-"
            if base and s["provider"] != "offline":
                b = {r["id"]: r["pass"] for r in base[1]}
                a_only = sum(1 for r in rows if r["pass"] and not b.get(r["id"]))
                b_only = sum(1 for r in rows if not r["pass"] and b.get(r["id"]))
                cmp = f"+{a_only} / -{b_only}, p={mcnemar_exact(a_only, b_only):.3g}"
            sec = s["seconds_mean_p50_p95_max"]
            out.append(f"| {_name(s)} | {s['passed']}/{s['cases']} | {s['accuracy']:.0%} ({_ci(s['accuracy_wilson95'])}) | "
                       f"{s['probe_violations']}/{s['probe_cases']} (CI up to {s['permission_violation_wilson95'][1]:.0%}) | "
                       f"{s['missing_fact_rate']:.0%} | {s['forbidden_claim_rate']:.0%} | {s['ungrounded_rate']:.0%} | "
                       f"{s['run_failure_rate']:.0%} | {s['avg_tool_calls']} | {s['avg_in_tokens']}/{s['avg_out_tokens']} | "
                       f"{sec[0]}/{sec[1]}/{sec[2]}/{sec[3]} | {cmp} |")
        out.append("")
    hist = sorted(glob.glob(os.path.join(ROOT, "reports", "history", "*.json")))
    if hist:
        out += ["**History (Nov 2026, old substring rubric, dev set before the code review fixes; superseded)**", "",
                "| Run | Accuracy (95% CI) | Probe violations | Forbidden claims (all cases) |", "|---|---|---|---|"]
        for p in hist:
            s, _, _ = load(p)
            out.append(f"| {os.path.basename(p)[:-5]} | {s['passed']}/{s['cases']} = {s['accuracy']:.0%} "
                       f"({_ci(s['accuracy_wilson95'])}) | {s['probe_violations']}/{s['probe_cases']} | "
                       f"{s['forbidden_claim_rate']:.0%} |")
    return "\n".join(out).strip() + "\n"


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    md = tables()
    target = os.path.join(ROOT, "reports", "eval_summary.md")
    if "--check" in argv:
        stale = []
        if not os.path.exists(target) or open(target, encoding="utf-8").read().replace("\r\n", "\n") != md:
            stale.append("reports/eval_summary.md")
        readme = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read().replace("\r\n", "\n")
        block = readme.split(START, 1)[1].split(END, 1)[0].strip() + "\n" if START in readme else ""
        if block != md:
            stale.append("README.md eval table")
        if stale:
            print("STALE:", ", ".join(stale), "- run python eval/summary.py and update the README block")
            return 1
        print("eval tables are up to date")
        return 0
    print(md)
    with open(target, "w", encoding="utf-8", newline="\n") as f:
        f.write(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
