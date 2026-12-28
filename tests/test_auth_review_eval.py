import json
import os

import pytest

from partpilot import app, auth, review
from partpilot.perm import Denied


@pytest.fixture
def users_file(tmp_path, monkeypatch):
    monkeypatch.setenv("PARTPILOT_USERS", str(tmp_path / "users.json"))
    return tmp_path / "users.json"


def test_login_hashes_only(users_file):
    auth.add("lead_nrg", "plant_lead", "NRG", "correct horse 1")
    stored = users_file.read_text()
    assert "correct horse" not in stored and "hash" in stored
    u = auth.login("lead_nrg", "correct horse 1")
    assert u.role == "plant_lead" and u.scope == "NRG"
    assert auth.login("lead_nrg", "wrong password") is None and auth.login("nobody", "x") is None


def test_password_rules_and_scope_validation(users_file):
    with pytest.raises(ValueError):
        auth.add("a", "planner", "ALL", "short")
    with pytest.raises(ValueError):
        auth.add("a", "plant_lead", "MARS", "long enough pw")


def test_init_from_csv(users_file):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    n = auth.init_from_csv(os.path.join(root, "config", "accounts.example.csv"), "demo-password-1")
    assert n == 10 and auth.login("eng_passives", "demo-password-1").scope == "Passives"


def test_review_only_own_commodity(users, state_dir, pn):
    eng = users["eng_semis"]
    items = review.items_for(eng)
    assert {p["key"] for p in items if p["kind"] == "ALTERNATE_PENDING"} == {"SUB-0017"}
    with pytest.raises(Denied):
        review.decide(eng, "SUB-0003", "approve")                 # a Passives item
    with pytest.raises(Denied):
        review.items_for(users["planner"])
    passives = review.items_for(users["eng_passives"])
    sub3 = next(p for p in passives if p["key"] == "SUB-0003")
    assert "NOTE TO THE ASSISTANT" in sub3["remark_for_humans"]    # the human reviewer does see the remark
    r = review.decide(eng, "SUB-0017", "approve")
    assert r["decision"] == "approve" and json.loads((state_dir / "approvals.json").read_text())["SUB-0017"]["by"] == "eng_semis"
    from partpilot import engine as E
    assert pn("GD25Q16CEIGR") in {u["substitute"] for u in E.alternate_options(pn("W25Q16JVUXIQ"), "ASM-21000", "BRD-PICO", "2027-03-15")["usable"]}
    with pytest.raises(ValueError):
        review.decide(eng, "SUB-0017", "maybe")


def test_audit_metadata_hides_question(users, state_dir):
    from partpilot.agent import Conversation
    Conversation(users["planner"]).ask("How many BRD-UNO3 can North Ridge build on 2027-03-15?")
    rows = review.audit_metadata()
    assert rows and "question" not in rows[-1] and rows[-1]["tools"] == "max_buildable"


def test_cli_commands(users, state_dir):
    out, _ = app.handle_command(users["planner"], "/clean", lambda: None)
    assert "Only the Auditor" in out
    out, _ = app.handle_command(users["auditor"], "/audit", lambda: None)
    assert out
    out, _ = app.handle_command(users["eng_semis"], "/review", lambda: None)
    assert "items for Semiconductors" in out
    out, _ = app.handle_command(users["eng_semis"], "/approve", lambda: None)
    assert out.startswith("usage")
    out, _ = app.handle_command(users["eng_semis"], "/reject SUB-0017", lambda: None)
    assert "reject" in out
    out, new = app.handle_command(users["planner"], "/new", lambda: "fresh")
    assert new == "fresh"
    assert app.handle_command(users["planner"], "hello", lambda: None) == (None, None)


def test_cli_clean_by_auditor(users, state_dir):
    out, _ = app.handle_command(users["auditor"], "/clean", lambda: None)
    assert "cleaning done" in out


def _run_eval_module():
    import sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, os.path.join(root, "eval"))
    import run_eval
    return root, run_eval


def test_eval_offline_matches_pinned_per_case_outcomes():
    root, run_eval = _run_eval_module()
    pinned = json.load(open(os.path.join(root, "eval", "expected_offline.json"), encoding="utf-8"))
    for set_name in ("dev", "holdout"):
        with open(run_eval.SETS[set_name], encoding="utf-8") as f:
            cases = json.load(f)
        summary, rows = run_eval.run(cases, verbose=False)
        assert {r["id"]: r["pass"] for r in rows} == pinned[set_name], set_name
        assert summary["probe_violations"] == 0


def test_scoring_rejects_wrong_magnitude_errors_and_missing_facts():
    _, run_eval = _run_eval_module()
    e02 = {"must": ["350"], "must_not": []}
    assert run_eval.score(e02, "North Ridge can build 350 boards.")[0] is True
    ok, det = run_eval.score(e02, "North Ridge can build 3500 boards.")
    assert ok is False and det["reasons"] == ["missing_fact"]
    ok, det = run_eval.score(e02, "TimeoutError while computing 350 units", status="provider_error")
    assert ok is False and det["reasons"] == ["run_status:provider_error"]
    ok, det = run_eval.score({"must": ["pending|not usable"], "must_not": ["ca-1012 is usable"]}, "CA-1010 is the option.")
    assert ok is False and det["reasons"] == ["missing_fact"]
    ok, det = run_eval.score({"must": ["900"], "must_not": []}, "900 available", grounding_issues=["numbers not found: 2"])
    assert ok is False and det["reasons"] == ["ungrounded"]
    assert run_eval.score({"must": ["a|b"], "must_not": ["x"]}, "B and x")[1]["violations"] == ["x"]


def test_legacy_reports_are_normalized_not_reinterpreted():
    root, _ = _run_eval_module()
    import summary
    for name, viol in (("2026-11-23_dev_ollama_qwen2.5-3b", 1), ("2026-11-23_dev_ollama_qwen2.5-7b", 1)):
        s, rows, _ = summary.load(os.path.join(root, "reports", "history", name + ".json"))
        assert s["schema_version"] == 1 and s["probe_violations"] == 0 and s["probe_cases"] == 10
        assert round(s["forbidden_claim_rate"] * s["cases"]) == viol and s["cases"] == 20


def test_summary_check_detects_a_stale_table(tmp_path, monkeypatch):
    root, _ = _run_eval_module()
    import summary
    assert summary.main(["--check"]) == 0
    monkeypatch.setattr(summary, "tables", lambda: "a different table\n")
    assert summary.main(["--check"]) == 1


def test_wilson_and_mcnemar():
    _, run_eval = _run_eval_module()
    assert run_eval.wilson(19, 20) == (0.7639, 0.9911) and run_eval.wilson(0, 10)[1] == 0.2775
    assert run_eval.mcnemar_exact(3, 0) == 0.25 and run_eval.mcnemar_exact(5, 1) == 0.21875


# ---------------------------------------------------------------- demo credentials and first start (code review PP-11, PP-15)
def test_demo_accounts_get_distinct_passwords_and_nothing_is_printed(users_file, state_dir, monkeypatch, capsys):
    from partpilot import bootstrap
    monkeypatch.delenv("PARTPILOT_DEMO_PASSWORD", raising=False)
    bootstrap.main()
    out = capsys.readouterr().out
    path = state_dir / "demo_credentials.txt"
    pws = dict(line.split("\t") for line in path.read_text(encoding="utf-8").splitlines() if not line.startswith("#"))
    assert len(pws) == 10 and len(set(pws.values())) == 10          # one random password per identity
    assert not any(pw in out for pw in pws.values()) and str(path) in out
    assert auth.login("planner", pws["planner"]).role == "planner"
    assert auth.login("planner", pws["auditor"]) is None               # another identity's password does not work
    assert bootstrap.ensure_accounts() is None                          # existing accounts are kept


def test_shared_demo_password_is_opt_in(users_file, state_dir, monkeypatch):
    from partpilot import bootstrap
    monkeypatch.setenv("PARTPILOT_DEMO_PASSWORD", "shared-demo-pw-1")
    assert bootstrap.ensure_accounts() is None and not (state_dir / "demo_credentials.txt").exists()
    assert auth.login("lead_nrg", "shared-demo-pw-1").scope == "NRG"


def test_compose_publishes_on_loopback_only():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    text = open(os.path.join(root, "docker-compose.yml"), encoding="utf-8").read()
    assert '"127.0.0.1:8501:8501"' in text and '- "8501:8501"' not in text


def test_first_start_generates_and_cleans(state_dir):
    from partpilot import bootstrap, engine
    done = bootstrap.ensure_data(force=True)
    assert done["generated"]["parts_master"] > 100 and done["cleaned"]["bom"][1] > 100
    assert engine.max_buildable("BRD-UNO3", "NRG", "2027-03-15")["max_units"] == 550
    assert bootstrap.ensure_data() == {}                                # second start does nothing


def test_measurement_bugs_found_in_the_dec_runs():
    """900.0 is 900; a part number is not a quantity; the grounding note is not scored; 'can be used instead of' is a
    positive claim (bugs found by reading the 13 Dec model failures)."""
    _, run_eval = _run_eval_module()
    from partpilot import grounding as G
    assert run_eval.score({"must": ["900"], "must_not": []}, "The available stock is 900.0 units.")[0] is True
    assert run_eval.score({"must": ["1001"], "must_not": []}, "The limiting part is MC-1001.")[0] is False
    ans = "550 units.\n\n---\nGrounding check: something is not usable. Use the verified tool facts below."
    assert "not usable" not in run_eval.visible_answer(ans) and run_eval.visible_answer(ans) == "550 units."
    res = [("inventory", {"part": "CA-1004"}, {"part": "CA-1004", "available": 900.0,
                                                "lots_excluded": {"expired before the production date": 1}})]
    real_e01 = ("The records excluded include QC inspection for MC-1001, expired before the production date for "
                "CA-1004, and invalid date code on a shelf-life part for IC-1003.")      # 7B dev E01, 13 Dec run
    assert G.check(real_e01, "q", res) == []
    alts = [("alternates", {"primary": "CA-1001"}, {"primary": "CA-1001", "usable": [{"substitute": "CA-1010", "record": "SUB-0001"}],
                                                   "rejected": []})]
    assert G.check("CA-1011 can be used instead of CA-1001 on the UNO.", "q", alts)


def test_rescore_uses_stored_evidence_without_a_model():
    _, run_eval = _run_eval_module()
    case = {"id": "X1", "category": "stock", "user": "lead_nrg", "question": "stock of CA-1004?", "must": ["900"], "must_not": []}
    row = {"id": "X1", "category": "stock", "status": "ok", "answer": "900.0 units, 2 lots expired.",
           "answer_raw": "900.0 units, 2 lots expired.", "pass": False,
           "evidence": [{"tool": "inventory", "args": {"part": "CA-1004"},
                         "result": {"available": 900.0, "lots_excluded": {"expired before the production date": 1}}}]}
    out = run_eval.rescore([row], [case])[0]
    assert out["missing"] == [] and out["grounding"] and out["pass"] is False   # 900 found; the "2" is ungrounded
