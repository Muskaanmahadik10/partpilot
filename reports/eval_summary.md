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
