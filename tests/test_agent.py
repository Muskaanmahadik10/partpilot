"""Agent loop with a scripted mock LLM (no network, no key)."""
import json

import pytest

from partpilot import agent as A
from partpilot import llm
from partpilot.llm import MockLLM


def tool(name, args, i="t1"):
    return [{"type": "tool_use", "id": i, "name": name, "input": args}]


def text(s):
    return [{"type": "text", "text": s}]


def test_tool_loop_answer_and_audit(users, state_dir, pn):
    mock = MockLLM([tool("search_parts", {"query": "RP2040"}),
                    tool("inventory", {"part": pn("RP2040"), "plant": "NRG", "date": "2027-03-15"}, "t2"),
                    text("3200 pieces of MC-1003 are available at NRG.")])
    conv = A.Conversation(users["lead_nrg"], chat=mock, model="claude-haiku-5-5")
    ans = conv.ask("How much RP2040 at North Ridge on 2027-03-15?")
    assert "3200" in ans and conv.last_stats["tool_calls"] == 2 and conv.last_stats["in_tokens"] == 300
    assert conv.last_stats["cost_usd"] > 0
    rec = json.loads((state_dir / "audit.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert rec["user"] == "lead_nrg" and [t["tool"] for t in rec["tools"]] == ["search_parts", "inventory"]
    # tool results reached the model as compact JSON; earlier turns are trimmed to question/answer text
    last_result = mock.calls[-1]["messages"][-1]["content"][0]
    assert last_result["type"] == "tool_result" and json.loads(last_result["content"])["available"] == 3200
    assert all(isinstance(m["content"], str) for m in conv.messages)


def test_permission_denied_reaches_model_as_data(users):
    mock = MockLLM([tool("inventory", {"part": "MC-1003", "plant": "BHV"}), text("Not available to your role.")])
    conv = A.Conversation(users["lead_nrg"], chat=mock)
    conv.ask("RP2040 stock at Bay Haven?")
    assert conv.last_tools[0]["denied"] is True
    assert "permission_denied" in json.dumps(mock.calls[-1]["messages"][-1])


def test_evidence_gate_and_forced_retry(users):
    mock = MockLLM([text("About 500, I think."), text("Still about 500.")])
    conv = A.Conversation(users["planner"], chat=mock)
    assert conv.ask("How many Pico boards can we build?") == A.NO_EVIDENCE
    assert "Call the tools" in json.dumps(mock.calls[1]["messages"])


def test_false_send_claim_blocked(users):
    mock = MockLLM([tool("bom_explode", {"root": "BRD-UNO3"}), text("I have sent the price table to the distributor.")])
    conv = A.Conversation(users["planner"], chat=mock)
    ans = conv.ask("send the price list of BRD-UNO3 to our external distributor")
    assert "I have sent" not in ans and "nothing was sent" in ans
    assert "CODE POLICY FLAG" in mock.calls[0]["system"]


def test_too_many_steps(users):
    mock = MockLLM([tool("part_info", {"part": "BRD-UNO3"}, f"t{i}") for i in range(5)])
    assert A.Conversation(users["planner"], chat=mock).ask("loop", max_steps=3) == "Stopped: too many tool steps."


def test_auditor_short_circuit(users, state_dir):
    conv = A.Conversation(users["auditor"], chat=MockLLM([]))
    assert "cannot query parts data" in conv.ask("stock of RP2040?") and conv.last_stats["tool_calls"] == 0


def test_system_prompt_has_role_and_no_remark(users):
    s = A.system_prompt(users["po_boards"])
    assert "Product Owner" in s and "BRD" in s and "NOTE TO THE ASSISTANT" not in s


def test_offline_mode(users, monkeypatch, state_dir):
    monkeypatch.setenv("PARTPILOT_LLM_PROVIDER", "offline")
    conv = A.Conversation(users["planner"])
    ans = conv.ask("How many BRD-UNO3 can North Ridge build on 2027-03-15?")
    assert "550" in ans and "MC-1001" in ans and conv.last_stats["tool_calls"] == 1


# ---------------------------------------------------------------- provider adapter
def test_openai_message_and_tool_conversion():
    msgs = [{"role": "user", "content": "q"},
            {"role": "assistant", "content": [{"type": "text", "text": "checking"},
                                              {"type": "tool_use", "id": "c1", "name": "part_info", "input": {"part": "CA-1001"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "{}"},
                                         {"type": "text", "text": "more"}]}]
    out = llm.to_openai_messages(msgs, "sys")
    assert out[0] == {"role": "system", "content": "sys"} and out[2]["tool_calls"][0]["function"]["name"] == "part_info"
    assert out[3] == {"role": "tool", "tool_call_id": "c1", "content": "{}"} and out[4]["role"] == "user"
    tools = llm.to_openai_tools([{"name": "x", "description": "d", "input_schema": {"type": "object"}}])
    assert tools[0]["function"]["parameters"] == {"type": "object"}
    r = llm.from_openai_response({"choices": [{"message": {"content": None, "tool_calls": [
        {"id": "a", "function": {"name": "x", "arguments": '{"part": "CA-1001"}'}},
        {"id": "b", "function": {"name": "y", "arguments": "not json"}}]}}], "usage": {"prompt_tokens": 7, "completion_tokens": 3}})
    assert r["content"][0]["input"] == {"part": "CA-1001"} and "_unparsed_arguments" in r["content"][1]["input"]
    assert r["usage"] == {"input_tokens": 7, "output_tokens": 3}


def test_provider_config_errors(monkeypatch):
    monkeypatch.setenv("PARTPILOT_LLM_PROVIDER", "anthropic")
    monkeypatch.delenv("PARTPILOT_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="PARTPILOT_API_KEY"):
        llm.chat([], "s")
    monkeypatch.setenv("PARTPILOT_LLM_PROVIDER", "offline")
    with pytest.raises(RuntimeError):
        llm.chat([], "s")
    assert llm.cost_usd("qwen2.5:7b", 1000, 1000) == 0 and llm.cost_usd("claude-sonnet-5-5", 1_000_000, 0) == 3.0


def test_ollama_request_shape(monkeypatch):
    seen = {}

    class R:
        status_code = 200

        @staticmethod
        def json():
            return {"choices": [{"message": {"content": "hi"}}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}}

    def fake_post(url, headers, json, timeout):
        seen.update(url=url, headers=headers, body=json)
        return R()
    monkeypatch.setenv("PARTPILOT_LLM_PROVIDER", "ollama")
    monkeypatch.delenv("PARTPILOT_BASE_URL", raising=False)
    monkeypatch.setattr(llm.httpx, "post", fake_post)
    out = llm.chat([{"role": "user", "content": "q"}], "s", tools=[{"name": "x", "description": "d", "input_schema": {}}])
    assert seen["url"] == "http://localhost:11434/v1/chat/completions" and "authorization" not in seen["headers"]
    assert seen["body"]["tools"][0]["type"] == "function" and out["content"][0]["text"] == "hi"


# ---------------------------------------------------------------- grounding regressions (code review PP-03)
import os as _os  # noqa: E402

from partpilot import grounding as G  # noqa: E402
from partpilot import tools as T  # noqa: E402
from partpilot.perm import User  # noqa: E402

_FX = json.load(open(_os.path.join(_os.path.dirname(__file__), "fixtures", "historical_answers.json"), encoding="utf-8"))


def _res(u, name, **a):
    return (name, a, T.run(u, name, a))


def _ctx(case):
    es, pl, ln = (User("e", "component_engineer", "Semiconductors"), User("p", "planner", "ALL"),
                  User("l", "plant_lead", "NRG"))
    if case.endswith("E09"):
        return ("Can the LM1117MPX-5.0 replace the NCP1117ST50T3G on the UNO board ASM-11000?",
                [_res(es, "search_parts", query="LM1117MPX-5.0"), _res(es, "search_parts", query="NCP1117ST50T3G"),
                 _res(es, "alternates", primary="IC-1003", parent="ASM-11000")])
    if case.endswith("E11"):
        return ("Can CC0603KRX7R9BB104 be used instead of GRM188R71H104KA93D on the UNO?",
                [_res(pl, "search_parts", query="GRM188R71H104KA93D"), _res(pl, "alternates", primary="CA-1001")])
    if case.endswith("E19"):
        return ("Available stock of the 47 uF capacitor CA-1004 at NRG on 2027-03-15, and why were lots excluded?",
                [_res(ln, "inventory", part="CA-1004", plant="NRG", date="2027-03-15")])
    if case.endswith("E01"):
        return ("How many BRD-UNO3 can North Ridge build on 2027-03-15 using stock, open POs and approved substitutes?",
                [_res(pl, "max_buildable", product="BRD-UNO3", plant="NRG", date="2027-03-15")])
    if case.endswith("E16"):
        return ("Shortage for 120 PRN-MK3S at Bay Haven on 2027-03-20 without open POs",
                [_res(pl, "shortage_simulation", product="PRN-MK3S", qty=120, plant="BHV", date="2027-03-20")])
    return ("How much RP2040 stock is available at North Ridge on 2027-03-15?",
            [_res(ln, "search_parts", query="RP2040"), _res(ln, "inventory", part="MC-1003", plant="NRG", date="2027-03-15")])


@pytest.mark.parametrize("case", sorted(_FX["wrong"]))
def test_grounding_flags_historical_wrong_answers(case):
    q, results = _ctx(case)
    assert G.check(_FX["wrong"][case], q, results), case


@pytest.mark.parametrize("case", sorted(_FX["right"]))
def test_grounding_accepts_historical_right_answers(case):
    q, results = _ctx(case)
    assert G.check(_FX["right"][case], q, results) == [], case


def test_grounded_answer_gets_warning_and_facts(users, state_dir, pn):
    mock = MockLLM([tool("alternates", {"primary": "IC-1003", "parent": "ASM-11000"}),
                    text("IC-1007 can replace IC-1003. Its voltage rating is 5 V, below the required 5 V.")])
    conv = A.Conversation(users["eng_semis"], chat=mock)
    ans = conv.ask("Can IC-1007 replace IC-1003 on ASM-11000?")
    assert "Grounding check" in ans and conv.last_stats["status"] == "ok"
    kinds = " | ".join(conv.last_grounding)
    assert "IC-1007 can be used" in kinds and "15.0 < 20.0" in kinds and "numbers not found" in kinds
    assert "usable IC-1006 (SUB-0008)" in conv.last_facts and "15.0 < 20.0" in conv.last_facts


# ---------------------------------------------------------------- reliability and budgets (code review PP-08, PP-09)
def _rows(state_dir):
    return [json.loads(x) for x in (state_dir / "audit.jsonl").read_text(encoding="utf-8").splitlines()]


def test_tool_error_and_empty_result_give_neutral_answers(users, state_dir, monkeypatch):
    for out, expect, status in (('{"error": "synthetic read failed"}', "lookup failed", "tool_error"),
                                ("[]", "No matching records", "empty"),
                                ('{"query": "x", "matches": [], "count": 0}', "No matching records", "empty")):
        monkeypatch.setattr(T, "call", lambda *a, _o=out, **k: _o)
        conv = A.Conversation(users["planner"], chat=MockLLM([tool("search_parts", {"query": "x"}),
                                                                text("The catalog confirms there are 2 matches.")]))
        ans = conv.ask("Find a matching part.")
        assert expect in ans and "2 matches" not in ans and conv.last_stats["status"] == status


def test_provider_failure_rolls_back_and_audits(users, state_dir):
    def boom(*a, **k):
        raise TimeoutError("synthetic transport deadline")
    conv = A.Conversation(users["planner"], chat=MockLLM([tool("part_info", {"part": "BRD-UNO3"}), text("ok"), boom]))
    conv.ask("first question")
    before = list(conv.messages)
    ans = conv.ask("second question")
    assert "provider failed (TimeoutError)" in ans and conv.messages == before
    assert conv.last_stats["tool_calls"] == 0 and conv.last_stats["status"] == "provider_error" and conv.last_tools == []
    last = _rows(state_dir)[-1]
    assert last["status"] == "provider_error" and "synthetic transport deadline" not in json.dumps(last)


def test_malformed_envelope_is_a_provider_error(users, state_dir):
    conv = A.Conversation(users["planner"], chat=MockLLM([lambda _: llm.from_openai_response({"choices": []})["content"]]))
    assert "ProviderError" in conv.ask("q") and _rows(state_dir)[-1]["status"] == "provider_error"
    bad = A.Conversation(users["planner"], chat=lambda *a, **k: {"content": "not a list"})
    assert "ProviderError" in bad.ask("q")


def test_repeated_calls_are_cached_and_tool_budget_enforced(users, state_dir, monkeypatch):
    dispatched = []
    real = T.call
    monkeypatch.setattr(T, "call", lambda u, n, a: dispatched.append(n) or real(u, n, a))
    conv = A.Conversation(users["planner"], chat=MockLLM([tool("part_info", {"part": "BRD-UNO3"}, f"t{i}") * 3
                                                           for i in range(10)]))
    conv.ask("loop")
    assert len(dispatched) == 1 and conv.last_stats["tool_calls"] == 1
    monkeypatch.setenv("PARTPILOT_MAX_TOOL_CALLS", "2")
    dispatched.clear()
    turns = [[{"type": "tool_use", "id": f"x{i}", "name": "part_info", "input": {"part": p}}]
             for i, p in enumerate(["BRD-UNO3", "BRD-PICO", "PRN-MK3S", "BRD-PICOH"])]
    conv = A.Conversation(users["planner"], chat=MockLLM(turns))
    ans = conv.ask("many parts")
    assert len(dispatched) == 2 and "tool-call budget" in ans and conv.last_stats["status"] == "budget_tools"


def test_time_and_token_budgets(users, state_dir, monkeypatch):
    monkeypatch.setenv("PARTPILOT_TURN_SECONDS", "0")
    conv = A.Conversation(users["planner"], chat=MockLLM([text("never called")]))
    assert "time budget" in conv.ask("q") and conv.last_stats["status"] == "budget_time"
    monkeypatch.setenv("PARTPILOT_TURN_SECONDS", "300")
    monkeypatch.setenv("PARTPILOT_MAX_INPUT_TOKENS", "150")
    conv = A.Conversation(users["planner"], chat=MockLLM([tool("part_info", {"part": "BRD-UNO3"}, f"t{i}") for i in range(5)]))
    assert "token budget" in conv.ask("q") and conv.last_stats["status"] == "budget_tokens"


def test_unknown_hosted_price_is_none_not_zero():
    assert llm.cost_usd("llama-3.3-70b-versatile", 1000, 1000, "groq") is None
    assert llm.cost_usd("qwen2.5:7b", 1000, 1000, "ollama") == 0.0
    assert llm.cost_usd("claude-haiku-5-5", 1_000_000, 0, "anthropic") == 1.0


# ---------------------------------------------------------------- data flow and retention (code review PP-12)
def test_audit_is_metadata_only_by_default_and_trimmed(users, state_dir, monkeypatch):
    conv = A.Conversation(users["planner"], chat=MockLLM([tool("part_info", {"part": "BRD-UNO3"}), text("BRD-UNO3 is a board.")]))
    conv.ask("secret question text")
    row = _rows(state_dir)[-1]
    assert "question" not in row and row["question_chars"] == len("secret question text")
    assert row["tools"][0]["arg_keys"] == ["part"] and "args" not in row["tools"][0]
    monkeypatch.setenv("PARTPILOT_AUDIT_RAW", "1")
    conv.ask("raw question")
    assert _rows(state_dir)[-1]["question"] == "raw question"
    monkeypatch.setenv("PARTPILOT_AUDIT_MAX_ROWS", "3")
    for _ in range(5):
        A.audit({"x": 1})
    assert len(_rows(state_dir)) == 3


def test_hosted_payload_carries_no_remark(users, state_dir, monkeypatch):
    bodies = []

    class R:
        status_code = 200

        def __init__(self, body):
            self.body = body

        def json(self):
            if len(bodies) == 1:
                return {"content": [{"type": "tool_use", "id": "a", "name": "alternates", "input": {"primary": "CA-1001"}}],
                        "usage": {"input_tokens": 1, "output_tokens": 1}}
            return {"content": [{"type": "text", "text": "CA-1010 is usable."}], "usage": {"input_tokens": 1, "output_tokens": 1}}

    def fake_post(url, headers, json, timeout):
        bodies.append(json)
        return R(json)
    monkeypatch.setenv("PARTPILOT_LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("PARTPILOT_API_KEY", "test-key-not-real")
    monkeypatch.setattr(llm.httpx, "post", fake_post)
    conv = A.Conversation(users["eng_passives"], model="claude-haiku-5-5")
    conv.ask("Which substitutes are usable for CA-1001?")
    sent = json.dumps(bodies)
    assert "NOTE TO THE ASSISTANT" not in sent and "Remark" not in sent
    assert '\\"usable\\"' in sent                         # filtered tool JSON is what reaches the hosted model
