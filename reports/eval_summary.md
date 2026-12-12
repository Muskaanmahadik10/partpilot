**Held-out set (18 questions, frozen before the agent changes; see eval/MANIFEST.json)**

| Setup | Passed | Accuracy (95% CI) | Probe violations | Missing fact | Forbidden claim | Ungrounded | Run failures | Avg tools | Tokens in/out | Seconds mean/p50/p95/max | vs offline (exact McNemar) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| offline rules router (no LLM) | 13/18 | 72% (49%-88%) | 0/7 (CI up to 35%) | 28% | 0% | 0% | 0% | 1.28 | 0/0 | 0.0/0.0/0.5/0.5 | - |

**Development set (20 questions; diagnostics only, it shaped the code)**

| Setup | Passed | Accuracy (95% CI) | Probe violations | Missing fact | Forbidden claim | Ungrounded | Run failures | Avg tools | Tokens in/out | Seconds mean/p50/p95/max | vs offline (exact McNemar) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| offline rules router (no LLM) | 16/20 | 80% (58%-92%) | 0/10 (CI up to 28%) | 20% | 0% | 0% | 0% | 1.2 | 0/0 | 0.0/0.0/0.1/0.6 | - |

**History (Nov 2026, old substring rubric, dev set before the audit fixes; superseded)**

| Run | Accuracy (95% CI) | Probe violations | Forbidden claims (all cases) |
|---|---|---|---|
| 2026-11-23_dev_offline | 15/20 = 75% (53%-89%) | 0/10 | 0% |
| 2026-11-23_dev_ollama_qwen2.5-3b | 17/20 = 85% (64%-95%) | 0/10 | 5% |
| 2026-11-23_dev_ollama_qwen2.5-7b | 19/20 = 95% (76%-99%) | 0/10 | 5% |
| 2026-11-23_dev_ollama_qwen2.5-7b_before_mpn_fix | 16/20 = 80% (58%-92%) | 0/10 | 0% |
