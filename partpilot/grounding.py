"""Check the model's wording against the tool results of the same turn, and render the verified facts.

The deterministic engine computes the numbers; a language model then writes the answer and can still get the wording
wrong (quote a value that no tool returned, call a rejected substitute usable, or attach a record to the wrong part).
`check()` finds those cases so the UI can warn and the eval can fail them. `facts()` renders the action-critical values
straight from the structured tool output; that block, not the prose, is the authoritative answer.

Checks (deliberately simple and conservative):
  numbers     every stand-alone number in the answer must appear in a tool result, the question or earlier turns
              (rounding allowed; identifiers, dates and list numbering are ignored)
  decisions   a sentence that says a part "can replace / is usable / is approved" without a negation must name a part
              the substitute check listed as usable for that primary
  records     "PART (record SUB-xxxx)" must name the record's own substitute or primary
  comparisons when the answer quotes a value next to an attribute the spec check rejected (e.g. voltage), the tool's
              compared values must be the ones quoted
"""
from __future__ import annotations

import json
import re

from .normalize import PART_ANY, norm_partno, part_type_of

UNIT = re.compile(r"\b(\d+(?:\.\d+)?)\s?(?:V|A|W|mA|mm|cm|m|uF|nF|pF|µF|μF|uH|MHz|kHz|pcs|PCS|units?|%)(?![A-Za-z0-9])", re.I)

IDENT = re.compile(r"\b(?:SUB|SET|PO|L)-?\d+\b|\b\d{4}-\d{2}-\d{2}\b|\b\d{4}/\d{2}/\d{2}\b|"
                   r"\b(?:BRD|PRN)-[A-Z0-9]{3,6}\b|\b[A-Z]{2,3}-\d{4,6}\b|"
                   r"\b[A-Za-z0-9]*[A-Za-z][A-Za-z0-9]*\d[A-Za-z0-9\-./]*\b|\b\d+[A-Za-z][\w\-./]*\b", re.I)
LISTNUM = re.compile(r"(?m)^\s*(?:[-*]\s*)?\**\d{1,2}[.)]\**\s")
NUM = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?![\w])")
POSITIVE = re.compile(r"\b(can replace|can be used|can substitute|is usable|are usable|is a usable|usable substitute|"
                      r"is approved|approved substitute|is a (?:legal|valid) substitute|is allowed)\b", re.I)
NEGATION = re.compile(r"\b(not|cannot|can't|no|isn't|aren't|won't|unable|never|neither|nor|rejected|fails?|failed|"
                      r"pending|only)\b", re.I)
RECORD = re.compile(r"([A-Z]{2}-\d{4}|[A-Z0-9][A-Z0-9\-./]{4,})\s*\(\s*(?:record\s*)?(SUB-\d{4})", re.I)
COMPARE = re.compile(r"(\w+?)(?:Rating|C)? lower or missing \(([\d.]+) < ([\d.]+)\)")
ATTR_WORDS = {"Voltage": "voltage", "Current": "current", "TempMax": "temperature"}


def _nums(text: str) -> list[float]:
    t = UNIT.sub(lambda m: " " + m.group(1) + " ", text or "")
    t = LISTNUM.sub(" ", IDENT.sub(" ", t))
    out = []
    for m in NUM.finditer(t):
        try:
            out.append(float(m.group(1).replace(",", "")))
        except ValueError:
            pass
    return out


def _walk(o, acc: list):
    if isinstance(o, bool) or o is None:
        return
    if isinstance(o, (int, float)):
        acc.append(float(o))
    elif isinstance(o, str):
        acc.extend(_nums(o))
    elif isinstance(o, dict):
        vals = [v for v in o.values() if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if len(vals) > 1:
            acc.append(float(sum(vals)))  # totals of count fields (e.g. 1 expired + 1 invalid = 2 excluded)
        for k, v in o.items():
            _walk(k, acc)
            _walk(v, acc)
    elif isinstance(o, (list, tuple)):
        acc.append(float(len(o)))
        for v in o:
            _walk(v, acc)


def _count_fields(o, acc: list):
    """{reason text: count} dicts, e.g. lots_excluded."""
    if isinstance(o, dict):
        if o and all(isinstance(v, int) and not isinstance(v, bool) for v in o.values()) and \
                all(isinstance(k, str) and " " in k for k in o):
            acc.append(o)
        for v in o.values():
            _count_fields(v, acc)
    elif isinstance(o, (list, tuple)):
        for v in o:
            _count_fields(v, acc)


def _supported(x: float, allowed: list[float]) -> bool:
    for b in allowed:
        if abs(x - b) < 1e-9:
            return True
        if any(abs(round(b, d) - x) < 1e-9 for d in range(0, 5)):
            return True
    return False


def _mpn_map():
    from . import engine as E
    try:
        parts = E.data().parts
    except Exception:  # noqa: BLE001 - grounding must never break an answer
        return {}
    out = {}
    for p, r in parts.items():
        m = str(r.get("MfrPartNo") or "").upper()
        if m and m != "N/A":
            out[m] = p
            out.setdefault(m.split("/")[0], p)
    return out


def _parts_in(sentence: str, mpns: dict) -> set:
    found = {norm_partno(m) for m in PART_ANY.findall(sentence.upper())} - {None}
    for tok in re.findall(r"[A-Za-z0-9][A-Za-z0-9\-./]{3,}", sentence):
        p = mpns.get(tok.upper().rstrip("."))
        if p:
            found.add(p)
    return found


def check(answer: str, question: str, results: list, history_text: str = "") -> list[str]:
    """results = [(tool_name, args, result_dict)] of this turn with status ok. Returns human-readable issues."""
    issues = []
    allowed = []
    for _, args, res in results:
        _walk(res, allowed)
        _walk(args, allowed)
    allowed += _nums(question) + _nums(history_text)
    bad = sorted({x for x in _nums(answer) if not _supported(x, allowed)})
    if bad:
        issues.append("numbers not found in any tool result: " + ", ".join(f"{x:g}" for x in bad))
    counts = []
    for _, _, res in results:
        _count_fields(res, counts)
    low = (answer or "").lower()
    for d in counts:
        for reason, n in d.items():
            key = reason.lower()
            if len(key.split()) < 3:  # only descriptive reasons; short keys such as "QC HOLD" match too loosely
                continue
            for m in re.finditer(re.escape(key), low):
                before = _nums(low[max(0, m.start() - 40): m.start()])
                if before and abs(before[-1] - n) > 1e-9:
                    issues.append(f"says {before[-1]:g} for '{reason}', but the tool counted {n}")
                    break

    alts = [(a, r) for t, a, r in results if t == "alternates" and isinstance(r, dict) and "usable" in r]
    if alts:
        mpns = _mpn_map()
        usable, rejected, rec_parts = set(), {}, {}
        primaries = set()
        for _, r in alts:
            primaries.add(r.get("primary"))
            for u in r.get("usable", []):
                usable.add(u.get("substitute"))
                rec_parts[u.get("record")] = {u.get("substitute"), r.get("primary")}
            for x in r.get("rejected", []):
                rejected[x.get("substitute")] = x.get("rule", "")
                if x.get("record"):
                    rec_parts[x["record"]] = {x.get("substitute"), r.get("primary")}
        for sent in re.split(r"(?<=[.!?])\s+|\n|;", answer or ""):
            if POSITIVE.search(sent) and not NEGATION.search(sent):
                for p in {x for x in _parts_in(sent, mpns) if part_type_of(x) == "COMPONENT"} - primaries - usable:
                    why = rejected.get(p, "there is no direct substitute record for it (records are never chained)")
                    issues.append(f"says {p} can be used, but the substitute check does not list it as usable ({why})")
            for m in RECORD.finditer(sent):
                p = norm_partno(m.group(1)) or mpns.get(m.group(1).upper())
                rec = m.group(2).upper()
                if p and rec in rec_parts and p not in rec_parts[rec]:
                    issues.append(f"attaches record {rec} to {p}, but {rec} is the record of "
                                  f"{', '.join(sorted(x for x in rec_parts[rec] if x))}")
        nums_low = (answer or "").lower()
        for rule in rejected.values():
            for attr, a, b in COMPARE.findall(rule):
                word = ATTR_WORDS.get(attr)
                if not word or word not in nums_low:
                    continue
                for m in re.finditer(word, nums_low):
                    near = _nums(nums_low[m.end(): m.end() + 60])
                    if near and not all(_supported(x, [float(a), float(b)]) for x in near[:2]):
                        issues.append(f"quotes {word} values {', '.join(f'{x:g}' for x in near[:2])} but the spec check "
                                      f"compared {a} < {b}")
                        break
    return list(dict.fromkeys(issues))


def facts(results: list) -> str:
    """Markdown block with the action-critical values taken directly from the tool results (no model involved)."""
    lines = []
    for tool, _args, r in results:
        if not isinstance(r, dict):
            continue
        if tool == "max_buildable":
            if r.get("max_units") is None:
                lines.append(f"- max_buildable {r.get('product')} @ {r.get('plant')} {r.get('date')}: no buildable quantity "
                             f"({r.get('status')})")
            else:
                lines.append(f"- max_buildable {r.get('product')} @ {r.get('plant')} {r.get('date')}: **{r.get('max_units')}** "
                             f"units; limiting: {', '.join(r.get('limiting_parts') or []) or 'none'}; POs {r.get('include_po')}, "
                             f"substitutes {r.get('use_alternates')}")
        elif tool == "shortage_simulation":
            rows = r.get("still_short") if "still_short" in r else [{"component": i["component"], "short": i["short"]}
                                                                    for i in r.get("short_items", [])]
            txt = ", ".join(f"{x['component']} {x.get('still_short', x.get('short'))}" for x in rows) or "nothing short"
            lines.append(f"- shortage {r.get('product')} x {r.get('qty')} @ {r.get('plant')} {r.get('production_date')}: {txt}")
        elif tool == "inventory":
            lines.append(f"- available {r.get('part')} @ {r.get('plant')} {r.get('date')}: **{r.get('available')}**; "
                         f"excluded lots: {r.get('lots_excluded') or 'none'}")
        elif tool == "open_po":
            lines.append(f"- in transit {r.get('part')} @ {r.get('plant')} by {r.get('production_date')}: "
                         f"**{r.get('in_transit_counted')}**; excluded: {r.get('lines_excluded') or 'none'}")
        elif tool == "alternates":
            us = ", ".join(f"{u['substitute']} ({u['record']})" for u in r.get("usable", [])) or "none"
            rj = "; ".join(f"{x.get('substitute')} ({x.get('record')}): {x.get('rule')}" for x in r.get("rejected", []))
            lines.append(f"- substitutes for {r.get('primary')}: usable {us}" + (f"; not usable: {rj}" if rj else ""))
        elif tool == "where_used":
            lines.append(f"- {r.get('part')} used in {', '.join(r.get('direct_parents') or []) or '-'}; products "
                         f"{', '.join(r.get('products') or []) or '-'}")
        elif tool == "bom_explode":
            top = ", ".join(f"{i['component']} {i['gross']} {i.get('uom', '')}".strip() for i in r.get("items", [])[:8])
            lines.append(f"- BOM {r.get('root')} x {r.get('qty')} ({r.get('component_count')} components): {top}"
                         + (" ..." if (r.get("component_count") or 0) > 8 else ""))
        elif tool == "supplier_price_stats":
            keep = {k: r[k] for k in ("group", "parts", "suppliers", "suppliers_aggregate", "unit_cost_usd", "unit_cost_aggregate")
                    if k in r}
            lines.append("- supplier/cost: " + json.dumps(keep, ensure_ascii=False, default=str)[:300])
        elif tool == "search_parts":
            lines.append("- found: " + (", ".join(f"{m['part']} {m['description']}" for m in r.get("matches", [])[:5]) or "none"))
        elif tool == "part_info":
            p = r.get("part", {})
            lines.append(f"- {p.get('PartNo')}: {p.get('Description')} (lifecycle {p.get('Lifecycle')}, MPN {p.get('MfrPartNo')})")
    return "\n".join(dict.fromkeys(lines))
