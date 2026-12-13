"""
ctypes wrapper around base_kernel.c: multiword bitset graphs (n <= 4096) and an exact
BBMC clique search. NOTHING here is evolved.

    import base_kernel as bk
    K = bk.load()                          # raises if no C compiler
    g = K.circulant(251, S)                # or K.graph(rows), rows = n python-int bitmasks
    g.find_independent(19, subset=g.non_nbrs(0))      -> Search(status, verts, nodes)
    g.count_cliques(3, subset=g.nbrs(0))              -> Count(count, exact, nodes)
    g.independence_number(subset=..., lb=1)           -> Max(size, verts, exact, nodes)

Vertex sets are python ints used as bitmasks (bit v = vertex v). Every search takes a node
limit (`limit`, 0 = none); a search that hits it reports status "limit" / exact=False.

The library is compiled on first use into .build/ (keyed by a hash of the source).
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import platform
import subprocess
import sys
import tempfile
from typing import Iterable, List, NamedTuple, Optional, Sequence

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "base_kernel.c")
BUILD_DIR = os.path.join(HERE, ".build")
MAX_N = 4096
MODE_DECIDE, MODE_COUNT, MODE_MAX, MODE_LIST = 0, 1, 2, 3
_u64 = ctypes.c_uint64
_ll = ctypes.c_longlong
_MASK = (1 << 64) - 1
_FLAG_SETS = (["-O3", "-march=native"], ["-O3", "-mcpu=native"], ["-O3"])


class Search(NamedTuple):
    status: str            # "found" | "none" | "limit"
    verts: Optional[List[int]]
    nodes: int


class Count(NamedTuple):
    count: int             # capped at `cap`; a lower bound when exact is False
    exact: bool            # False if the node limit was hit (count is then a lower bound)
    nodes: int


class Max(NamedTuple):
    size: int              # largest clique found (>= lb if any exists); 0 if none >= lb
    verts: List[int]
    exact: bool            # True: proven maximum (or proven that none of size >= lb exists)
    nodes: int


def _build() -> str:
    with open(SRC, "rb") as f:
        digest = hashlib.sha256(f.read() + platform.machine().encode()).hexdigest()[:12]
    ext = ".dylib" if sys.platform == "darwin" else ".so"
    path = os.path.join(BUILD_DIR, f"base_kernel_{digest}{ext}")
    if os.path.exists(path):
        return path
    os.makedirs(BUILD_DIR, exist_ok=True)
    cc = os.environ.get("CC", "cc")
    errs = []
    for flags in _FLAG_SETS:
        fd, tmp = tempfile.mkstemp(dir=BUILD_DIR, suffix=ext)
        os.close(fd)
        try:
            p = subprocess.run([cc, *flags, "-shared", "-fPIC", SRC, "-o", tmp],
                               capture_output=True, text=True, timeout=120)
            if p.returncode == 0:
                os.replace(tmp, path)   # atomic: racing builders produce identical files
                return path
            errs.append(p.stderr[-500:])
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    raise RuntimeError("could not compile base_kernel.c:\n" + "\n".join(errs))


def to_words(x: int, W: int) -> List[int]:
    return [(x >> (64 * w)) & _MASK for w in range(W)]


def from_words(ws: Sequence[int]) -> int:
    x = 0
    for w in reversed(ws):
        x = (x << 64) | w
    return x


def bits(x: int) -> List[int]:
    out = []
    while x:
        low = x & -x
        out.append(low.bit_length() - 1)
        x ^= low
    return out


class VSet(int):
    """A vertex set: a plain int bitmask (bit v = vertex v) that can also be iterated
    (ascending vertex ids) and measured with len(). Bit operations return plain ints."""

    __slots__ = ()

    def __iter__(self):
        return iter(bits(self))

    def __len__(self):
        return bin(self).count("1")

    def __contains__(self, v):
        return v >= 0 and bool((self >> v) & 1)


class Graph:
    """A graph held in C. Use Kernel.graph / Kernel.circulant to make one."""

    def __init__(self, kernel: "Kernel", handle: int):
        self._k = kernel
        self._h = handle
        L = kernel._lib
        self.n = L.bg_n(handle)
        self.W = L.bg_W(handle)
        buf = (_u64 * (self.n * self.W))()
        L.bg_rows(handle, buf)
        W = self.W
        self.rows: List[int] = [from_words(buf[u * W:(u + 1) * W]) for u in range(self.n)]
        self.full = (1 << self.n) - 1

    def __del__(self):
        h, self._h = getattr(self, "_h", None), None
        if h:
            self._k._lib.bg_free(h)

    # ---- plain set helpers (python ints) ----
    def nbrs(self, v: int) -> VSet:
        return VSet(self.rows[v])

    def non_nbrs(self, v: int) -> VSet:
        return VSet(self.full & ~self.rows[v] & ~(1 << v))

    def has_edge(self, u: int, v: int) -> bool:
        return bool((self.rows[u] >> v) & 1)

    def degree(self, v: int) -> int:
        return bin(self.rows[v]).count("1")

    # ---- searches ----
    def _call(self, comp: bool, subset: Optional[int], mode: int, t: int, cap: int, limit: int):
        sub = None if subset is None else (_u64 * self.W)(*to_words(subset & self.full, self.W))
        size = max(1, cap * t) if mode == MODE_LIST else self.n + 1
        out = (ctypes.c_int * size)()
        stats = (_ll * 2)()
        ret = self._k._lib.bg_clique(self._h, 1 if comp else 0, sub, mode, int(t), int(cap),
                                     int(limit), out, stats)
        return ret, out, int(stats[0]), bool(stats[1])

    def find_clique(self, t: int, subset: Optional[int] = None, limit: int = 0,
                    complement: bool = False) -> Search:
        """Exact: a clique of size t inside `subset` (None = all vertices), or a proof of none."""
        ret, out, nodes, _ = self._call(complement, subset, MODE_DECIDE, t, 1, limit)
        if ret == 1:
            return Search("found", sorted(out[:t]), nodes)
        return Search("none" if ret == 0 else "limit", None, nodes)

    def find_independent(self, t: int, subset: Optional[int] = None, limit: int = 0) -> Search:
        return self.find_clique(t, subset, limit, complement=True)

    def count_cliques(self, t: int, subset: Optional[int] = None, cap: int = 10 ** 9,
                      limit: int = 0, complement: bool = False) -> Count:
        """Number of t-cliques inside `subset`, capped at `cap` (branch-and-bound pruned)."""
        ret, _, nodes, aborted = self._call(complement, subset, MODE_COUNT, t, cap, limit)
        return Count(int(ret), not aborted, nodes)

    def count_independent(self, t: int, subset: Optional[int] = None, cap: int = 10 ** 9,
                          limit: int = 0) -> Count:
        return self.count_cliques(t, subset, cap, limit, complement=True)

    def list_cliques(self, t: int, subset: Optional[int] = None, cap: int = 1000, limit: int = 0,
                     complement: bool = False):
        """Up to `cap` distinct t-cliques inside `subset`: (list of sorted vertex lists, exact).
        exact is False if the node limit was hit; len < cap and exact means that is all of them."""
        if t <= 0:
            return [[]], True
        ret, out, _, aborted = self._call(complement, subset, MODE_LIST, t, cap, limit)
        return [sorted(out[i * t:(i + 1) * t]) for i in range(int(ret))], not aborted

    def list_independent(self, t: int, subset: Optional[int] = None, cap: int = 1000, limit: int = 0):
        return self.list_cliques(t, subset, cap, limit, complement=True)

    def max_clique(self, subset: Optional[int] = None, lb: int = 1, limit: int = 0,
                   complement: bool = False) -> Max:
        """Largest clique inside `subset`, searching only sizes >= lb."""
        ret, out, nodes, aborted = self._call(complement, subset, MODE_MAX, lb, 1, limit)
        return Max(int(ret), sorted(out[:ret]), not aborted, nodes)

    def independence_number(self, subset: Optional[int] = None, lb: int = 1, limit: int = 0) -> Max:
        return self.max_clique(subset, lb, limit, complement=True)

    def order_colours(self, order: Sequence[int], complement: bool = False) -> List[int]:
        """Greedy sequential colouring (proper) of the vertices of `order`, visited in order."""
        m = len(order)
        out = (ctypes.c_int * m)()
        self._k._lib.bg_order_colours(self._h, 1 if complement else 0, (ctypes.c_int * m)(*order), m, out)
        return list(out)


class Kernel:
    max_n = MAX_N

    def __init__(self, lib: ctypes.CDLL):
        self._lib = L = lib
        L.bg_new.restype = ctypes.c_void_p
        L.bg_new.argtypes = [ctypes.c_int, ctypes.POINTER(_u64)]
        L.bg_circulant.restype = ctypes.c_void_p
        L.bg_circulant.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_int), ctypes.c_int]
        L.bg_free.argtypes = [ctypes.c_void_p]
        L.bg_n.argtypes = [ctypes.c_void_p]
        L.bg_W.argtypes = [ctypes.c_void_p]
        L.bg_rows.argtypes = [ctypes.c_void_p, ctypes.POINTER(_u64)]
        L.bg_clique.restype = _ll
        L.bg_clique.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(_u64), ctypes.c_int,
                                ctypes.c_int, ctypes.c_long, _ll, ctypes.POINTER(ctypes.c_int),
                                ctypes.POINTER(_ll)]
        L.bg_circ_nbhd_cliques.restype = _ll
        L.bg_circ_nbhd_cliques.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_int), ctypes.c_int,
                                           ctypes.c_int, ctypes.c_long, _ll, ctypes.POINTER(_ll)]
        L.bg_order_colours.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_int),
                                       ctypes.c_int, ctypes.POINTER(ctypes.c_int)]

    def graph(self, rows: Sequence[int]) -> Graph:
        n = len(rows)
        if not 1 <= n <= MAX_N:
            raise ValueError(f"need 1 <= n <= {MAX_N}, got {n}")
        W = (n + 63) // 64
        flat: List[int] = []
        for r in rows:
            flat += to_words(int(r), W)
        h = self._lib.bg_new(n, (_u64 * (n * W))(*flat))
        g = Graph(self, h)
        if any(((g.rows[u] >> v) & 1) != ((g.rows[v] >> u) & 1) for u in range(n) for v in bits(g.rows[u])):
            raise ValueError("adjacency rows are not symmetric")
        return g

    def circulant(self, n: int, dists: Iterable[int]) -> Graph:
        """Circulant on Z_n: u ~ v iff v - u = +-d (mod n) for some d in dists."""
        ds = [int(d) % n for d in dists]
        if not 1 <= n <= MAX_N:
            raise ValueError(f"need 1 <= n <= {MAX_N}, got {n}")
        h = self._lib.bg_circulant(n, (ctypes.c_int * max(1, len(ds)))(*ds), len(ds))
        return Graph(self, h)


    def circ_nbhd_cliques(self, n: int, dists: Iterable[int], k: int, cap: int = 10 ** 9,
                          limit: int = 0) -> Count:
        """#K_k inside N(0) of the circulant C_n(dists) = #K_(k+1) through vertex 0. Fast."""
        ds = [int(d) for d in dists]
        stats = (_ll * 2)()
        c = self._lib.bg_circ_nbhd_cliques(n, (ctypes.c_int * max(1, len(ds)))(*ds), len(ds), k,
                                           cap, limit, stats)
        return Count(int(c), not stats[1], int(stats[0]))


_cached: Optional[Kernel] = None


def load() -> Kernel:
    global _cached
    if _cached is None:
        _cached = Kernel(ctypes.CDLL(_build()))
    return _cached


if __name__ == "__main__":
    print("kernel loaded:", load() is not None)
