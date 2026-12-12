"""
ctypes wrapper around ramsey_kernel.c, the trusted compiled kernel for Ramsey search.

    from ramsey_kernel import load
    kernel = load()                 # None if no C compiler / unsupported platform
    if kernel is not None and kernel.supports(n):
        g = kernel.graph(rows)      # rows: n python-int bitmasks (n <= 64)
        g.count(r, s, cap)          # (#K_r, #I_s)

The library is compiled on first use with the system C compiler into .build/ (keyed by a
hash of the source, so edits rebuild and concurrent evaluation processes do not race).
NOTHING here is evolved; the evaluator exposes it to solvers as `ctx.kernel`, and falls
back to the pure-Python primitives in ramsey_core when it is unavailable.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import platform
import subprocess
import sys
import tempfile
from typing import List, Optional, Sequence, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "ramsey_kernel.c")
BUILD_DIR = os.path.join(HERE, ".build")
MAX_N = 64
DEFAULT_LIMIT = 50_000_000  # search nodes per solver-facing call (~0.5 s); 0 = unlimited

_u64 = ctypes.c_uint64
_FLAG_SETS = (["-O3", "-march=native"], ["-O3", "-mcpu=native"], ["-O3"])


def _build() -> Optional[str]:
    """Compile the kernel if needed; return the shared-library path or None."""
    try:
        with open(SRC, "rb") as f:
            digest = hashlib.sha256(f.read() + platform.machine().encode()).hexdigest()[:12]
    except OSError:
        return None
    ext = ".dylib" if sys.platform == "darwin" else ".so"
    path = os.path.join(BUILD_DIR, f"ramsey_kernel_{digest}{ext}")
    if os.path.exists(path):
        return path
    os.makedirs(BUILD_DIR, exist_ok=True)
    cc = os.environ.get("CC", "cc")
    for flags in _FLAG_SETS:
        fd, tmp = tempfile.mkstemp(dir=BUILD_DIR, suffix=ext)
        os.close(fd)
        try:
            p = subprocess.run([cc, *flags, "-shared", "-fPIC", SRC, "-o", tmp],
                               capture_output=True, text=True, timeout=120)
            if p.returncode == 0:
                os.replace(tmp, path)  # atomic: racing builders produce identical files
                return path
        except (OSError, subprocess.TimeoutExpired):
            pass
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    return None


class Graph:
    """A graph held inside the kernel. Rows are bitmask ints; vertex count n <= 64."""

    def __init__(self, kernel: "Kernel", n: int, rows: Sequence[int], limit: int):
        self._k = kernel
        self.n = n
        self.limit = limit
        arr = (_u64 * n)(*rows)
        self._h = kernel._lib.rk_new(n, arr)
        if not self._h:
            raise ValueError(f"kernel supports 1 <= n <= {MAX_N}, got n={n}")

    def __del__(self):
        h, self._h = getattr(self, "_h", None), None
        if h:
            self._k._lib.rk_free(h)

    def set_rows(self, rows: Sequence[int]) -> None:
        self._k._lib.rk_set_rows(self._h, (_u64 * self.n)(*rows))

    def rows(self) -> List[int]:
        out = (_u64 * self.n)()
        self._k._lib.rk_rows(self._h, out)
        return list(out)

    def flip(self, u: int, v: int) -> None:
        self._k._lib.rk_flip(self._h, u, v)

    def flip_many(self, pairs: Sequence[Tuple[int, int]]) -> None:
        """Flip every pair in `pairs` (e.g. a whole symmetry orbit) in one call."""
        np_ = len(pairs)
        us = (ctypes.c_int * np_)(*[p[0] for p in pairs])
        vs = (ctypes.c_int * np_)(*[p[1] for p in pairs])
        self._k._lib.rk_flip_many(self._h, us, vs, np_)

    def has_edge(self, u: int, v: int) -> bool:
        return bool(self._k._lib.rk_has_edge(self._h, u, v))

    def count(self, r: int, s: int, cap: int = 5000) -> Tuple[int, int]:
        """(#K_r, #independent s-sets), each capped. Whole graph."""
        out = (ctypes.c_long * 2)()
        self._k._lib.rk_count(self._h, r, s, cap, self.limit, out)
        return out[0], out[1]

    def pair_counts(self, pairs: Sequence[Tuple[int, int]], r: int, s: int,
                    cap: int = 5000) -> List[Tuple[int, int]]:
        """For each pair (u, v): (#K_{r-2} in common nbhd, #I_{s-2} in common non-nbhd).
        Flipping an edge uv removes the first kind of clique / creates the second kind;
        adding a non-edge does the opposite."""
        np_ = len(pairs)
        us = (ctypes.c_int * np_)(*[p[0] for p in pairs])
        vs = (ctypes.c_int * np_)(*[p[1] for p in pairs])
        out = (ctypes.c_long * (2 * np_))()
        self._k._lib.rk_pair_counts(self._h, us, vs, np_, r, s, cap, self.limit, out)
        return [(out[2 * i], out[2 * i + 1]) for i in range(np_)]

    def find_clique(self, k: int, seed: int) -> Optional[List[int]]:
        return self._find(0, k, seed)

    def find_independent(self, k: int, seed: int) -> Optional[List[int]]:
        return self._find(1, k, seed)

    def _find(self, comp: int, k: int, seed: int) -> Optional[List[int]]:
        out = (ctypes.c_int * 64)()
        ok = self._k._lib.rk_find(self._h, comp, k, seed & 0xFFFFFFFFFFFFFFFF, out)
        return list(out[:k]) if ok else None

    def list_sets(self, k: int, independent: bool, max_sets: int, seed: int = 0) -> List[List[int]]:
        """Up to max_sets distinct k-cliques (or independent k-sets), spread out by `seed`.
        Stops early (fewer sets) if the node limit is hit."""
        out = (ctypes.c_int * (max_sets * k))()
        c = self._k._lib.rk_list(self._h, 1 if independent else 0, k, max_sets,
                                 seed & 0xFFFFFFFFFFFFFFFF, self.limit, out)
        return [list(out[i * k:(i + 1) * k]) for i in range(c)]

    def aborted(self) -> bool:
        """True if the most recent counting call hit the node limit (its result is then
        only a lower bound)."""
        return bool(self._k._lib.rk_aborted())


class Kernel:
    def __init__(self, lib: ctypes.CDLL):
        self._lib = lib
        L = lib
        L.rk_new.restype = ctypes.c_void_p
        L.rk_new.argtypes = [ctypes.c_int, ctypes.POINTER(_u64)]
        L.rk_free.argtypes = [ctypes.c_void_p]
        L.rk_set_rows.argtypes = [ctypes.c_void_p, ctypes.POINTER(_u64)]
        L.rk_rows.argtypes = [ctypes.c_void_p, ctypes.POINTER(_u64)]
        L.rk_flip.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        L.rk_flip_many.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int),
                                   ctypes.POINTER(ctypes.c_int), ctypes.c_int]
        L.rk_blockcirc_energy.restype = ctypes.c_long
        L.rk_blockcirc_energy.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.POINTER(_u64),
                                          ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                          ctypes.c_long, ctypes.c_long]
        L.rk_blockcirc_rows.restype = ctypes.c_int
        L.rk_blockcirc_rows.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.POINTER(_u64),
                                        ctypes.c_int, ctypes.POINTER(_u64)]
        L.rk_list.restype = ctypes.c_int
        L.rk_list.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, _u64,
                              ctypes.c_long, ctypes.POINTER(ctypes.c_int)]
        L.rk_has_edge.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        L.rk_count.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_long,
                               ctypes.c_long, ctypes.POINTER(ctypes.c_long)]
        L.rk_pair_counts.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int),
                                     ctypes.POINTER(ctypes.c_int), ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_long, ctypes.c_long,
                                     ctypes.POINTER(ctypes.c_long)]
        L.rk_find.restype = ctypes.c_int
        L.rk_find.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, _u64,
                              ctypes.POINTER(ctypes.c_int)]
        L.rk_count_rows.restype = ctypes.c_long
        L.rk_count_rows.argtypes = [ctypes.c_int, ctypes.POINTER(_u64), ctypes.c_int,
                                    ctypes.c_long, ctypes.c_long]
        L.rk_circulant_energy.restype = ctypes.c_long
        L.rk_circulant_energy.argtypes = [ctypes.c_int, _u64, ctypes.c_int, ctypes.c_int,
                                          ctypes.c_long, ctypes.c_long]
        L.rk_aborted.restype = ctypes.c_int

    max_n = MAX_N

    def supports(self, n: int) -> bool:
        return 1 <= n <= MAX_N

    def graph(self, rows: Sequence[int], limit: int = DEFAULT_LIMIT) -> Graph:
        return Graph(self, len(rows), rows, limit)

    def count_cliques(self, rows: Sequence[int], k: int, cap: int = 5000,
                      limit: int = DEFAULT_LIMIT) -> int:
        """# k-cliques in the graph given by `rows` (stateless helper)."""
        n = len(rows)
        return self._lib.rk_count_rows(n, (_u64 * n)(*rows), k, cap, limit)

    def circulant_energy(self, n: int, dists, r: int, s: int, cap: int = 50,
                         limit: int = DEFAULT_LIMIT) -> int:
        """#K_{r-1} in N(0) + #I_{s-1} in non-N(0) for the circulant with distance set
        `dists` (iterable of ints in 1..n//2). Zero iff the circulant is (r,s)-good."""
        mask = 0
        for d in dists:
            mask |= 1 << d
        return self._lib.rk_circulant_energy(n, mask, r, s, cap, limit)

    def blockcirc_energy(self, k: int, m: int, masks: Sequence[int], n_keep: int, r: int,
                         s: int, cap: int = 50, limit: int = DEFAULT_LIMIT) -> int:
        """Energy of a block-circulant graph with k blocks of size m (vertex (i,a) = i*m+a).
        masks: k*k ints, only the upper triangle masks[i*k+j] (i <= j) is read; bit d of it
        means (i,a) ~ (j,(a+d) mod m); diagonal masks are symmetrised. The first n_keep of the
        k*m vertices are kept. Returns 0 iff the graph is (r,s)-good; -1 on bad arguments."""
        return self._lib.rk_blockcirc_energy(k, m, (_u64 * (k * k))(*masks), n_keep, r, s, cap, limit)

    def blockcirc_rows(self, k: int, m: int, masks: Sequence[int], n_keep: int) -> List[int]:
        """Adjacency rows of the same graph (n_keep rows)."""
        out = (_u64 * n_keep)()
        if not self._lib.rk_blockcirc_rows(k, m, (_u64 * (k * k))(*masks), n_keep, out):
            raise ValueError("bad block-circulant arguments (need k <= 8, k*m <= 64)")
        return list(out)

    def aborted(self) -> bool:
        return bool(self._lib.rk_aborted())


_cached: "Optional[Kernel] | bool" = False


def load(rebuild: bool = False) -> Optional[Kernel]:
    """Return the Kernel, or None when it cannot be built/loaded. Honors RAMSEY_NO_KERNEL=1."""
    global _cached
    if os.environ.get("RAMSEY_NO_KERNEL") == "1":
        return None
    if _cached is not False and not rebuild:
        return _cached  # type: ignore[return-value]
    k: Optional[Kernel] = None
    try:
        path = _build()
        if path:
            k = Kernel(ctypes.CDLL(path))
    except Exception:  # noqa: BLE001 - any failure means "no kernel", never a crash
        k = None
    _cached = k
    return k


if __name__ == "__main__":
    k = load()
    print("kernel:", "available" if k else "UNAVAILABLE")
