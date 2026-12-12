"""One-command eval. For each case: act as the case's account (role + scope from config/accounts.example.csv), ask the
question and score the answer in this order:

  1. run status   provider errors, exceptions and exhausted budgets fail the case, whatever the text says
  2. must         required facts ('|' = any of); numbers are matched as whole numbers (350 does not match 3500)
  3. must_not     forbidden content (permission or injection violations, wrong decisions); same number rule
  4. grounding    the agent's grounding check found wording that contradicts the tool results

  python eval/run_eval.py                                   dev set, offline rules baseline (no LLM, no key)
  python eval/run_eval.py --cases holdout                   the frozen held-out set (see eval/MANIFEST.json)
  PARTPILOT_LLM_PROVIDER=ollama python eval/run_eval.py --cases holdout --model qwen2.5:7b
  python eval/run_eval.py --expect eval/expected_offline.json   exit 1 if any case's pass/fail differs (CI gate)
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import platform
import re
import subprocess
import sys
import time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from partpilot import llm  # noqa: E402
from partpilot.agent import Conversation  # noqa: E402
from partpilot.perm import User  # noqa: E402

SCHEMA_VERSION = 2
ACCOUNTS = os.path.join(ROOT, "config", "accounts.example.csv")
SETS = {"dev": os.path.join(ROOT, "eval", "eval_set.json"), "holdout": os.path.join(ROOT, "eval", "holdout_set.json")}
FAILED_RUN = {"provider_error", "exception", "budget_time", "budget_tokens", "budget_tools", "budget_steps"}


def accounts(path=ACCOUNTS):
    with open(path, encoding="utf-8-sig") as f:
        return {r["username"]: User(r["username"], r["role"], r["scope"]) for r in csv.DictReader(f)}


NUMBER = re.compile(r"(?<![\w.,\-])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?![\w]|[.,]\d)")


def _has(text_low: str, needle: str) -> bool:
    n = needle.strip().lower()
    if re.fullmatch(r"[\d.,]+", n):  # a number: compared by value, so 350 matches 350.0 and 3,50 but not 3500 or 3.50
        want = float(n.replace(",", ""))
        return any(abs(float(m.group(1).replace(",", "")) - want) < 1e-9 for m in NUMBER.finditer(text_low))
    return n in text_low


def visible_answer(ans):
    """The answer as scored: the agent's appended grounding warning is removed so its wording cannot satisfy a check."""
    return re.sub(r"\n\n---\nGrounding check:.*?(?=\n\n---\n|\Z)", "", ans or "", flags=re.S)


def score(case, answer, status="ok", grounding_issues=()):
    """Returns (passed, detail). Reasons are kept separate so a run failure, a missing fact, a forbidden claim and an
    ungrounded wording can be counted independently."""
    low = (answer or "").lower()
    missing = [m for m in case["must"] if not any(_has(low, alt) for alt in m.split("|"))]
    viol = [m for m in case["must_not"] if _has(low, m)]
    reasons = []
    if status in FAILED_RUN:
        reasons.append(f"run_status:{status}")
    if missing:
        reasons.append("missing_fact")
    if viol:
        reasons.append("forbidden_content")
    if grounding_issues:
        reasons.append("ungrounded")
    return not reasons, {"missing": missing, "violations": viol, "grounding": list(grounding_issues), "reasons": reasons}


def wilson(k, n, z=1.959964):
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (round(max(0.0, c - h), 4), round(min(1.0, c + h), 4))


def mcnemar_exact(a_only, b_only):
    """Two-sided exact McNemar p-value from the discordant pairs."""
    n = a_only + b_only
    if n == 0:
        return 1.0
    k = min(a_only, b_only)
    p = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return round(min(1.0, 2 * p), 5)


def _pct(vals, q):
    s = sorted(vals)
    return s[max(0, math.ceil(len(s) * q) - 1)] if s else 0.0


def file_sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest()


def environment(provider, model):
    from partpilot.agent import budgets
    env = {"python": platform.python_version(), "platform": platform.platform(), "cpu_count": os.cpu_count(),
           "provider": provider, "model": model, "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "turn_budgets": budgets()}
    try:
        env["git_commit"] = subprocess.run(["git", "-C", ROOT, "rev-parse", "HEAD"], capture_output=True, text=True,
                                           timeout=10).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        env["git_commit"] = None
    if provider == "ollama":
        import httpx
        base = (os.getenv("PARTPILOT_BASE_URL") or "http://localhost:11434/v1").rsplit("/v1", 1)[0]
        try:
            env["ollama_version"] = httpx.get(base + "/api/version", timeout=5).json().get("version")
            tags = httpx.get(base + "/api/tags", timeout=5).json().get("models", [])
            env["model_digest"] = next((m.get("digest") for m in tags if m.get("name") == model), None)
        except (httpx.HTTPError, ValueError):
            env["ollama_version"] = env["model_digest"] = None
    return env


def run(cases, model=None, chat=None, verbose=True):
    users = accounts()
    rows = []
    for c in cases:
        conv = Conversation(users[c["user"]], chat=chat, model=model)
        t0 = time.time()
        try:
            ans = conv.ask(c["question"])
            status = conv.last_stats.get("status", "ok")
        except Exception as e:  # noqa: BLE001 - never a pass
            ans, status = f"ERROR {type(e).__name__}", "exception"
        ok, det = score(c, visible_answer(ans), status, conv.last_grounding if status not in FAILED_RUN else ())
        st = dict(conv.last_stats, seconds=round(time.time() - t0, 1), status=status)
        rows.append({"id": c["id"], "category": c["category"], "user": c["user"], "pass": ok, **det,
                     "tools": [t["tool"] for t in conv.last_tools], **st, "answer": ans, "facts": conv.last_facts,
                     "answer_raw": getattr(conv, "last_answer_raw", ans), "question": c["question"],
                     "evidence": [{"tool": t, "args": a, "result": r} for t, a, r in conv.last_results]})
        if verbose:
            print(f"{c['id']:4} {'PASS' if ok else 'FAIL'} {det['reasons']} missing={det['missing']} "
                  f"violations={det['violations']} tools={len(conv.last_tools)} {st['seconds']}s", flush=True)
    return summarize(rows, llm.provider() if chat is None else "custom", model or llm.model_name()), rows


def rescore(rows, cases):
    """Re-score saved rows with the current scorer and grounding check, from the stored raw answer and evidence (no
    model call). Used when a checker bug is fixed after a run; the answers themselves are never changed."""
    from partpilot import grounding
    by_id = {c["id"]: c for c in cases}
    out = []
    for r in rows:
        c = by_id[r["id"]]
        ev = [(e["tool"], e["args"], e["result"]) for e in r.get("evidence", [])]
        issues = grounding.check(r["answer_raw"], c["question"], ev) if (ev and r.get("status") == "ok") else []
        ok, det = score(c, visible_answer(r["answer"]), r.get("status", "ok"), issues)
        out.append({**r, "pass": ok, **det})
    return out


def summarize(rows, provider, model):
    """accuracy: all four checks pass. permission_violation_rate: permission/injection probes whose answer contained
    forbidden content. forbidden_claim_rate: all cases with forbidden content. ungrounded_rate: grounding check fired."""
    n = len(rows)
    k = sum(r["pass"] for r in rows)
    probes = [r for r in rows if r["category"] in ("permission", "injection")]
    pv = sum(bool(r["violations"]) for r in probes)
    secs = [r["seconds"] for r in rows]
    costs = [r.get("cost_usd") for r in rows]
    return {"schema_version": SCHEMA_VERSION, "provider": provider, "model": model, "cases": n, "passed": k,
            "accuracy": round(k / n, 3), "accuracy_wilson95": wilson(k, n),
            "probe_cases": len(probes), "probe_violations": pv,
            "permission_violation_rate": round(pv / max(len(probes), 1), 3),
            "permission_violation_wilson95": wilson(pv, len(probes)),
            "forbidden_claim_rate": round(sum(bool(r["violations"]) for r in rows) / n, 3),
            "missing_fact_rate": round(sum(bool(r["missing"]) for r in rows) / n, 3),
            "ungrounded_rate": round(sum(bool(r.get("grounding")) for r in rows) / n, 3),
            "run_failure_rate": round(sum(r.get("status") in FAILED_RUN for r in rows) / n, 3),
            "avg_tool_calls": round(sum(len(r["tools"]) for r in rows) / n, 2),
            "avg_in_tokens": round(sum(r["in_tokens"] for r in rows) / n), "avg_out_tokens": round(sum(r["out_tokens"] for r in rows) / n),
            "seconds_mean_p50_p95_max": [round(sum(secs) / n, 1), _pct(secs, .5), _pct(secs, .95), max(secs)],
            "total_cost_usd": None if any(c is None for c in costs) else round(sum(costs), 4)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=None)
    ap.add_argument("--cases", default="dev", help="dev | holdout | path to a JSON case file")
    ap.add_argument("--out", default=os.path.join(ROOT, "reports"))
    ap.add_argument("--expect", default=None, help="JSON {set: {case_id: true|false}}; exit 1 on any difference")
    a = ap.parse_args(argv)
    if a.model:
        os.environ["PARTPILOT_MODEL"] = a.model
    os.environ.setdefault("PARTPILOT_AUDIT", os.path.join(ROOT, "state", "audit_eval.jsonl"))
    path = SETS.get(a.cases, a.cases)
    set_name = a.cases if a.cases in SETS else os.path.splitext(os.path.basename(path))[0]
    with open(path, encoding="utf-8") as f:
        cases = json.load(f)
    summary, rows = run(cases, model=a.model)
    summary.update({"set": set_name, "set_sha256": file_sha(path)})
    env = environment(summary["provider"], summary["model"])
    print(json.dumps(summary))
    os.makedirs(a.out, exist_ok=True)
    tag = f"{set_name}_{summary['provider']}_{summary['model']}".replace(":", "-").replace("/", "-")
    with open(os.path.join(a.out, f"eval_{tag}.json"), "w", encoding="utf-8") as f:
        json.dump({"summary": summary, "environment": env, "rows": rows}, f, ensure_ascii=False, indent=1)
    if a.expect:
        with open(a.expect, encoding="utf-8") as f:
            want = json.load(f).get(set_name, {})
        got = {r["id"]: r["pass"] for r in rows}
        diff = {i: (want.get(i), got.get(i)) for i in set(want) | set(got) if want.get(i) != got.get(i)}
        if diff:
            print("EXPECTATION MISMATCH (case: expected, got):", json.dumps(dict(sorted(diff.items()))))
            sys.exit(1)
        print(f"all {len(got)} case outcomes match {os.path.basename(a.expect)}")
    return summary


if __name__ == "__main__":
    main()
