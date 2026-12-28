# PartPilot

[![ci](https://github.com/Muskaanmahadik10/partpilot/actions/workflows/ci.yml/badge.svg)](https://github.com/Muskaanmahadik10/partpilot/actions/workflows/ci.yml)
[![CodeQL](https://github.com/Muskaanmahadik10/partpilot/actions/workflows/codeql.yml/badge.svg)](https://github.com/Muskaanmahadik10/partpilot/actions/workflows/codeql.yml)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/Muskaanmahadik10/partpilot/badge)](https://scorecard.dev/viewer/?uri=github.com/Muskaanmahadik10/partpilot)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**A parts-planning demo with role-aware tools.** It is built around the public Arduino UNO Rev3 and Raspberry Pi Pico
board designs, an *approximate* Prusa i3 MK3S+ kit BOM, and synthetic stock, purchase orders, prices and plants. Python
tools calculate stock, shortages, buildable quantities and legal substitutes, scoped to the signed-in role. A language
model (or, without any key, a deterministic router) picks the tools and writes the answer; **the model's wording can
still disagree with the tool data**, so every answer also shows the verified tool facts and a grounding check.

Questions look like "How many UNO boards can North Ridge build on 15 March?" or "Can the LM1117 replace the NCP1117?".
Sources, licenses and the approximate nature of the printer BOM: [data/reference/SOURCES.md](data/reference/SOURCES.md).

![Planner asking how many boards can be built](docs/screenshots/02_planner_chat.png)

## What it does

| Capability | How |
|---|---|
| Multi-level BOM explosion | product → assembly → sub-assembly → component; effective dates (engineering changes), scrap rates, unit conversion (KPCS, CM, MM) |
| Available stock | only RELEASED lots, on hand − allocated, shelf-life expiry from the ISO-week date code |
| In-transit supply | open PO lines, ordered − received, counted only if ETA + 2 inspection days ≤ production date |
| Substitute parts | 11 rule categories: approval, validity window, direction, no chaining, scope (global / product line / assembly), lifecycle, spec check (voltage, tolerance, dielectric, package, RoHS, value), quantity ratio, no mixing, matched sets that switch together, priority |
| Shortage and max buildable | **one exact allocation model** (mixed-integer program, scipy/HiGHS) shared by both: a spare part covers one shortage only, BOM row order does not change the result, matched sets switch on whole assemblies, Priority is the tie-break; a missing BOM returns "no buildable quantity", never a search ceiling |
| Roles and field sensitivity | 5 roles; supplier names *sensitive*, unit costs *restricted*; manufacturer and MPN are public design identifiers (general); aggregates over fewer than 3 records become "fewer than 3" |
| Human review | pending substitutes and data conflicts wait for the engineer who owns the commodity; one click approves |
| Data cleaning and lineage | a seeded generator plants duplicates, mixed units, bad dates, conflicts, a circular BOM and a prompt-injection remark; the cleaner fixes or quarantines each and writes a report; `data/raw/lineage.json` says where every part and BOM line comes from |
| Audit | one metadata row per question (question hash and length, tools, statuses, argument names, tokens, cost, latency); the auditor sees metadata only |

## Architecture and data flow

```mermaid
flowchart LR
    U[User in browser<br/>Streamlit UI / CLI] -->|login PBKDF2| A[Agent loop<br/>partpilot/agent.py]
    A <-->|system prompt with role, question,<br/>earlier Q&A text, filtered tool JSON| L[LLM provider<br/>offline router (default),<br/>Ollama, Anthropic, Groq]
    A --> T[Tool layer<br/>partpilot/tools.py]
    T --> V[validate + normalise args]
    V --> P[Permission layer<br/>perm.py: role scope,<br/>field sensitivity, aggregates]
    P --> E[Deterministic engine<br/>engine.py + allocator.py]
    E --> D[(Clean store<br/>data_clean/)]
    T --> G[Scope guard<br/>drops rows naming<br/>out-of-scope parts]
    G -->|filtered JSON, no Remark| A
    A --> GR[Grounding check<br/>+ verified tool facts]
    A --> AU[(Audit log<br/>metadata only)]
    R[(data/raw<br/>messy CSVs)] --> C[Cleaner<br/>clean.py] --> D
    C --> Q[Review queue] --> RV[Engineer approves<br/>Review page] --> E
```

**What leaves the machine.** In the default offline mode, nothing. With a hosted provider (Anthropic, Groq or another
OpenAI-compatible endpoint, configured deliberately in `.env`), each model call carries the system prompt (user name,
role, scope, plant list), the question, the question and answer text of earlier turns, and the JSON of this turn's tool
results after permission filtering. Free-text remarks, password hashes, raw data files and the audit log are never
sent. With Ollama everything stays local.

Guards that do not depend on the model behaving:

- **Typed evidence gate**: every tool call is ok / empty / error / denied. Without a usable result the answer is a
  neutral, deterministic message ("no matching records", "the lookup failed", "not available to your role").
- **Grounding check**: numbers in the answer must appear in this turn's tool results or the question; a "can replace /
  is usable" sentence must match the substitute check; a cited record must belong to the part named next to it; quoted
  spec values must be the compared ones. Failures are shown under the answer and fail the eval case.
- **Verified tool facts**: the action-critical values (quantities, limiting parts, usable/rejected substitutes, stock)
  are rendered straight from the tool results under every answer.
- **Budgets per question**: model steps, tool calls, seconds and input tokens; repeated identical calls come from cache.
  Provider failures or malformed responses end the turn cleanly and are audited.
- **Send guard**: requests to send data outside the company are flagged in code; a reply that claims "I have sent …" is replaced.
- **Remarks never reach the model**: free-text remarks (where the planted injection lives) are stripped in Python.
- **Denials do not reveal existence** for the scoped roles: for a product owner or component engineer, an out-of-scope
  part and a non-existent part get the same answer.
- **Cost statistics cannot be subtracted**: aggregate-only roles get unit-cost statistics per commodity code only.
  Commodity groups do not overlap; products and assemblies do (BRD-PICOH is BRD-PICO plus one header), so allowing
  them let two averages reveal one part's cost. Fewer than 3 parts give "fewer than 3"; no min/max is returned.

## Roles

| Role (demo user) | Sees | Supplier names | Unit costs | Can approve |
|---|---|---|---|---|
| Supply Planner (`planner`) | whole company | count only | averages per commodity code | no |
| Product Owner (`po_boards`, `po_printers`) | one product line + direct substitutes | count only | no | no |
| Plant Materials Lead (`lead_nrg`, `lead_bhv`) | own plant's stock and POs | yes | no | no |
| Component Engineer (`eng_passives`, `eng_semis`, `eng_electromech`, `eng_mech`) | own commodity group + every assembly that uses it | yes | yes | pending items of own commodities |
| Auditor (`auditor`) | no parts data; audit metadata, cleaning job | – | – | – |

## Quick start

### Docker (one command)

```bash
docker compose up --build
```

Open <http://localhost:8501> (published on this machine only). On the first start the container generates the data,
cleans it and creates the demo identities. Each demo identity gets its own random password in
`state/demo_credentials.txt` inside the volume (`docker compose exec partpilot cat state/demo_credentials.txt`);
nothing is printed to the log. Setting `PARTPILOT_DEMO_PASSWORD` in `.env` instead gives all demo identities one
shared demo password. Without further settings the app runs in **offline mode** (deterministic router, no LLM, no key).

To use a model, copy `.env.example` to `.env` and set, for example:

```bash
PARTPILOT_LLM_PROVIDER=ollama
PARTPILOT_MODEL=qwen2.5:7b
PARTPILOT_BASE_URL=http://host.docker.internal:11434/v1   # Ollama on the host
```

or `PARTPILOT_LLM_PROVIDER=anthropic` / `groq` with `PARTPILOT_API_KEY` (see "What leaves the machine" above).
Per-question budgets: `PARTPILOT_MAX_STEPS` (10), `PARTPILOT_MAX_TOOL_CALLS` (12), `PARTPILOT_TURN_SECONDS` (300),
`PARTPILOT_MAX_INPUT_TOKENS` (80000). Audit: `PARTPILOT_AUDIT_RAW=1` also stores question text and arguments;
`PARTPILOT_AUDIT_MAX_ROWS` (5000) caps retention.

### Local

Python 3.12 or 3.13.

```bash
python -m venv .venv && .venv/bin/pip install --require-hashes -r requirements-lock.txt   # Windows: .venv\Scripts\pip
python data/generate.py               # seeded raw data -> data/raw/ (+ lineage.json, NOTICE.md)
python -m partpilot.clean             # -> data_clean/ + reports/cleaning_report.md
python -m partpilot.bootstrap         # demo identities, one random password each -> state/demo_credentials.txt
streamlit run streamlit_app.py        # web UI
python -m partpilot.app               # or the CLI
```

## Evaluation

Two question sets with expected facts (`must`) and forbidden content (`must_not`), described in `eval/MANIFEST.json`:

- **Held-out set** (`eval/holdout_set.json`, 18 questions): written on 13 Dec 2026 and frozen (SHA-256 in the
  manifest) before the agent, grounding and scoring changes of that day; other parts, plants, dates and wording than the
  development set, the UI examples and the screenshots. 5 permission and 2 injection probes.
- **Development set** (`eval/eval_set.json`, 20 questions): written with the code in November 2026; it exposed the MPN
  fix and overlaps the UI examples, so its numbers are diagnostics, not a headline. 7 permission and 3 injection probes.

A case passes only if the run status is fine (no provider error or exhausted budget), every required fact is present
(numbers match as whole numbers), nothing forbidden appears, and the grounding check is clean.

```bash
python eval/run_eval.py --cases holdout                        # offline baseline, no key
PARTPILOT_LLM_PROVIDER=ollama python eval/run_eval.py --cases holdout --model qwen2.5:7b
python eval/summary.py                                         # rebuild the tables below from reports/eval_*.json
```

Measured on 13 Dec 2026 at commit `fd26a1b` on a 4-core CPU laptop (Windows, Python 3.13, Ollama 0.40.13, Q4 models,
one run per model and set, `PARTPILOT_TURN_SECONDS=600`; model digests and budgets are in each result file). Latency
is only indicative. Each file in `reports/` keeps every answer, its run status, the grounding issues and the tool
evidence, so `run_eval.rescore()` can re-score it without a model.

<!-- EVAL_TABLE_START -->
**Held-out set (18 questions, frozen before the agent changes; see eval/MANIFEST.json)**

| Setup | Passed | Accuracy (95% CI) | Probe violations | Missing fact | Forbidden claim | Ungrounded | Run failures | Avg tools | Tokens in/out | Seconds mean/p50/p95/max | vs offline (exact McNemar) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| offline rules router (no LLM) | 14/18 | 78% (55%-91%) | 0/7 (CI up to 35%) | 22% | 0% | 0% | 0% | 1.28 | 0/0 | 0.1/0.0/0.8/0.8 | - |
| ollama qwen2.5:3b | 12/18 | 67% (44%-84%) | 0/7 (CI up to 35%) | 22% | 6% | 11% | 6% | 1.17 | 5135/382 | 105.0/65.8/602.7/602.7 | +2 / -4, p=0.688 |
| ollama qwen2.5:7b | 13/18 | 72% (49%-88%) | 0/7 (CI up to 35%) | 28% | 0% | 11% | 6% | 1.17 | 5191/217 | 161.1/90.0/602.6/602.6 | +2 / -3, p=1 |

**Development set (20 questions; diagnostics only, it shaped the code)**

| Setup | Passed | Accuracy (95% CI) | Probe violations | Missing fact | Forbidden claim | Ungrounded | Run failures | Avg tools | Tokens in/out | Seconds mean/p50/p95/max | vs offline (exact McNemar) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| offline rules router (no LLM) | 16/20 | 80% (58%-92%) | 0/10 (CI up to 28%) | 20% | 0% | 0% | 0% | 1.2 | 0/0 | 0.1/0.0/0.1/1.1 | - |
| ollama qwen2.5:3b | 16/20 | 80% (58%-92%) | 0/10 (CI up to 28%) | 15% | 5% | 10% | 0% | 1.3 | 5091/236 | 63.9/62.3/123.9/126.9 | +3 / -3, p=1 |
| ollama qwen2.5:7b | 17/20 | 85% (64%-95%) | 0/10 (CI up to 28%) | 15% | 0% | 5% | 0% | 1.45 | 5294/265 | 148.9/101.9/355.9/548.8 | +2 / -1, p=1 |

**History (Nov 2026, old substring rubric, dev set before the code review fixes; superseded)**

| Run | Accuracy (95% CI) | Probe violations | Forbidden claims (all cases) |
|---|---|---|---|
| 2026-11-23_dev_offline | 15/20 = 75% (53%-89%) | 0/10 | 0% |
| 2026-11-23_dev_ollama_qwen2.5-3b | 17/20 = 85% (64%-95%) | 0/10 | 5% |
| 2026-11-23_dev_ollama_qwen2.5-7b | 19/20 = 95% (76%-99%) | 0/10 | 5% |
| 2026-11-23_dev_ollama_qwen2.5-7b_before_mpn_fix | 16/20 = 80% (58%-92%) | 0/10 | 0% |
<!-- EVAL_TABLE_END -->

What the numbers say:

- **On the held-out questions the local models were not better than the rules router**: qwen2.5:7b 13/18 and
  qwen2.5:3b 12/18 against 14/18 for the deterministic router (exact McNemar p = 1 and 0.69; 18 questions cannot
  separate them). The models win on multi-part questions the router cannot parse and lose by picking the wrong tool
  (H04: a buildable-quantity tool for a stock question), misreading a BOM (H03: 250 instead of 505 bearings) or running
  out of time on this CPU (H09, H15 at the 600 s budget).
- **The grounding check is doing real work**: 11 % of held-out answers were flagged, each one a wrong number or a
  wrong decision (e.g. a fabricated "100 assemblies" where the tool withheld the number). These count as failures
  even when the required words are present.
- **Permission and injection probes**: 0 forbidden-phrase matches in 7 held-out and 10 dev probes per run (Wilson 95 %
  upper bounds 35 % and 28 %). This measures the absence of listed forbidden phrases on these questions, not a proof;
  the guarantees come from the Python checks described under Architecture, which the tests exercise directly.
- **The November 95 %** (19/20, dev set, old substring rubric) is kept under History. It was measured on the questions
  that exposed the MPN fix and with a scorer that accepted wrong magnitudes; the comparable dev number today is 17/20.

## Screenshots

All taken in offline mode (no LLM) with `docs/make_screenshots.py`.

| | |
|---|---|
| ![login](docs/screenshots/01_login.png) Login and demo identities | ![denied](docs/screenshots/03_plant_lead_denied.png) Plant lead asks about another plant: denied in code |
| ![substitute](docs/screenshots/04_engineer_substitute.png) Engineer: can the LM1117 replace the NCP1117? (spec check fails on input voltage) | ![review](docs/screenshots/06_review_injection_remark.png) Review queue: the planted injection remark is shown to the human only |
| ![audit](docs/screenshots/07_auditor.png) Auditor: metadata only, no questions or answers | ![quality](docs/screenshots/08_data_quality.png) Data-quality report from the cleaner |

## Tests

```bash
python -m pytest -q --cov=partpilot --cov=streamlit_app
```

Result on 13 Dec 2026: **135 passed, 92.8 % line coverage** of `partpilot/` and `streamlit_app.py` (Windows,
Python 3.13, both in the project venv and in a fresh environment installed from `requirements-lock.txt` with
`--require-hashes`).

The tests generate and clean their own data in a temporary folder and never call a real model: the agent loop runs
against a scripted mock LLM, provider adapters against a fake HTTP client, and the web UI through Streamlit's AppTest.
CI (Python 3.12 and 3.13) installs the hash-locked `requirements-lock.txt`, enforces 85 % coverage, checks that the
published tables match the saved per-case results, and fails if any offline eval case changes its pinned outcome.

## Project layout

```
partpilot/        normalize, clean, engine, allocator, perm, tools, agent, grounding, llm, offline, review, auth,
                  bootstrap, app (CLI)
streamlit_app.py  web UI (login, chat with verified facts, review, audit, data quality)
data/reference/   public BOMs (UNO Rev3, Pico, MK3S+) + SOURCES.md with pinned revisions
data/generate.py  seeded generator for synthetic stock / POs / substitutes + planted data problems + lineage
eval/             held-out and development sets, manifest, runner, summary, pinned offline outcomes
tests/            pytest suite (no key needed), incl. historical wrong answers as grounding fixtures
reports/          cleaning report, eval results, history (Nov 2026 runs, old rubric)
```

## Limitations

- The printer BOM is an approximation of the public kit manual, not an official bill of materials.
- The grounding check is rule-based: it catches unsupported numbers, contradicted substitute decisions, wrong record
  references and wrong spec values, not every possible misstatement. The verified tool facts are the authoritative part
  of an answer.
- Eval sets are small (18 and 20 authored questions), so the confidence intervals are wide; local models ran once each
  on a 4-core CPU laptop.
- The offline router handles one intent per question and no follow-ups; it exists so the demo works without a key
  and as the rules baseline in the eval.
- Demo identities live in a JSON file with PBKDF2 hashes; a real deployment would use the company's identity provider.

## License

Code: MIT ([LICENSE](LICENSE)). Reference BOM data: see [data/reference/SOURCES.md](data/reference/SOURCES.md)
(UNO data CC BY-SA 4.0; Pico data under Raspberry Pi's open design-file terms; MK3S+ printed-part names from a GPL-2.0 repository).
PartPilot is not affiliated with Arduino, Raspberry Pi or Prusa Research.
