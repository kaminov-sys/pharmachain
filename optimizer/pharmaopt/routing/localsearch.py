"""Granular local search (first improvement) for the HF-VRPTW-CC.

Neighbourhoods: relocate, swap, Or-opt (segments of 2-3), 2-opt (intra-route reversal),
2-opt* (exchange route tails) and vehicle-type change (fleet mix). Moves are restricted to each
customer's k nearest neighbours (granular neighbourhoods, Toth & Vigo 2003). Costs are compared on
the penalized objective (true cost + violation penalties + fleet excess), evaluated as deltas on
the touched routes only.
"""

from __future__ import annotations

import numpy as np

from .evaluate import P_FLEET, Evaluator, Solution


def neighbor_lists(ev: Evaluator, k: int = 10) -> list[list[int]]:
    D = np.asarray(ev.D)
    out = [[]]
    for i in range(1, ev.n + 1):
        order = [j for j in np.argsort(D[i]).tolist() if j != 0 and j != i]
        out.append(order[:k])
    return out


class _State:
    """Mutable routes with position index and vehicle-usage counts for fast delta evaluation."""

    def __init__(self, ev: Evaluator, routes):
        self.ev = ev
        self.routes = [[vt, list(seq)] for vt, seq in routes if seq]
        self.reindex()

    def reindex(self):
        self.routes = [r for r in self.routes if r[1]]
        self.where = {}
        self.used = [0] * len(self.ev.vehicles)
        for k, (vt, seq) in enumerate(self.routes):
            self.used[vt] += 1
            for p, c in enumerate(seq):
                self.where[c] = (k, p)

    def pen(self, k: int) -> float:
        vt, seq = self.routes[k]
        return self.ev.route(vt, tuple(seq)).penalized

    def try_apply(self, changes: dict[int, tuple[int, list[int]]]) -> bool:
        """changes: route index -> (vehicle type, new sequence). Apply if it lowers the objective."""
        ev = self.ev
        old = sum(self.pen(k) for k in changes)
        new = 0.0
        used = self.used[:]
        for k, (vt, seq) in changes.items():
            ovt, oseq = self.routes[k]
            if oseq:
                used[ovt] -= 1
            if seq:
                used[vt] += 1
                new += ev.route(vt, tuple(seq)).penalized
        excess_old = sum(max(0, u - v.count) for u, v in zip(self.used, ev.vehicles))
        excess_new = sum(max(0, u - v.count) for u, v in zip(used, ev.vehicles))
        delta = new - old + P_FLEET * (excess_new - excess_old)
        if delta < -1e-7:
            for k, (vt, seq) in changes.items():
                self.routes[k] = [vt, list(seq)]
            self.reindex()
            return True
        return False


def _relocate(st: _State, nb) -> bool:
    for i in range(1, st.ev.n + 1):
        k1, p1 = st.where[i]
        for j in nb[i]:
            k2, p2 = st.where[j]
            for after in (0, 1):
                if k1 == k2:
                    seq = st.routes[k1][1][:]
                    seq.pop(p1)
                    q = seq.index(j) + after
                    seq.insert(q, i)
                    if seq == st.routes[k1][1]:
                        continue
                    if st.try_apply({k1: (st.routes[k1][0], seq)}):
                        return True
                else:
                    s1 = st.routes[k1][1][:]
                    s1.pop(p1)
                    s2 = st.routes[k2][1][:]
                    s2.insert(p2 + after, i)
                    if st.try_apply({k1: (st.routes[k1][0], s1), k2: (st.routes[k2][0], s2)}):
                        return True
    return False


def _swap(st: _State, nb) -> bool:
    for i in range(1, st.ev.n + 1):
        for j in nb[i]:
            if j < i:
                continue
            k1, p1 = st.where[i]
            k2, p2 = st.where[j]
            if k1 == k2:
                seq = st.routes[k1][1][:]
                seq[p1], seq[p2] = seq[p2], seq[p1]
                if st.try_apply({k1: (st.routes[k1][0], seq)}):
                    return True
            else:
                s1 = st.routes[k1][1][:]
                s2 = st.routes[k2][1][:]
                s1[p1], s2[p2] = j, i
                if st.try_apply({k1: (st.routes[k1][0], s1), k2: (st.routes[k2][0], s2)}):
                    return True
    return False


def _or_opt(st: _State, nb) -> bool:
    for length in (2, 3):
        for i in range(1, st.ev.n + 1):
            k1, p1 = st.where[i]
            seq1 = st.routes[k1][1]
            if p1 + length > len(seq1):
                continue
            seg = seq1[p1:p1 + length]
            for j in nb[i]:
                if j in seg:
                    continue
                k2, _ = st.where[j]
                for rev in (False, True):
                    piece = seg[::-1] if rev else seg
                    if k1 == k2:
                        rest = seq1[:p1] + seq1[p1 + length:]
                        q = rest.index(j) + 1
                        new = rest[:q] + piece + rest[q:]
                        if new == seq1:
                            continue
                        if st.try_apply({k1: (st.routes[k1][0], new)}):
                            return True
                    else:
                        s1 = seq1[:p1] + seq1[p1 + length:]
                        s2 = st.routes[k2][1][:]
                        q = s2.index(j) + 1
                        s2 = s2[:q] + piece + s2[q:]
                        if st.try_apply({k1: (st.routes[k1][0], s1), k2: (st.routes[k2][0], s2)}):
                            return True
    return False


def _two_opt(st: _State, nb) -> bool:
    for i in range(1, st.ev.n + 1):
        for j in nb[i]:
            k1, p1 = st.where[i]
            k2, p2 = st.where[j]
            if k1 == k2:
                a, b = sorted((p1, p2))
                if b - a < 1:
                    continue
                seq = st.routes[k1][1]
                new = seq[:a + 1] + seq[a + 1:b + 1][::-1] + seq[b + 1:]
                if new != seq and st.try_apply({k1: (st.routes[k1][0], new)}):
                    return True
            else:  # 2-opt*: exchange tails after i and after j
                s1, s2 = st.routes[k1][1], st.routes[k2][1]
                n1 = s1[:p1 + 1] + s2[p2 + 1:]
                n2 = s2[:p2 + 1] + s1[p1 + 1:]
                if st.try_apply({k1: (st.routes[k1][0], n1), k2: (st.routes[k2][0], n2)}):
                    return True
    return False


def _split(st: _State, nb) -> bool:
    """Move one customer to a new route served by a free vehicle (opens routes when windows,
    capacity or cold-chain exposure make that cheaper)."""
    ev = st.ev
    for i in range(1, ev.n + 1):
        k, p = st.where[i]
        if len(st.routes[k][1]) == 1:
            continue
        rest = st.routes[k][1][:p] + st.routes[k][1][p + 1:]
        for t, V in enumerate(ev.vehicles):
            if st.used[t] >= V.count:
                continue
            new_k = len(st.routes)
            st.routes.append([t, []])  # placeholder so try_apply can address the new route
            ok = st.try_apply({k: (st.routes[k][0], rest), new_k: (t, [i])})
            if ok:
                return True
            st.routes.pop()
    return False


def _vehicle_change(st: _State, nb) -> bool:
    for k, (vt, seq) in enumerate(st.routes):
        for t in range(len(st.ev.vehicles)):
            if t != vt and st.try_apply({k: (t, seq)}):
                return True
    return False


OPERATORS = [_relocate, _swap, _or_opt, _two_opt, _vehicle_change, _split]


def local_search(sol: Solution, nb, max_moves: int = 100_000, operators=None) -> Solution:
    """Variable neighbourhood descent over the operators until no improving move exists."""
    st = _State(sol.ev, sol.routes)
    ops = operators or OPERATORS
    moves = 0
    k = 0
    while k < len(ops) and moves < max_moves:
        if ops[k](st, nb):
            moves += 1
            k = 0
        else:
            k += 1
    return Solution(sol.ev, st.routes)
