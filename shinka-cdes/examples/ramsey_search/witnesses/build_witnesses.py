"""Collect published Ramsey lower-bound witnesses (classical cells R(K_r, K_s)) into one JSON file.

    python build_witnesses.py --dl DOWNLOAD_DIR [--time 120] [--max-check-n 400] [--jobs 2]

DOWNLOAD_DIR holds one folder per source (fetch_sources.sh fills it):
  leaps/   daniel-munro/leaps-in-bounds, certificates/ramsey/ramsey-R-S-lower-L.{g6,yml}
  allen/   jamesal1/ramsey_records, records.json + graphs/*.g6 (classical cells only)
  tears/   tearsofphoenix/ramsey-lower-bounds, witnesses/*.g6
  gr/      google-research ramsey_number_bounds/improved_bounds/*.txt (AlphaEvolve)
  mckay/   McKay's data page: r46_35some.g6, r55_42some.g6, r39_35.g6

Each graph is checked here: no clique of size r and no independent set of size s. The search is
exact (bitset branch and bound with a greedy-colouring bound) under a time limit per graph, and is
skipped above --max-check-n vertices. "verified" is true, false, "timeout" or "skipped".

Output: frontier_witnesses.json next to this script, with
  cells:     per cell the best lower bound in the file and the index of its witness
  witnesses: r, s, n, bound ("R(r,s) >= n+1"), source, url, date, notes, graph6, verified
Load a graph with from_graph6() below: row u is an int bitmask, bit v set iff uv is an edge.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import time
import urllib.parse
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
GR_URL = ("https://github.com/google-research/google-research/blob/master/"
          "ramsey_number_bounds/improved_bounds/")
MCKAY_URL = "https://users.cecs.anu.edu.au/~bdm/data/"
MCKAY_FILES = {"r46_35some.g6": (4, 6), "r55_42some.g6": (5, 5), "r39_35.g6": (3, 9)}


# ---------------------------------------------------------------- graph6

def from_graph6(line: str) -> list[int]:
    data = [ord(c) - 63 for c in line.strip()]
    if data[0] == 63:
        if data[1] == 63:
            n = 0
            for x in data[2:8]:
                n = (n << 6) | x
            data = data[8:]
        else:
            n = (data[1] << 12) | (data[2] << 6) | data[3]
            data = data[4:]
    else:
        n = data[0]
        data = data[1:]
    bits = []
    for x in data:
        bits.extend((x >> (5 - i)) & 1 for i in range(6))
    rows = [0] * n
    k = 0
    for v in range(1, n):
        for u in range(v):
            if bits[k]:
                rows[u] |= 1 << v
                rows[v] |= 1 << u
            k += 1
    return rows


def to_graph6(rows: list[int]) -> str:
    n = len(rows)
    if n < 63:
        head = [n]
    elif n < 258048:
        head = [63, (n >> 12) & 63, (n >> 6) & 63, n & 63]
    else:
        head = [63, 63] + [(n >> (6 * i)) & 63 for i in range(5, -1, -1)]
    bits = [(rows[u] >> v) & 1 for v in range(1, n) for u in range(v)]
    bits += [0] * (-len(bits) % 6)
    body = [sum(bits[i + j] << (5 - j) for j in range(6)) for i in range(0, len(bits), 6)]
    return "".join(chr(x + 63) for x in head + body)


# ---------------------------------------------------------------- parsing

def parse_matrix_txt(text: str) -> list[int]:
    """numpy-printed matrix: '[[0 1 ...]\\n [1 0 ...]]', rows may wrap over lines."""
    rows_txt = re.findall(r"\[([01\s]+)\]", text)
    mat = [[int(c) for c in rt.split()] for rt in rows_txt]
    n = len(mat)
    if any(len(row) != n for row in mat):
        raise ValueError(f"not square: {n} rows, lengths {sorted({len(r) for r in mat})}")
    for u in range(n):
        if mat[u][u]:
            raise ValueError(f"loop at {u}")
        for v in range(u + 1, n):
            if mat[u][v] != mat[v][u]:
                raise ValueError(f"asymmetric at {u},{v}")
    return [sum(1 << v for v in range(n) if mat[u][v]) for u in range(n)]


# ---------------------------------------------------------------- exact checks

class Timeout(Exception):
    pass


def has_clique(rows: list[int], k: int, deadline: float) -> bool:
    """True iff the graph has a clique of size k (exact; raises Timeout past deadline)."""
    n = len(rows)
    calls = [0]

    def colour_bound(cand: int):
        # greedy colouring of cand; returns vertices in colour order with their colour numbers
        out = []
        colour = 0
        left = cand
        while left:
            colour += 1
            avail = left
            while avail:
                low = avail & -avail
                v = low.bit_length() - 1
                avail &= ~low & ~rows[v]
                left &= ~low
                out.append((v, colour))
        return out

    def expand(size: int, cand: int) -> bool:
        calls[0] += 1
        if calls[0] & 1023 == 0 and time.time() > deadline:
            raise Timeout
        for v, c in reversed(colour_bound(cand)):
            if size + c < k:
                return False
            if size + 1 >= k:
                return True
            if expand(size + 1, cand & rows[v]):
                return True
            cand &= ~(1 << v)
        return False

    return expand(0, (1 << n) - 1)


def complement(rows: list[int]) -> list[int]:
    n = len(rows)
    full = (1 << n) - 1
    return [(~rows[u] & full) & ~(1 << u) for u in range(n)]


def check(args):
    key, r, s, rows, seconds = args
    t0 = time.time()
    deadline = t0 + seconds
    try:
        bad = has_clique(rows, r, deadline) or has_clique(complement(rows), s, deadline)
        verdict = not bad
    except Timeout:
        verdict = "timeout"
    return key, verdict, round(time.time() - t0, 2)


# ---------------------------------------------------------------- sources

LEAPS_URL = "https://github.com/daniel-munro/leaps-in-bounds/blob/main/certificates/ramsey/"
ALLEN_URL = "https://github.com/jamesal1/ramsey_records/blob/main/"
TEARS_URL = "https://github.com/tearsofphoenix/ramsey-lower-bounds/blob/main/witnesses/"


def _yml_field(text: str, key: str) -> str:
    m = re.search(rf"^{key}:\s*(>-\s*\n)?(.*?)(?=^\w+:|\Z)", text, re.M | re.S)
    return re.sub(r"\s+", " ", m.group(2)).strip() if m else ""


def load_leaps(d):
    for path in sorted(glob.glob(os.path.join(d, "ramsey-*-lower-*.g6"))):
        name = os.path.basename(path)
        r, s, L = map(int, re.match(r"ramsey-(\d+)-(\d+)-lower-(\d+)\.g6$", name).groups())
        yml = path[:-3] + ".yml"
        meta = open(yml).read() if os.path.exists(yml) else ""
        yield dict(r=r, s=s, L=L, rows=from_graph6(open(path).read()),
                   source="Leaps in Bounds (leapsinbounds.org)", url=LEAPS_URL + name,
                   date=_yml_field(meta, "date"),
                   notes=(_yml_field(meta, "submitted_by") + ": " + _yml_field(meta, "notes"))[:600])


def load_allen(d):
    recs = json.load(open(os.path.join(d, "records.json")))
    for e in recs:
        m = re.match(r"R\(K(\d+), ?K(\d+)\)$", e["cell"])
        if not m:
            continue
        r, s = map(int, m.groups())
        path = os.path.join(d, e["files"]["graph6"]["path"])
        if not os.path.exists(path):
            continue
        yield dict(r=r, s=s, L=int(e["lower_bound"]), rows=from_graph6(open(path).read()),
                   source="jamesal1/ramsey_records", url=ALLEN_URL + e["files"]["graph6"]["path"],
                   date=e.get("found", ""), notes=e.get("method_short", "")[:600])


def load_tears(d):
    for path in sorted(glob.glob(os.path.join(d, "R*_n*.g6"))):
        name = os.path.basename(path)
        a, b, n = map(int, re.match(r"R(\d+)_(\d+)_n(\d+)\.g6$", name).groups())
        r, s = min(a, b), max(a, b)
        rows = from_graph6(open(path).read())
        if a > b:   # file stores the graph for R(b, a) as R(a, b): use the complement
            rows = complement(rows)
        yield dict(r=r, s=s, L=n + 1, rows=rows, source="tearsofphoenix/ramsey-lower-bounds",
                   url=TEARS_URL + name, date="2026-12", notes="")


def load_gr(d):
    for path in sorted(glob.glob(os.path.join(d, "*.txt"))):
        name = os.path.basename(path)
        m = re.match(r"R\((\d+),\s*(\d+)\)\s*>=\s*(\d+)\.txt$", name)
        if m:
            r, s, L = map(int, m.groups())
            yield dict(r=r, s=s, L=L, rows=parse_matrix_txt(open(path).read()),
                       source="google-research ramsey_number_bounds (AlphaEvolve)",
                       url=GR_URL + urllib.parse.quote(name), date="", notes="")


def load_mckay(d):
    for fname, (r, s) in MCKAY_FILES.items():
        path = os.path.join(d, fname)
        if not os.path.exists(path):
            continue
        for i, line in enumerate(l for l in open(path) if l.strip()):
            rows = from_graph6(line)
            yield dict(r=r, s=s, L=len(rows) + 1, rows=rows, source=f"McKay Ramsey data page, {fname} #{i}",
                       url=MCKAY_URL + fname, date="", notes="")


# ---------------------------------------------------------------- main

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dl", required=True, help="download folder with leaps/ allen/ tears/ gr/ mckay/")
    ap.add_argument("--time", type=float, default=120.0, help="check time limit per graph, seconds")
    ap.add_argument("--max-check-n", type=int, default=400)
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--out", default=os.path.join(HERE, "frontier_witnesses.json"))
    a = ap.parse_args()

    entries, seen = [], set()
    for loader, sub in ((load_leaps, "leaps"), (load_allen, "allen"), (load_tears, "tears"),
                        (load_gr, "gr"), (load_mckay, "mckay")):
        d = os.path.join(a.dl, sub)
        if not os.path.isdir(d):
            print(f"missing source folder {d}, skipped")
            continue
        for e in loader(d):
            e["n"] = len(e["rows"])
            if e["n"] != e["L"] - 1:
                print(f"skip {e['url']}: {e['n']} vertices for bound {e['L']}")
                continue
            e["graph6"] = to_graph6(e["rows"])
            key = (e["r"], e["s"], e["graph6"])
            if key in seen:   # same graph from two sources: keep the first
                continue
            seen.add(key)
            e["bound"] = f"R({e['r']},{e['s']}) >= {e['L']}"
            n = e["n"]
            e["density"] = round(sum(bin(x).count("1") for x in e["rows"]) / max(1, n * (n - 1)), 4)
            entries.append(e)

    jobs = [(i, e["r"], e["s"], e["rows"], a.time) for i, e in enumerate(entries) if e["n"] <= a.max_check_n]
    for e in entries:
        e["verified"], e["check_seconds"] = "skipped", 0.0
    jobs.sort(key=lambda j: len(j[3]))
    with Pool(a.jobs) as pool:
        for i, verdict, secs in pool.imap_unordered(check, jobs):
            e = entries[i]
            e["verified"], e["check_seconds"] = verdict, secs
            if verdict is not True or e["n"] > 60:
                print(f"{e['bound']:<20} n={e['n']:<5} {e['source'][:28]:<28} verified={verdict} ({secs}s)",
                      flush=True)

    entries.sort(key=lambda e: (e["r"], e["s"], -e["L"], e["source"]))
    out, cells = [], {}
    for e in entries:
        e.pop("rows")
        key = f"{e['r']},{e['s']}"
        if key not in cells and e["verified"] is not False:
            cells[key] = dict(r=e["r"], s=e["s"], best_lower_bound=e["L"], witness_index=len(out),
                              source=e["source"])
        out.append({k: e[k] for k in ("r", "s", "n", "bound", "source", "url", "date", "notes",
                                      "verified", "check_seconds", "density", "graph6")})
    doc = {
        "note": ("Published witnesses for classical Ramsey lower bounds. An n-vertex graph with no K_r and no "
                 "independent set of size s proves R(r,s) >= n+1. 'cells' gives the best bound in this file per "
                 "cell; it is only as current as the sources on the build date (several were updated daily in "
                 "Dec 2026). 'verified' is this script's exact check: true, false, 'timeout', or 'skipped' above "
                 f"{a.max_check_n} vertices (those rely on the source's own verification)."),
        "built": time.strftime("%Y-%m-%d"),
        "cells": cells,
        "witnesses": out,
    }
    with open(a.out, "w") as f:
        json.dump(doc, f, indent=1)
    print(f"wrote {len(out)} witnesses for {len(cells)} cells to {a.out}")


if __name__ == "__main__":
    main()
