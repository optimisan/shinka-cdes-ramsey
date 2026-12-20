#!/usr/bin/env python3
"""
Subproblems: the unit of work of the evolution + SAT loop (see REPORT.md, "Next steps").

A Subproblem on n vertices splits the C(n,2) vertex pairs into
    fixed edges, fixed non-edges, and GROUPS: each group is one SAT variable, and all of its
    pairs are edges together or non-edges together.
It may also carry extra CNF clauses over the group variables (auxiliary variables numbered above
the group count). `clauses_kind` says what they mean:
    "symmetry"     sound symmetry breaking: UNSAT still proves the groups+fixed family empty
    "restriction"  arbitrary extra constraints: UNSAT only proves THIS spec empty
Block-circulant layouts (many pairs per group, nothing fixed) and vertex extensions (most pairs
fixed, one pair per group) are both special cases; a generator can produce anything in between.

solve() runs the same CEGAR loop as sat_search.py (kernel lists violated K_r / independent
s-sets, each becomes a clause) with three additions:
  * optional degree bounds (off by default: measured no gain, see REPORT.md), always sound:  n - R(r, s-1) <= deg(v) <= R(r-1, s) - 1   (known values or
    upper bounds of R; unknown -> no bound), as cardinality constraints per vertex;
  * a CONFLICT budget (deterministic: the same spec always gets the same answer), with an
    optional wall-clock cap;
  * every witness is re-checked by ramsey_core AND by an independent networkx max-clique check.

CertStore keeps every result in SQLite. A stored UNSAT for a family also covers any spec that
REFINES it (same vertex labels; every fixed pair kept, every group either kept inside one group
or fixed to one value), because a refinement only removes graphs.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import time
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ramsey_core as core  # noqa: E402
import ramsey_kernel  # noqa: E402

Pair = Tuple[int, int]

# ----------------------------------------------------------------------------- Ramsey bounds

# Exact values and proven UPPER bounds only (any valid upper bound keeps degree bounds sound;
# a looser one just gives a weaker constraint). Conservative where newer, tighter bounds exist.
# Sources: Radziszowski, "Small Ramsey Numbers", Electron. J. Combin. DS1.
RAMSEY_UPPER: Dict[Tuple[int, int], int] = {
    (3, 3): 6, (3, 4): 9, (3, 5): 14, (3, 6): 18, (3, 7): 23, (3, 8): 28, (3, 9): 36,
    (3, 10): 42, (3, 11): 50,
    (4, 4): 18, (4, 5): 25, (4, 6): 41,
    (5, 5): 49,
}


def ramsey_upper(r: int, s: int) -> Optional[int]:
    if r > s:
        r, s = s, r
    if r == 1:
        return 1
    if r == 2:
        return s
    return RAMSEY_UPPER.get((r, s))


def degree_bounds(r: int, s: int, n: int) -> Tuple[int, int]:
    """Every vertex of an (r, s; n) graph: its neighbourhood is (r-1, s)-good, so
    deg <= R(r-1, s) - 1; its non-neighbourhood is (r, s-1)-good, so n-1-deg <= R(r, s-1) - 1."""
    up = ramsey_upper(r - 1, s)
    hi = n - 1 if up is None else min(n - 1, up - 1)
    lo_r = ramsey_upper(r, s - 1)
    lo = 0 if lo_r is None else max(0, n - lo_r)
    return lo, hi


# ----------------------------------------------------------------------------- the spec

def _norm(p) -> Pair:
    u, v = int(p[0]), int(p[1])
    if u == v:
        raise ValueError(f"loop pair ({u},{v})")
    return (u, v) if u < v else (v, u)


class Subproblem:
    def __init__(self, n: int, groups: Sequence[Sequence[Sequence[int]]],
                 fixed_edges: Iterable[Sequence[int]] = (), fixed_nonedges: Iterable[Sequence[int]] = (),
                 clauses: Iterable[Sequence[int]] = (), clauses_kind: str = "symmetry", label: str = "",
                 hint=None):
        if not 2 <= n <= 64:
            raise ValueError(f"n={n} outside [2, 64]")
        if clauses_kind not in ("symmetry", "restriction"):
            raise ValueError("clauses_kind must be 'symmetry' or 'restriction'")
        self.n = n
        self.groups: List[List[Pair]] = [sorted({_norm(p) for p in g}) for g in groups]
        self.fixed_edges: List[Pair] = sorted({_norm(p) for p in fixed_edges})
        self.fixed_nonedges: List[Pair] = sorted({_norm(p) for p in fixed_nonedges})
        self.clauses: List[List[int]] = [sorted({int(x) for x in c}, key=lambda x: (abs(x), x)) for c in clauses]
        self.clauses_kind = clauses_kind
        self.label = label
        # optional hint graph (rows or graph6): SAT starts each group at its majority value there.
        # It changes only how far a budget-limited run gets, never whether a graph exists.
        if isinstance(hint, str):
            from sat_search import from_graph6
            hint = from_graph6(hint)
        if hint is not None and len(hint) != n:
            raise ValueError(f"hint has {len(hint)} rows, expected n={n}")
        self.hint: Optional[List[int]] = list(hint) if hint is not None else None
        self.index: Dict[Pair, int] = {}
        for gi, g in enumerate(self.groups, 1):
            if not g:
                raise ValueError(f"group {gi} is empty")
            for p in g:
                self._claim(p, gi)
        for p in self.fixed_edges:
            self._claim(p, 0)
        for p in self.fixed_nonedges:
            self._claim(p, 0)
        if len(self.index) != n * (n - 1) // 2:
            missing = next((u, v) for v in range(n) for u in range(v) if (u, v) not in self.index)
            raise ValueError(f"pair {missing} is in no group and not fixed (every pair must be covered)")
        self._base = [0] * n
        for u, v in self.fixed_edges:
            self._base[u] |= 1 << v
            self._base[v] |= 1 << u

    def _claim(self, p: Pair, gi: int) -> None:
        if p[1] >= self.n:
            raise ValueError(f"pair {p} outside n={self.n}")
        if p in self.index:
            raise ValueError(f"pair {p} covered twice")
        self.index[p] = gi

    # --- interface used by the CEGAR loop
    @property
    def nvars(self) -> int:
        return len(self.groups)

    def var_of_pair(self, u: int, v: int) -> int:
        return self.index[(u, v) if u < v else (v, u)]

    def rows(self, model, K=None) -> List[int]:
        rows = list(self._base)
        for x in model:
            if 1 <= x <= self.nvars:
                for u, v in self.groups[x - 1]:
                    rows[u] |= 1 << v
                    rows[v] |= 1 << u
        return rows

    def name(self) -> str:
        return self.label or f"sp_{self.key()[:12]}"

    # --- serialisation and identity
    def to_dict(self) -> dict:
        d = {"n": self.n, "groups": self.groups, "fixed_edges": self.fixed_edges,
             "fixed_nonedges": self.fixed_nonedges, "clauses": self.clauses,
             "clauses_kind": self.clauses_kind, "label": self.label}
        if self.hint is not None:
            from sat_search import to_graph6
            d["hint"] = to_graph6(self.hint)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Subproblem":
        return cls(d["n"], d["groups"], d.get("fixed_edges", ()), d.get("fixed_nonedges", ()),
                   d.get("clauses", ()), d.get("clauses_kind", "symmetry"), d.get("label", ""),
                   d.get("hint"))

    def key(self) -> str:
        """Hash of a canonical form at these vertex labels: groups sorted, clause variables
        renumbered to match. (Not invariant under relabelling vertices: that needs nauty.)"""
        order = sorted(range(self.nvars), key=lambda i: self.groups[i])
        remap = {i + 1: rank + 1 for rank, i in enumerate(order)}
        cl = sorted(sorted((remap.get(abs(x), abs(x)) * (1 if x > 0 else -1) for x in c),
                           key=lambda x: (abs(x), x)) for c in self.clauses)
        canon = {"n": self.n, "g": [self.groups[i] for i in order], "e": self.fixed_edges,
                 "ne": self.fixed_nonedges, "c": cl, "ck": self.clauses_kind if cl else ""}
        if self.hint is not None:  # a budget-out depends on the hint (sat/unsat do not)
            canon["h"] = self.hint
        return hashlib.sha256(json.dumps(canon, separators=(",", ":")).encode()).hexdigest()

    def pair_state(self) -> Dict[Pair, object]:
        """pair -> ('g', group id) | True (fixed edge) | False (fixed non-edge)."""
        st: Dict[Pair, object] = {p: ("g", gi) for p, gi in self.index.items() if gi}
        for p in self.fixed_edges:
            st[p] = True
        for p in self.fixed_nonedges:
            st[p] = False
        return st

    def refines(self, other: "Subproblem") -> bool:
        """True if every graph of self is a graph of other's groups+fixed family (same labels)."""
        if self.n != other.n:
            return False
        mine = self.pair_state()
        for p in other.fixed_edges:
            if mine[p] is not True:
                return False
        for p in other.fixed_nonedges:
            if mine[p] is not False:
                return False
        for g in other.groups:
            # all pairs of other's group must be forced equal in self: one shared group, or all
            # fixed to the same value
            if len({mine[p] for p in g}) != 1:
                return False
        return True

    # --- constructors for the two families already in use
    @classmethod
    def block_circulant(cls, k: int, m: int, n: int, symmetry: bool = True) -> "Subproblem":
        from sat_search import BlockCirculant
        fam = BlockCirculant(k, m, n)
        groups: List[List[Pair]] = [[] for _ in range(fam.nvars)]
        for v in range(n):
            for u in range(v):
                groups[fam.var_of_pair(u, v) - 1].append((u, v))
        # vertex deletion can empty a group; renumber and drop empty ones
        keep = [i for i, g in enumerate(groups) if g]
        renum = {i + 1: j + 1 for j, i in enumerate(keep)}
        clauses = []
        if symmetry:
            top = fam.nvars
            aux_shift = len(keep) - top
            for c in fam.symmetry_clauses():
                if all(abs(x) > top or (abs(x) in renum) for x in c):
                    clauses.append([(renum[abs(x)] if abs(x) <= top else abs(x) + aux_shift) * (1 if x > 0 else -1)
                                    for x in c])
        return cls(n, [groups[i] for i in keep], clauses=clauses, clauses_kind="symmetry",
                   label=f"bc_k{k}_m{m}_N{k * m}_n{n}")

    @classmethod
    def extension(cls, base_rows: Sequence[int], t: int, label: str = "") -> "Subproblem":
        n0 = len(base_rows)
        n = n0 + t
        edges, non = [], []
        for v in range(n0):
            for u in range(v):
                (edges if (base_rows[u] >> v) & 1 else non).append((u, v))
        groups = [[(u, x)] for x in range(n0, n) for u in range(x)]
        return cls(n, groups, edges, non, label=label or f"ext_n0{n0}_t{t}")


# ----------------------------------------------------------------------------- verification

def independent_check(rows: Sequence[int], r: int, s: int) -> bool:
    """Second verifier, unrelated to ramsey_core and the C kernel: exact maximum clique of the
    graph and of its complement by networkx branch and bound."""
    import networkx as nx
    from networkx.algorithms.clique import max_weight_clique
    n = len(rows)
    g = nx.Graph()
    g.add_nodes_from(range(n))
    h = nx.Graph()
    h.add_nodes_from(range(n))
    for v in range(n):
        for u in range(v):
            (g if (rows[u] >> v) & 1 else h).add_edge(u, v)
    omega = max_weight_clique(g, weight=None)[1]
    alpha = max_weight_clique(h, weight=None)[1]
    return omega < r and alpha < s


# ----------------------------------------------------------------------------- SAT side

class _Solver:
    """python-sat wrapper: conflict budget (deterministic) plus an optional wall-clock cap."""

    def __init__(self, name: str):
        from pysat.solvers import Solver  # type: ignore
        self.s = Solver(name=name)
        self.name = name
        self.rate = None  # conflicts per second, measured

    def add(self, clause: Sequence[int]) -> None:
        self.s.add_clause(list(clause))

    def conflicts(self) -> int:
        return int(self.s.accum_stats().get("conflicts", 0))

    def solve(self, conflict_left: Optional[int], deadline: Optional[float]):
        """("sat", true vars) | ("unsat", None) | ("budget", None)."""
        if conflict_left is None and deadline is None:  # no budget at all: plain solve
            res = self.s.solve()
            return ("sat", [x for x in self.s.get_model() if x > 0]) if res else ("unsat", None)
        while True:
            chunk = 1 << 30 if conflict_left is None else conflict_left
            if deadline is not None:
                left = deadline - time.time()
                if left <= 0:
                    return ("budget", None)
                # size the chunk to ~1 s (or what is left) at the measured conflict rate
                est = 20_000 if self.rate is None else int(self.rate * min(1.0, left)) + 1
                chunk = min(chunk, max(500, est), 1 << 30)
            if chunk <= 0:
                return ("budget", None)
            c0, t0 = self.conflicts(), time.time()
            self.s.conf_budget(int(chunk))
            res = self.s.solve_limited()
            used, dt = self.conflicts() - c0, time.time() - t0
            if dt > 0.05 and used > 0:
                # conflicts get dearer as clauses pile up: follow a slowdown at once, a speed-up slowly
                now = used / dt
                self.rate = now if self.rate is None else min(now, self.rate * 1.5)
            if conflict_left is not None:
                conflict_left -= used
            if res is True:
                return ("sat", [x for x in self.s.get_model() if x > 0])
            if res is False:
                return ("unsat", None)
            if conflict_left is not None and conflict_left <= 0:
                return ("budget", None)


def _degree_clauses(sp: Subproblem, r: int, s: int, top: int):
    """Cardinality constraints lo <= deg(v) <= hi per vertex. Returns (clauses, new top, trivially_empty)."""
    from pysat.card import CardEnc, EncType  # type: ignore
    lo, hi = degree_bounds(r, s, sp.n)
    if lo > hi:  # no (r, s; n) graph at all
        return [], top, True
    out: List[List[int]] = []
    seen = set()
    fixed_deg = [bin(x).count("1") for x in sp._base]
    for v in range(sp.n):
        lits = sorted(sp.index[(min(u, v), max(u, v))] for u in range(sp.n) if u != v
                      and sp.index[(min(u, v), max(u, v))])
        c = fixed_deg[v]
        a, b = lo - c, hi - c
        if b < 0 or a > len(lits):
            return [], top, True
        key = (tuple(lits), a, b)
        if key in seen:
            continue
        seen.add(key)
        if b < len(lits):
            enc = CardEnc.atmost(lits=lits, bound=b, top_id=top, encoding=EncType.totalizer)
            out += enc.clauses
            top = max(top, enc.nv)
        if a > 0:
            enc = CardEnc.atleast(lits=lits, bound=a, top_id=top, encoding=EncType.totalizer)
            out += enc.clauses
            top = max(top, enc.nv)
    return out, top, False


def solve(sp: Subproblem, r: int, s: int, conflicts: Optional[int] = 2_000_000,
          seconds: Optional[float] = None, degree: bool = False, solver: str = "cadical195",
          cuts: int = 200, certs: Optional["CertStore"] = None, out_dir: Optional[str] = None,
          select=None) -> dict:
    """Exact search of one subproblem. Status: sat (verified twice), unsat, or budget."""
    if certs is not None:
        hit = certs.lookup(sp, r, s, conflicts)
        if hit is not None:
            return hit
    K = ramsey_kernel.load()
    if K is None:
        raise RuntimeError("compiled kernel unavailable")
    t0 = time.time()
    deadline = None if seconds is None else t0 + seconds
    base = dict(r=r, s=s, n=sp.n, family=sp.name(), key=sp.key(), nvars=sp.nvars)

    def finish(status, **extra):
        res = dict(base, status=status, seconds=round(time.time() - t0, 3), **extra)
        if certs is not None:
            certs.record(sp, r, s, res, conflicts)
        return res

    # the starting graph: the hint projected onto the spec. With these phases CaDiCaL's first model
    # is usually this graph itself, so it is reported apart (start_violations) and never counts as a
    # near miss that SAT found (best_violations). Computed before any early exit, so every result of
    # a hinted spec reports it.
    start_rows, phases = None, None
    if sp.hint is not None:
        phases = []
        for gi, g in enumerate(sp.groups, 1):
            on = sum((sp.hint[u] >> v) & 1 for u, v in g)
            phases.append(gi if 2 * on >= len(g) else -gi)
        from sat_search import to_graph6
        start_rows = sp.rows(phases)
        sg = K.graph(start_rows, limit=20_000_000)
        base.update(start_violations=sum(sg.count(r, s, 100_000)), start_graph6=to_graph6(start_rows))

    # fixed part alone already violates?  then the spec is empty with no search
    kr, is_ = core.violations(sp._base, sp.n, r, s, cap=1)
    fixed_only_bad = kr > 0  # fixed edges contain a K_r: no assignment can remove it
    if fixed_only_bad:
        return finish("unsat", reason="fixed edges contain K_r", conflicts=0, iterations=0, clauses=0)

    sat = _Solver(solver)
    if phases is not None:
        for gi in range(1, sp.nvars + 1):  # register every variable first: phases of unknown
            sat.add([gi, -gi])             # variables are dropped, and unseen ones come back false
        sat.s.set_phases(phases)
    top = max([sp.nvars] + [abs(x) for c in sp.clauses for x in c])
    for c in sp.clauses:
        sat.add(c)
    n_deg = 0
    if degree:
        dcl, top, empty = _degree_clauses(sp, r, s, top)
        if empty:
            return finish("unsat", reason="degree bounds", conflicts=0, iterations=0, clauses=0)
        for c in dcl:
            sat.add(c)
        n_deg = len(dcl)
    seen = set()
    iters = n_cl = 0
    best_v, best_rows = None, None   # near miss: fewest violations among SAT's graphs other than the start

    def near_miss():
        if best_rows is None:
            return {}
        from sat_search import to_graph6
        return dict(best_violations=best_v, best_graph6=to_graph6(best_rows))

    while True:
        iters += 1
        left = None if conflicts is None else conflicts - sat.conflicts()
        st, model = sat.solve(left, deadline)
        if st != "sat":
            return finish(st, conflicts=sat.conflicts(), iterations=iters, clauses=n_cl, degree_clauses=n_deg,
                          **(near_miss() if st == "budget" else {}))
        rows = sp.rows(model)
        g = K.graph(rows, limit=20_000_000)
        new = 0
        listed = 0
        fresh = []  # candidate clauses this iteration: (clause, is_indep, set)
        for indep, size in ((False, r), (True, s)):
            sets = g.list_sets(size, indep, cuts, seed=iters * 2 + indep)
            listed += len(sets) if len(sets) < cuts else sum(g.count(r, s, 100_000)[indep:indep + 1])
            for cset in sets:
                vs = {sp.var_of_pair(cset[a], cset[b]) for a in range(size) for b in range(a + 1, size)}
                vs.discard(0)
                if not vs:  # violation made of fixed pairs only: spec is empty
                    return finish("unsat", reason="violation inside fixed pairs", conflicts=sat.conflicts(),
                                  iterations=iters, clauses=n_cl, degree_clauses=n_deg)
                cl = tuple(sorted(vs)) if indep else tuple(sorted(-v for v in vs))
                if cl not in seen:
                    seen.add(cl)
                    fresh.append((cl, indep, tuple(cset)))
        if fresh and select is not None:
            # Clause-selection heuristic. Every candidate is a genuine violated set, so any subset is
            # sound; keep at least one clause so the loop always makes progress.
            chosen = [fresh[i] for i in select(fresh, dict(iteration=iters, n=sp.n, r=r, s=s,
                                                           nvars=sp.nvars, clauses_so_far=n_cl))]
            if not chosen:
                chosen = fresh[:1]
            for c in fresh:
                if c not in chosen:
                    seen.discard(c[0])  # unused candidates may be proposed again later
        else:
            chosen = fresh
        for cl, _, _ in chosen:
            sat.add(cl)
            new += 1
        n_cl += new
        if rows != start_rows and (best_v is None or listed < best_v):
            best_v, best_rows = listed, rows
        if new == 0:
            if g.aborted():
                return finish("error: kernel node limit", conflicts=sat.conflicts(), iterations=iters, clauses=n_cl)
            if core.violations(rows, sp.n, r, s, cap=1) != (0, 0):
                raise AssertionError("kernel listed no violation but ramsey_core found one")
            if not independent_check(rows, r, s):
                raise AssertionError("ramsey_core accepted a graph that the networkx check rejects")
            from sat_search import to_graph6, save_witness
            extra = dict(conflicts=sat.conflicts(), iterations=iters, clauses=n_cl, degree_clauses=n_deg,
                         graph6=to_graph6(rows), verified=["ramsey_core", "networkx"])
            if out_dir:
                extra["witness_file"] = save_witness(out_dir, r, s, rows, dict(base, **extra))
            return finish("sat", **extra)


# ----------------------------------------------------------------------------- certificates

def _pair_mask(pairs, n: int) -> int:
    m = 0
    for u, v in pairs:
        if u > v:
            u, v = v, u
        m |= 1 << (u * n + v)
    return m


class CertStore:
    """SQLite store of subproblem results. UNSAT rows whose clauses are none or symmetry-only
    prove the groups+fixed FAMILY empty and also cover every refinement of it."""

    def __init__(self, path: str):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.db = sqlite3.connect(path, timeout=120)  # several solver processes share one store
        self.db.execute("""CREATE TABLE IF NOT EXISTS certs (
            key TEXT, r INT, s INT, n INT, status TEXT, family_empty INT, conflicts INT,
            budget INT, spec TEXT, result TEXT, created REAL, PRIMARY KEY (key, r, s))""")
        self.db.commit()
        # empty families, loaded incrementally by rowid (rows written later, also by other processes,
        # are picked up on the next lookup): (r, s, n) -> [(edge mask, non-edge mask, rowid, name)].
        # Only the masks stay in memory (a quick necessary test for refinement); a family's spec is
        # parsed from the store only when its masks pass, so memory stays small as the store grows.
        self._fams: Dict[Tuple[int, int, int], list] = {}
        self._fam_rowid = 0

    def _empty_families(self, r: int, s: int, n: int) -> list:
        rows = self.db.execute(
            "SELECT rowid, r, s, n, spec, json_extract(result, '$.family') FROM certs "
            "WHERE rowid > ? AND status='unsat' AND family_empty=1 ORDER BY rowid", (self._fam_rowid,))
        for rowid, rr, ss, nn, spec, name in rows:
            d = json.loads(spec)
            self._fams.setdefault((rr, ss, nn), []).append(
                (_pair_mask(d.get("fixed_edges", []), nn), _pair_mask(d.get("fixed_nonedges", []), nn),
                 rowid, name or ""))
            self._fam_rowid = rowid
        return self._fams.get((r, s, n), [])

    def lookup(self, sp: Subproblem, r: int, s: int, budget: Optional[int]) -> Optional[dict]:
        row = self.db.execute("SELECT status, budget, result FROM certs WHERE key=? AND r=? AND s=?",
                              (sp.key(), r, s)).fetchone()
        if row is not None:
            status, old_budget, result = row
            # a budget-out only answers a request with no larger budget
            if status in ("sat", "unsat") or (budget is not None and old_budget is not None
                                              and old_budget >= budget):
                return dict(json.loads(result), cached=True)
        fe, fn = _pair_mask(sp.fixed_edges, sp.n), _pair_mask(sp.fixed_nonedges, sp.n)
        for m_e, m_n, rowid, fam_name in self._empty_families(r, s, sp.n):
            # a refinement fixes every pair the family fixes, to the same value
            if m_e & ~fe or m_n & ~fn:
                continue
            spec = self.db.execute("SELECT spec FROM certs WHERE rowid=?", (rowid,)).fetchone()
            if spec is not None and sp.refines(Subproblem.from_dict(json.loads(spec[0]))):
                return dict(r=r, s=s, n=sp.n, family=sp.name(), key=sp.key(), nvars=sp.nvars,
                            status="unsat", cached=True, reason=f"refines empty family {fam_name}")
        return None

    def record(self, sp: Subproblem, r: int, s: int, res: dict, budget: Optional[int]) -> None:
        if res["status"] not in ("sat", "unsat", "budget"):
            return
        fam_empty = int(res["status"] == "unsat" and (not sp.clauses or sp.clauses_kind == "symmetry"))
        self.db.execute("INSERT OR REPLACE INTO certs VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (sp.key(), r, s, sp.n, res["status"], fam_empty, res.get("conflicts"),
                         budget, json.dumps(sp.to_dict()), json.dumps(res), time.time()))
        self.db.commit()

    def count(self) -> Dict[str, int]:
        return dict(self.db.execute("SELECT status, COUNT(*) FROM certs GROUP BY status").fetchall())
