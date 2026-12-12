"""One exact allocation model for stock, open POs and legal substitutes (mixed-integer program, scipy/HiGHS).

Both `max_buildable` and `shortage_after_alternates` use this model, so a spare part can never be counted twice and
the answer does not depend on BOM row order.

Variables
  n        product units (integer; fixed for a shortage check, maximised for max-build)
  x_v      whole parent assemblies switched to substitute option v (integer). An option is one substitute record, or a
           matched set (all its records switch together on the same parent assembly).
  short_k  uncovered quantity of part k (continuous; only in the shortage check)
Constraints
  supply   for every part k:  r_k*n - sum_v frees_v[k]*x_v + sum_v uses_v[k]*x_v - short_k <= supply_k
           (r_k = need per product unit incl. scrap; supply_k = RELEASED stock (+ counted open POs), rounded down to
           whole pieces or to 0.01 m, which is the same as rounding the gross need up)
  assembly for every (primary, parent): sum of options that free it <= parent assemblies needed (no mixing: an
           assembly is switched as a whole)
Objective
  max-build: maximise n; then, with n fixed, minimise sum(priority_v * x_v) so lower Priority numbers are preferred.
  shortage : minimise total shortage first, then the same priority tie-break.
"""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

BIG_N = 10**9


def _cap(supply, uom):
    if supply == math.inf:
        return math.inf
    return math.floor(supply * 100 + 1e-9) / 100 if uom == "M" else math.floor(supply + 1e-9)


class Model:
    """Builds the option list once for (product, plant, day); solves many variants cheaply."""

    def __init__(self, E, product, plant, day, include_po=True, use_alternates=True):
        D = E.data()
        self.E, self.D, self.product, self.plant, self.day = E, D, product, plant, day
        ex = E.explode(product, 1, day)
        self.explosion = ex
        self.status = "ok"
        if not ex["positions"]:
            self.status = "no_effective_bom"
        elif ex["assemblies_without_bom"]:
            self.status = "incomplete_bom"
        self.r = defaultdict(float)
        for p in ex["positions"]:
            self.r[p["component"]] += p["qty_per_unit"]
        # per (component, parent): quantity per parent assembly and parent assemblies per product unit
        self.per_parent, self.ppu = {}, {}
        for (c, par) in {(p["component"], p["parent"]) for p in ex["positions"]}:
            lines = [ln for ln in D.children.get(par, []) if ln["Child"] == c and E.eff(ln, day)]
            pp = sum(ln["Qty"] * (1 + ln["Scrap"]) for ln in lines)
            qpu = sum(p["qty_per_unit"] for p in ex["positions"] if p["component"] == c and p["parent"] == par)
            self.per_parent[(c, par)] = pp
            self.ppu[(c, par)] = qpu / pp if pp else 0.0
        self.options = []  # dicts: key, parent, priority, frees{part: qty/assembly}, uses{part: qty/assembly}, records
        seen = set()
        if use_alternates:
            for (c, par) in sorted(self.per_parent):
                for o in E.alternate_options(c, par, product, day)["usable"]:
                    if o["matched_set"]:
                        key = (par, "SET", o["matched_set"])
                        if key in seen:
                            continue
                        b = E.set_ok(o["matched_set"], par, product, day)
                        if not b["all_usable"]:
                            continue
                        members = [(m["primary"], m["substitute"], m["ratio"], m["record"]) for m in b["members"]]
                    else:
                        key = (par, "REC", o["record"], c)
                        if key in seen:
                            continue
                        members = [(c, o["substitute"], o["ratio"], o["record"])]
                    if any(self.per_parent.get((pm, par), 0) <= 0 for pm, _, _, _ in members):
                        continue  # a set member's primary is not on this parent assembly
                    seen.add(key)
                    frees, uses = defaultdict(float), defaultdict(float)
                    for pm, sm, ratio, _ in members:
                        frees[pm] += self.per_parent[(pm, par)]
                        uses[sm] += self.per_parent[(pm, par)] * ratio
                    self.options.append({"key": key, "parent": par, "priority": o["priority"], "frees": dict(frees),
                                         "uses": dict(uses), "records": [(pm, sm, rec) for pm, sm, _, rec in members],
                                         "matched_set": o["matched_set"]})
        parts = set(self.r)
        for o in self.options:
            parts |= set(o["frees"]) | set(o["uses"])
        self.parts = sorted(parts)
        self.supply = {}
        for k in self.parts:
            s = E.available(k, plant, day)["available"]
            if include_po:
                s += E.in_transit(k, plant, day)["in_transit"]
            self.supply[k] = s

    # ------------------------------------------------------------------ solver core
    def _solve(self, n_fixed=None, with_short=False, overrides=None, objective="max_n", n_value=None):
        overrides = overrides or {}
        P, O = self.parts, self.options
        nv = 1                               # n
        nx = len(O)                          # x_v
        ns = len(P) if with_short else 0     # short_k
        N = nv + nx + ns
        rows, lo, hi = [], [], []
        for i, k in enumerate(P):
            row = np.zeros(N)
            row[0] = self.r.get(k, 0.0)
            for j, o in enumerate(O):
                row[1 + j] = -o["frees"].get(k, 0.0) + o["uses"].get(k, 0.0)
            if with_short:
                row[1 + nx + i] = -1.0
            cap = _cap(overrides.get(k, self.supply[k]), self.D.parts[k]["UoM"])
            if cap == math.inf:
                continue
            rows.append(row)
            lo.append(-np.inf)
            hi.append(cap + 1e-7)
        for (c, par), ppu in self.ppu.items():
            idx = [j for j, o in enumerate(O) if o["parent"] == par and c in o["frees"]]
            if not idx:
                continue
            row = np.zeros(N)
            row[0] = -ppu
            for j in idx:
                row[1 + j] = 1.0
            rows.append(row)
            lo.append(-np.inf)
            hi.append(1e-7)
        n_lo, n_hi = (n_fixed, n_fixed) if n_fixed is not None else (0, BIG_N)
        lb = np.zeros(N)
        ub = np.full(N, np.inf)
        lb[0], ub[0] = n_lo, n_hi
        integrality = np.zeros(N)
        integrality[: 1 + nx] = 1
        c = np.zeros(N)
        if objective == "max_n":
            c[0] = -1.0
        elif objective == "priority":
            for j, o in enumerate(O):
                c[1 + j] = float(o["priority"] or 1)
        elif objective == "min_short":
            weight = 1.0 + sum(float(o["priority"] or 1) for o in O) * 1e3
            for i in range(ns):
                c[1 + nx + i] = weight
            for j, o in enumerate(O):
                c[1 + j] = float(o["priority"] or 1)
        cons = [LinearConstraint(np.array(rows), np.array(lo), np.array(hi))] if rows else []
        res = milp(c=c, constraints=cons, integrality=integrality, bounds=Bounds(lb, ub))
        if res.status != 0 or res.x is None:
            return None
        return res.x

    def feasible(self, n, overrides=None):
        return self._solve(n_fixed=n, overrides=overrides, objective="priority") is not None

    def plan(self, x):
        out = []
        for j, o in enumerate(self.options):
            use = int(round(x[1 + j]))
            if use > 0:
                for pm, sm, rec in o["records"]:
                    out.append({"primary": pm, "parent": o["parent"], "assemblies_switched": use, "substitute": sm,
                                "record": rec, "matched_set": o["matched_set"]})
        return out

    # ------------------------------------------------------------------ public operations
    def max_units(self):
        if self.status == "no_effective_bom":
            return None, None
        x = self._solve(objective="max_n")
        best = int(round(x[0])) if x is not None else 0
        return best, self._solve(n_fixed=best, objective="priority")

    def limiting(self, best):
        """Parts whose supply binds: relaxing that part alone allows one more unit; if no single part does (two parts
        bind together), the parts that are short without substitutes are tested with all other short parts relaxed."""
        if best is None:
            return []
        single = [k for k in self.parts if self.supply[k] != math.inf and self.feasible(best + 1, {k: math.inf})]
        if single:
            return single
        cand = [k for k in self.parts if self.r.get(k, 0) and
                self.E.round_up((best + 1) * self.r[k], self.D.parts[k]["UoM"]) > self.supply[k] + 1e-9]
        out = []
        for k in cand:
            if not self.feasible(best + 1, {o: math.inf for o in cand if o != k}):
                out.append(k)
        return out

    def shortage(self, qty):
        x = self._solve(n_fixed=qty, with_short=True, objective="min_short")
        nx = len(self.options)
        short = {k: x[1 + nx + i] for i, k in enumerate(self.parts)}
        return x, short
