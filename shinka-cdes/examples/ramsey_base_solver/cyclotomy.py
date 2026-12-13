"""
Base builder (fixed, not evolved): cyclotomic classes mod a prime p as symmetric distance sets.

For k dividing p - 1, the k-th powers H = <g^k> split the nonzero residues into k cosets
C_i = g^i H. A circulant connection set must be closed under negation. -1 = g^((p-1)/2) lies
in H exactly when k divides (p-1)/2; then every class is symmetric. Otherwise -C_i = C_(i+k/2)
and the two classes fold onto the same distances, so the symmetric classes are the merged
pairs. Distances are reported in 1..(p-1)/2 (d and p - d are the same edge).

    b = CyclotomicBase(251, 5)
    b.g                  # primitive root (smallest)
    b.classes            # list of sorted distance lists, each closed under negation
    b.class_of(d)        # index into b.classes of distance d
"""

from __future__ import annotations

from functools import lru_cache
from typing import Dict, List


def is_prime(p: int) -> bool:
    if p < 2:
        return False
    i = 2
    while i * i <= p:
        if p % i == 0:
            return False
        i += 1
    return True


def prime_factors(n: int) -> List[int]:
    out, d = [], 2
    while d * d <= n:
        if n % d == 0:
            out.append(d)
            while n % d == 0:
                n //= d
        d += 1
    if n > 1:
        out.append(n)
    return out


def divisors(n: int) -> List[int]:
    return [d for d in range(1, n + 1) if n % d == 0]


@lru_cache(maxsize=None)
def primitive_root(p: int) -> int:
    if not is_prime(p):
        raise ValueError(f"{p} is not prime")
    if p == 2:
        return 1
    fs = prime_factors(p - 1)
    for g in range(2, p):
        if all(pow(g, (p - 1) // q, p) != 1 for q in fs):
            return g
    raise AssertionError("no primitive root")


@lru_cache(maxsize=None)
def discrete_log(p: int) -> Dict[int, int]:
    """x -> e with g^e = x (mod p), for the smallest primitive root g."""
    g, x, out = primitive_root(p), 1, {}
    for e in range(p - 1):
        out[x] = e
        x = x * g % p
    return out


def fold(d: int, p: int) -> int:
    d %= p
    return min(d, p - d)


class CyclotomicBase:
    def __init__(self, p: int, k: int):
        if not is_prime(p) or p < 5:
            raise ValueError(f"p must be an odd prime >= 5, got {p}")
        if (p - 1) % k:
            raise ValueError(f"k={k} does not divide p-1={p - 1}")
        self.p, self.k = p, k
        self.g = primitive_root(p)
        self.symmetric = ((p - 1) // 2) % k == 0          # -1 is a k-th power
        log = discrete_log(p)
        half = (p - 1) // 2
        # coset index of each distance, folded when -1 is not a k-th power
        stride = k if self.symmetric else k // 2           # -C_i = C_(i + k/2) otherwise
        groups: Dict[int, List[int]] = {}
        for d in range(1, half + 1):
            groups.setdefault(log[d] % k % stride, []).append(d)
        self.cosets = sorted(groups)                      # coset representatives i (class = C_i or C_i u -C_i)
        self.classes: List[List[int]] = [groups[i] for i in self.cosets]
        self._idx = {d: j for j, cl in enumerate(self.classes) for d in cl}

    def class_of(self, d: int) -> int:
        return self._idx[fold(d, self.p)]

    def __repr__(self) -> str:
        return (f"CyclotomicBase(p={self.p}, k={self.k}, g={self.g}, symmetric={self.symmetric}, "
                f"classes={len(self.classes)} x {len(self.classes[0])} distances)")


def useful_k(p: int, min_class: int = 4) -> List[int]:
    """Divisors k > 1 of p - 1 whose symmetric classes have at least min_class distances."""
    out = []
    for k in divisors(p - 1)[1:]:
        b = CyclotomicBase(p, k)
        if len(b.classes[0]) >= min_class:
            out.append(k)
    return out


if __name__ == "__main__":
    b = CyclotomicBase(251, 5)
    print(b)
    for i, cl in enumerate(b.classes):
        print(f"D{i}:", cl)
