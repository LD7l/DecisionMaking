import math
import os
import random
import re
import time
from dataclasses import dataclass, replace

E, L, N, F = range(4)
WORK = (E, L, N)
NAMES = "ELNF"
NS = len(NAMES)
DEPT_NAMES = "ABCD"

SWAP_WORK = "swap_work"
CHANGE_WORK = "change_work"
MOVE_OFF = "move_off"
SWAP = "swap"
CHANGE = "change"
WEEKEND = "weekend"
DP = "dp"

NEIGHBOURHOODS = [SWAP_WORK, CHANGE_WORK, MOVE_OFF, SWAP, CHANGE, WEEKEND, DP]

SHIFT_START = {E: 6, L: 15, N: 21}
SHIFT_LENGTH = {E: 9, L: 9, N: 9}
REQ = {
    0: (13, 14, 9),
    1: (9, 9, 5),
    2: (7, 7, 4),
    3: (12, 10, 8),
}
MIN_TYPE1 = 2
WAGE = {
    0: {E: (160, 216), L: (176, 237.6), N: (216, 291.6)},
    1: {E: (120, 162), L: (132, 178.2), N: (162, 218.7)},
}
SHIFTS_FULL_TIME = 20
HIRE_PREFIX = "NEW"
W_HARD = 10000.0

COUNT = {"moves": 0, "dp": 0}
DP_WEIGHT = 600


def work_done():
    return COUNT["moves"] + DP_WEIGHT * COUNT["dp"]

CODE_TO_SHIFT = {0: F, 1: E, 2: L, 3: N}
PREF_COLUMN = {E: 0, L: 2, N: 3, F: 4}


@dataclass
class Instance:
    pref: list
    typ: list
    dept: list
    demand: list
    cyclic: list
    target: list
    wage: list
    ids: list = None
    employment: list = None
    can_work: list = None
    fixed: list = None
    prev_last: list = None
    prev_run: list = None

    max_work_week: int = 6
    max_consecutive: int = 6
    min_consecutive: int = 2
    min_rest: float = 11
    shift_start: dict = None
    shift_length: dict = None
    leave_threshold: float = 100

    w_pref: float = 1.0
    w_short: float = W_HARD
    w_over: float = 10.0
    w_fair: float = W_HARD
    w_away: float = 3.0
    w_wage: float = 0.0
    w_dev: float = 0.0

    def __post_init__(self):
        self.n = len(self.pref)
        self.days = len(self.pref[0])
        self.weeks = self.days // 7
        self.K = len(self.demand)
        if self.ids is None:
            self.ids = [str(i) for i in range(self.n)]
        if self.employment is None:
            self.employment = [1.0] * self.n
        if self.can_work is None:
            self.can_work = [set(range(self.K)) for _ in range(self.n)]
        self.can_work = [set(c) | {self.dept[i]} for i, c in enumerate(self.can_work)]
        if self.fixed is None:
            self.fixed = [[False] * self.days for _ in range(self.n)]
        if self.prev_last is None:
            self.prev_last = [F] * self.n
        if self.prev_run is None:
            self.prev_run = [0] * self.n
        if self.shift_start is None:
            self.shift_start = dict(SHIFT_START)
        if self.shift_length is None:
            self.shift_length = dict(SHIFT_LENGTH)
        self.hire = [str(pid).startswith(HIRE_PREFIX) for pid in self.ids]
        self.forbidden_pairs = frozenset(
            (s1, s2) for s1 in WORK for s2 in WORK
            if 24 + self.shift_start[s2] - (self.shift_start[s1] + self.shift_length[s1])
            < self.min_rest)
        self.banned = [[{s for s in WORK if self.pref[i][d][s] >= self.leave_threshold}
                        for d in range(self.days)] for i in range(self.n)]
        self.fixed = [row[:] for row in self.fixed]
        for i in range(self.n):
            for d in range(self.days):
                if len(self.banned[i][d]) == len(WORK):
                    self.fixed[i][d] = True


def check_roster(inst, x):
    errors = []
    for i in range(inst.n):
        run, start = inst.prev_run[i], 0
        for d in range(inst.days):
            s = x[i][d]
            prev = x[i][d - 1] if d else inst.prev_last[i]
            if (prev, s) in inst.forbidden_pairs:
                errors.append((i, [d], f"{NAMES[prev]} gevolgd door {NAMES[s]}"))
            if s in inst.banned[i][d]:
                errors.append((i, [d], "dienst op verlof"))
            if s != F:
                if run == 0:
                    start = d
                run += 1
                if run > inst.max_consecutive:
                    errors.append((i, [d], f"{run} werkdagen na elkaar"))
            else:
                if 0 < run < inst.min_consecutive and d > 0:
                    errors.append((i, list(range(start, d)), f"reeks van {run} werkdag(en)"))
                run = 0
        for w in range(inst.weeks):
            wdays = [d for d in range(7 * w, 7 * w + 7) if x[i][d] != F]
            if len(wdays) > inst.max_work_week:
                errors.append((i, [wdays[-1]], f"{len(wdays)} werkdagen in week {w + 1}"))
    return errors


def prepare_start(inst, x, verbose=False):
    x = [row[:] for row in x]
    while True:
        errors = check_roster(inst, x)
        if not errors:
            return x
        if verbose:
            print(f"herstel: {len(errors)} overtredingen, bv. {errors[0]}")
        changed = False
        for i, days, _ in errors:
            for d in days:
                if x[i][d] != F:
                    x[i][d] = F
                    changed = True
        if not changed:
            raise ValueError(f"startrooster kan niet hersteld worden: {errors[:3]}")


def random_order(n):
    if n <= 0:
        return
    start = random.randrange(n)
    stride = random.randrange(1, n) if n > 1 else 1
    while math.gcd(stride, n) != 1:
        stride = random.randrange(1, n)
    for t in range(n):
        yield (start + t * stride) % n


class Roster:
    def __init__(self, inst, x, a=None, floating=True, allow_transfer=True, kinds=None):
        self.I = inst
        self.x = [row[:] for row in x]
        self.a = ([row[:] for row in a] if a is not None
                  else [[inst.dept[i]] * inst.days for i in range(inst.n)])
        self.floating = floating
        self.allow_transfer = allow_transfer
        self.max_changes = None if floating else (1 if allow_transfer else 0)
        self.kinds = list(NEIGHBOURHOODS if kinds is None else kinds)
        self._pairs = [(i, j) for i in range(inst.n) for j in range(i + 1, inst.n)
                       if inst.dept[i] == inst.dept[j]]
        self._pairs_of = [[] for _ in range(inst.n)]
        for p, (i, j) in enumerate(self._pairs):
            self._pairs_of[i].append(p)
            self._pairs_of[j].append(p)
        self._mixed = [p for p, (i, j) in enumerate(self._pairs)
                       if inst.typ[i] != inst.typ[j]]
        self._of_type = {t: [i for i in range(inst.n) if inst.typ[i] == t] for t in (0, 1)}
        self.focus = None
        self._rebuild()

    def depts_for(self, i):
        if self.max_changes == 0:
            return {self.I.dept[i]}
        return self.I.can_work[i]

    def _rebuild(self):
        I, x = self.I, self.x
        self.cnt = [[[[0, 0] for _ in WORK] for _ in range(I.days)] for _ in range(I.K)]
        self.work = [0] * I.n
        self.wk = [[0] * I.weeks for _ in range(I.n)]
        self.dev_row = [0] * I.n
        self.pref_row = [0.0] * I.n
        self.wage_tot = 0.0
        self.away = 0
        for i in range(I.n):
            for d in range(I.days):
                s = x[i][d]
                if s == F:
                    self.a[i][d] = I.dept[i]
                k = self.a[i][d]
                self.pref_row[i] += I.pref[i][d][s]
                self.wage_tot += I.wage[i][d][s]
                self.dev_row[i] += self._is_dev(i, d, s)
                if s != F:
                    self.cnt[k][d][s][I.typ[i]] += 1
                    self.work[i] += 1
                    self.wk[i][d // 7] += 1
                    self.away += k != I.dept[i]
        self.dev = sum(self.dev_row)
        self.staff_tot = sum(self._cell(k, d, s) for k in range(I.K)
                             for d in range(I.days) for s in WORK)
        terms = [self._terms(i) for i in range(I.n)]
        self.pref_tot = sum(p for p, _ in terms)
        self.fair_tot = sum(f for _, f in terms)

    def _used(self, i):
        return not self.I.hire[i] or self.work[i] > 0

    def _terms(self, i):
        if not self._used(i):
            return 0.0, 0
        return self.pref_row[i], abs(self.work[i] - self.I.target[i])

    def _is_dev(self, i, d, s):
        cyc = self.I.cyclic[i][d]
        return cyc is not None and s != cyc

    def _short_over(self, k, d, s):
        c1, c2 = self.cnt[k][d][s]
        d1, d2 = self.I.demand[k][d][s]
        return max(0, d1 - c1), max(0, d2 - c2), max(0, c1 - d1), max(0, c2 - d2)

    def _cell(self, k, d, s):
        s1, s2, o1, o2 = self._short_over(k, d, s)
        return self.I.w_short * (s1 + s2) + self.I.w_over * (o1 + o2)

    def objective(self):
        I = self.I
        return (I.w_pref * self.pref_tot + self.staff_tot + I.w_fair * self.fair_tot
                + I.w_away * self.away + I.w_wage * self.wage_tot + I.w_dev * self.dev)

    def _set(self, i, d, s, k):
        I = self.I
        if s == F:
            k = I.dept[i]
        old, ok_ = self.x[i][d], self.a[i][d]
        if old == s and ok_ == k:
            return
        t, home = I.typ[i], I.dept[i]
        p0, f0 = self._terms(i)
        self.pref_row[i] += I.pref[i][d][s] - I.pref[i][d][old]
        self.wage_tot += I.wage[i][d][s] - I.wage[i][d][old]
        delta_dev = self._is_dev(i, d, s) - self._is_dev(i, d, old)
        self.dev_row[i] += delta_dev
        self.dev += delta_dev
        if old != F:
            self.staff_tot -= self._cell(ok_, d, old)
            self.cnt[ok_][d][old][t] -= 1
            self.staff_tot += self._cell(ok_, d, old)
            self.work[i] -= 1
            self.wk[i][d // 7] -= 1
            self.away -= ok_ != home
        if s != F:
            self.staff_tot -= self._cell(k, d, s)
            self.cnt[k][d][s][t] += 1
            self.staff_tot += self._cell(k, d, s)
            self.work[i] += 1
            self.wk[i][d // 7] += 1
            self.away += k != home
        p1, f1 = self._terms(i)
        self.pref_tot += p1 - p0
        self.fair_tot += f1 - f0
        self.x[i][d], self.a[i][d] = s, k

    def dept_changes(self, i):
        cur, changes = self.I.dept[i], 0
        for d in range(self.I.days):
            if self.x[i][d] != F and self.a[i][d] != cur:
                changes += 1
                cur = self.a[i][d]
        return changes

    def _changes_ok(self, i):
        return self.max_changes is None or self.dept_changes(i) <= self.max_changes

    def _ok(self, i, d):
        I, row = self.I, self.x[i]
        s = row[d]
        if s in I.banned[i][d]:
            return False
        if s != F and self.a[i][d] not in self.depts_for(i):
            return False
        prev = row[d - 1] if d > 0 else I.prev_last[i]
        if (prev, s) in I.forbidden_pairs:
            return False
        if d + 1 < I.days and (s, row[d + 1]) in I.forbidden_pairs:
            return False
        if s != F and self.wk[i][d // 7] > I.max_work_week:
            return False
        return all(self._run_ok(i, q) for q in (d - 1, d, d + 1) if 0 <= q < I.days)

    def _run_ok(self, i, d):
        I, row = self.I, self.x[i]
        if row[d] == F:
            return True
        lo = d
        while lo > 0 and row[lo - 1] != F:
            lo -= 1
        hi = d
        while hi + 1 < I.days and row[hi + 1] != F:
            hi += 1
        length = hi - lo + 1 + (I.prev_run[i] if lo == 0 else 0)
        if length > I.max_consecutive:
            return False
        return hi == I.days - 1 or length >= I.min_consecutive

    def try_move(self, changes, accept=lambda delta: delta < -1e-9):
        COUNT["moves"] += 1
        if any(self.I.fixed[i][d] for i, d, _, _ in changes):
            return False
        before = self.objective()
        undo = [(i, d, self.x[i][d], self.a[i][d]) for i, d, _, _ in changes]
        for i, d, s, k in changes:
            self._set(i, d, s, k)
        if (accept(self.objective() - before)
                and all(self._ok(i, d) for i, d, _, _ in changes)
                and all(self._changes_ok(i) for i in {c[0] for c in changes})):
            if self.focus is not None:
                self._grow_focus(undo)
            return True
        for i, d, s, k in reversed(undo):
            self._set(i, d, s, k)
        return False

    def changes_something(self, changes):
        return any(self.x[i][d] != s or (s != F and self.a[i][d] != k)
                   for i, d, s, k in changes)

    def _size(self, kind):
        I, P = self.I, len(self._pairs)
        return {SWAP_WORK: I.days * P, SWAP: I.days * P,
                CHANGE_WORK: I.n * I.days * 3,
                MOVE_OFF: I.n * I.weeks * 49,
                CHANGE: I.n * I.days * NS * I.K,
                WEEKEND: I.weeks * P}[kind]

    def _move(self, kind, idx):
        I, x, a = self.I, self.x, self.a
        if kind in (SWAP_WORK, SWAP):
            d, p = divmod(idx, len(self._pairs))
            i, j = self._pairs[p]
            if kind == SWAP_WORK and (x[i][d] == F or x[j][d] == F):
                return None
            if (x[i][d], a[i][d]) == (x[j][d], a[j][d]):
                return None
            return [(i, d, x[j][d], a[j][d]), (j, d, x[i][d], a[i][d])]
        if kind == CHANGE_WORK:
            rest, s = divmod(idx, 3)
            i, d = divmod(rest, I.days)
            if x[i][d] == F or x[i][d] == s:
                return None
            return [(i, d, s, a[i][d])]
        if kind == MOVE_OFF:
            rest, pair = divmod(idx, 49)
            i, w = divmod(rest, I.weeks)
            d1, d2 = 7 * w + pair // 7, 7 * w + pair % 7
            if x[i][d1] == F or x[i][d2] != F:
                return None
            return [(i, d1, F, I.dept[i]), (i, d2, x[i][d1], a[i][d1])]
        if kind == CHANGE:
            rest, k = divmod(idx, I.K)
            rest, s = divmod(rest, NS)
            i, d = divmod(rest, I.days)
            cur = x[i][d]
            if s == cur:
                return None
            if s == F:
                return [(i, d, F, I.dept[i])] if k == 0 else None
            if cur != F:
                return [(i, d, s, a[i][d])] if k == 0 else None
            if k not in self.depts_for(i):
                return None
            return [(i, d, s, k)]
        if kind == WEEKEND:
            w, p = divmod(idx, len(self._pairs))
            i, j = self._pairs[p]
            sa, su = 7 * w + 5, 7 * w + 6
            if ((x[i][sa], x[i][su]) == (x[j][sa], x[j][su])
                    and (a[i][sa], a[i][su]) == (a[j][sa], a[j][su])):
                return None
            return [(i, sa, x[j][sa], a[j][sa]), (i, su, x[j][su], a[j][su]),
                    (j, sa, x[i][sa], a[i][sa]), (j, su, x[i][su], a[i][su])]
        return None

    def _swap_delta(self, changes):
        I = self.I
        i, j = changes[0][0], changes[-1][0]
        if I.typ[i] != I.typ[j] or I.hire[i] or I.hire[j]:
            return None
        delta = 0.0
        dwork = {i: 0, j: 0}
        for p, d, s, k in changes:
            old, ok_ = self.x[p][d], self.a[p][d]
            home = I.dept[p]
            delta += I.w_pref * (I.pref[p][d][s] - I.pref[p][d][old])
            delta += I.w_wage * (I.wage[p][d][s] - I.wage[p][d][old])
            delta += I.w_dev * (self._is_dev(p, d, s) - self._is_dev(p, d, old))
            delta += I.w_away * ((s != F and k != home) - (old != F and ok_ != home))
            dwork[p] += (s != F) - (old != F)
        for p in (i, j):
            delta += I.w_fair * (abs(self.work[p] + dwork[p] - I.target[p])
                                 - abs(self.work[p] - I.target[p]))
        return delta

    def _grow_focus(self, undo):
        I = self.I
        net = {}
        for i, d, s_old, k_old in undo:
            s_new, k_new = self.x[i][d], self.a[i][d]
            if (s_old, k_old) == (s_new, k_new) or (s_old == s_new == F):
                continue
            self.focus[0].add(i)
            t = I.typ[i]
            if s_old != F:
                net[(k_old, d, s_old, t)] = net.get((k_old, d, s_old, t), 0) - 1
            if s_new != F:
                net[(k_new, d, s_new, t)] = net.get((k_new, d, s_new, t), 0) + 1
        for (k, d, s, t), dn in net.items():
            if dn == 0:
                continue
            dem = I.demand[k][d][s][t]
            after = self.cnt[k][d][s][t]
            before = after - dn
            if (after > dem) - (after < dem) != (before > dem) - (before < dem):
                self.focus[1].add((d, t))

    def _focus_indices(self, kind):
        I, P = self.I, len(self._pairs)
        N, DT = self.focus
        days_mixed = {d for d, _ in DT}
        out = set()
        if kind in (SWAP_WORK, SWAP):
            for d in days_mixed:
                out.update(d * P + p for p in self._mixed)
            for i in N:
                for p in self._pairs_of[i]:
                    out.update(d * P + p for d in range(I.days))
        elif kind == CHANGE_WORK:
            for i in N:
                out.update(range(i * I.days * 3, (i + 1) * I.days * 3))
            for d, t in DT:
                for i in self._of_type[t]:
                    b = (i * I.days + d) * 3
                    out.update((b, b + 1, b + 2))
        elif kind == MOVE_OFF:
            for i in N:
                out.update(range(i * I.weeks * 49, (i + 1) * I.weeks * 49))
            for d, t in DT:
                w, wd = divmod(d, 7)
                pairs = [q for q in range(49) if q // 7 == wd or q % 7 == wd]
                for i in self._of_type[t]:
                    b = (i * I.weeks + w) * 49
                    out.update(b + q for q in pairs)
        elif kind == CHANGE:
            blk = NS * I.K
            for i in N:
                out.update(range(i * I.days * blk, (i + 1) * I.days * blk))
            for d, t in DT:
                for i in self._of_type[t]:
                    b = (i * I.days + d) * blk
                    out.update(range(b, b + blk))
        elif kind == WEEKEND:
            for w in {d // 7 for d in days_mixed if d % 7 >= 5}:
                out.update(w * P + p for p in self._mixed)
            for i in N:
                for p in self._pairs_of[i]:
                    out.update(w * P + p for w in range(I.weeks))
        out = list(out)
        random.shuffle(out)
        return out

    def improve(self, kind):
        if kind == DP:
            return self.dp_step()
        swaps = kind in (SWAP_WORK, SWAP, WEEKEND)
        order = (random_order(self._size(kind)) if self.focus is None
                 else self._focus_indices(kind))
        for idx in order:
            ch = self._move(kind, idx)
            if not ch or not self.changes_something(ch):
                continue
            if swaps:
                delta = self._swap_delta(ch)
                if delta is not None and delta >= -1e-9:
                    continue
            if self.try_move(ch):
                return True
        return False

    def random_move(self, kind):
        I, x, a = self.I, self.x, self.a
        i, d = random.randrange(I.n), random.randrange(I.days)
        if kind in (SWAP_WORK, SWAP, WEEKEND):
            grp = [j for j in range(I.n) if I.dept[j] == I.dept[i] and j != i]
            if not grp:
                return None
            j = random.choice(grp)
            if kind == WEEKEND:
                sa = 7 * random.randrange(I.weeks) + 5
                days = [sa, sa + 1]
            else:
                days = [d]
            if kind == SWAP_WORK and (x[i][d] == F or x[j][d] == F):
                return None
            ch = []
            for q in days:
                ch += [(i, q, x[j][q], a[j][q]), (j, q, x[i][q], a[i][q])]
            return ch
        if kind == CHANGE_WORK:
            if x[i][d] == F:
                return None
            return [(i, d, random.choice(WORK), a[i][d])]
        if kind == MOVE_OFF:
            d2 = 7 * (d // 7) + random.randrange(7)
            if x[i][d] == F or x[i][d2] != F:
                return None
            return [(i, d, F, I.dept[i]), (i, d2, x[i][d], a[i][d])]
        if kind == CHANGE:
            s = random.randrange(NS)
            k = a[i][d] if x[i][d] != F else random.choice(sorted(self.depts_for(i)))
            return [(i, d, s, k)]
        return None

    def dp_step(self):
        nurses = (list(range(self.I.n)) if self.focus is None
                  else sorted(self.focus[0]))
        random.shuffle(nurses)
        for i in nurses:
            plans = []
            plan = self._best_row(i)
            if plan is not None:
                plans.append(plan)
            if self.I.hire[i]:
                plans.append([(F, self.I.dept[i])] * self.I.days)
            for plan in plans:
                ch = [(i, d, s, k) for d, (s, k) in enumerate(plan)]
                if self.changes_something(ch) and self._try_row(i, ch):
                    return True
        return False

    def _try_row(self, i, changes):
        COUNT["moves"] += 1
        before = self.objective()
        undo = [(i, d, self.x[i][d], self.a[i][d]) for _, d, _, _ in changes]
        for _, d, s, k in changes:
            self._set(i, d, s, k)
        ok = (all(self._ok(i, d) for d in range(self.I.days)) and self._changes_ok(i))
        if ok and self.objective() - before < -1e-9:
            if self.focus is not None:
                self._grow_focus(undo)
            return True
        for _, d, s, k in reversed(undo):
            self._set(i, d, s, k)
        return False

    def _best_row(self, i):
        COUNT["dp"] += 1
        I, t, home = self.I, self.I.typ[i], self.I.dept[i]
        for d in range(I.days):
            if self.x[i][d] != F:
                self.cnt[self.a[i][d]][d][self.x[i][d]][t] -= 1
        base = [[I.w_pref * I.pref[i][d][s] + I.w_wage * I.wage[i][d][s]
                 + I.w_dev * self._is_dev(i, d, s) for s in range(NS)]
                for d in range(I.days)]
        staff = [[{} for _ in range(NS)] for _ in range(I.days)]
        for d in range(I.days):
            ks = [self.a[i][d]] if I.fixed[i][d] else sorted(self.depts_for(i))
            for s in WORK:
                for k in ks:
                    before = self._cell(k, d, s)
                    self.cnt[k][d][s][t] += 1
                    staff[d][s][k] = (self._cell(k, d, s) - before
                                      + I.w_away * (k != home))
                    self.cnt[k][d][s][t] -= 1
        for d in range(I.days):
            if self.x[i][d] != F:
                self.cnt[self.a[i][d]][d][self.x[i][d]][t] += 1

        limited = self.max_changes is not None
        layer = {(I.prev_last[i], 0, 0, I.prev_run[i], home): (0.0, None, None)}
        history = []
        for d in range(I.days):
            new = {}
            allowed = ([self.x[i][d]] if I.fixed[i][d]
                       else [s for s in range(NS) if s not in I.banned[i][d]])
            for key_old, (cost, _, _) in layer.items():
                prev, wk, tot, run, cur = key_old
                if d % 7 == 0:
                    wk = 0
                for s in allowed:
                    if (prev, s) in I.forbidden_pairs:
                        continue
                    if s == F:
                        if 0 < run < I.min_consecutive and d > 0:
                            continue
                        options = [((s, wk, tot, 0, cur), base[d][s], home)]
                    else:
                        if wk + 1 > I.max_work_week or run + 1 > I.max_consecutive:
                            continue
                        options = []
                        if limited:
                            for k, c in staff[d][s].items():
                                if k == cur:
                                    new_cur = cur
                                elif cur == home and self.max_changes >= 1:
                                    new_cur = k
                                else:
                                    continue
                                options.append(((s, wk + 1, tot + 1, run + 1, new_cur),
                                                base[d][s] + c, k))
                        else:
                            k, c = min(staff[d][s].items(), key=lambda q: q[1])
                            options.append(((s, wk + 1, tot + 1, run + 1, cur),
                                            base[d][s] + c, k))
                    for key, c, k in options:
                        val = cost + c
                        if key not in new or val < new[key][0]:
                            new[key] = (val, key_old, k)
            if not new:
                return None
            history.append(new)
            layer = new
        key = min(layer, key=lambda q: layer[q][0] + I.w_fair * abs(q[2] - I.target[i]))
        plan = [None] * I.days
        for d in range(I.days - 1, -1, -1):
            _, key_prev, k = history[d][key]
            plan[d] = (key[0], k)
            key = key_prev
        return plan

    def shake(self, k, tries_per_k=200):
        kinds = [q for q in self.kinds if q != DP]
        if not kinds:
            return 0
        done = tries = 0
        while done < k and tries < tries_per_k * k:
            tries += 1
            ch = self.random_move(random.choice(kinds))
            if not ch or not self.changes_something(ch):
                continue
            if self.try_move(ch, accept=lambda _: True):
                done += 1
        return done

    def cyclicity(self):
        I = self.I
        return [(i, 1 - self.dev_row[i] / I.days) for i in range(I.n)
                if I.cyclic[i][0] is not None and self._used(i)]

    def kpis(self):
        I = self.I
        sh = [0, 0]
        ov = [0, 0]
        per_dept = [0] * I.K
        for k in range(I.K):
            for d in range(I.days):
                for s in WORK:
                    s1, s2, o1, o2 = self._short_over(k, d, s)
                    sh[0] += s1
                    sh[1] += s2
                    ov[0] += o1
                    ov[1] += o2
                    per_dept[k] += s1 + s2
        changes = [self.dept_changes(i) for i in range(I.n)]
        cyc = [c for _, c in self.cyclicity()]
        staff = [[0, 0] for _ in range(I.K)]
        used = [i for i in range(I.n) if self._used(i)]
        for i in used:
            staff[I.dept[i]][I.typ[i]] += 1
        hard = sh[0] + sh[1] + self.fair_tot
        return {
            "objective": round(self.objective(), 1),
            "nurse_pref": round(self.pref_tot, 1),
            "fairness_dev": self.fair_tot,
            "shortage": sh[0] + sh[1],
            "shortage_type1": sh[0],
            "shortage_type2": sh[1],
            "shortage_per_dept": per_dept,
            "overstaffing": ov[0] + ov[1],
            "over_type1": ov[0],
            "over_type2": ov[1],
            "shifts_outside_home": self.away,
            "float_nurses": sum(c >= 2 for c in changes),
            "transferred_nurses": sum(c == 1 for c in changes),
            "wage_cost": round(self.wage_tot, 1),
            "cyclicity_mean_pct": round(100 * sum(cyc) / len(cyc), 1) if cyc else None,
            "cyclicity_min_pct": round(100 * min(cyc), 1) if cyc else None,
            "fully_cyclic_nurses": sum(c == 1 for c in cyc),
            "nurses": len(used),
            "unused_hires": I.n - len(used),
            "nurses_per_dept_type": staff,
            "norm_deviation": self.fair_tot,
            "hard_violations": hard,
            "feasible": hard == 0,
        }


PRINT_BEST_EVERY = 60
_t0 = time.time()
_state = {"last": time.time(), "deadline": None, "best": None}


def vnd(r, deadline=None, work_end=None):
    j = 0
    while j < len(r.kinds):
        now = time.time()
        if deadline is not None and now > deadline:
            return
        if work_end is not None and work_done() >= work_end:
            return
        if deadline != _state["deadline"]:
            _state["deadline"], _state["best"] = deadline, None
        obj = r.objective()
        if _state["best"] is None or obj < _state["best"]:
            _state["best"] = obj
        if now - _state["last"] >= PRINT_BEST_EVERY:
            _state["last"] = now
            print(f"    [{(now - _t0) / 60:5.1f} min] beste score tot nu toe: "
                  f"{_state['best']:.6f}", flush=True)
        j = 0 if r.improve(r.kinds[j]) else j + 1


def vns(inst, start_x, start_a=None, floating=True, allow_transfer=True, kinds=None,
        time_limit=60, k_min=1, k_max=10, k_step=1, shake_tries_per_k=200,
        seed=0, verbose=False, roster_cls=None, vnd_mode="volledig", full_every=50,
        first_vnd=True, work_limit=None):
    if roster_cls is None:
        roster_cls = Roster
    if vnd_mode not in ("volledig", "gericht"):
        raise ValueError(f"onbekende vnd_mode {vnd_mode}")
    random.seed(seed)
    t0 = time.time()
    w0 = work_done()
    deadline = None if work_limit else t0 + time_limit
    work_end = w0 + work_limit if work_limit else None

    def running():
        return work_done() < work_end if work_limit else time.time() < deadline

    def stamp():
        return f"{time.time() - t0:6.1f}s {(work_done() - w0) / 1e6:7.2f}M"

    r = roster_cls(inst, prepare_start(inst, start_x), start_a, floating, allow_transfer, kinds)
    if first_vnd:
        vnd(r, deadline, work_end)
    best = ([row[:] for row in r.x], [row[:] for row in r.a])
    best_obj = r.objective()
    if verbose:
        what = "na eerste VND" if first_vnd else "start (eerste VND uit cache)"
        print(f"{stamp()}  {what} = {best_obj:.6f}")
    k = k_min
    it = full = 0
    k_hist = {}
    while running():
        it += 1
        focused = vnd_mode == "gericht" and it % full_every != 0
        r.focus = (set(), set()) if focused else None
        k_hist[k] = k_hist.get(k, 0) + 1
        if r.shake(k, shake_tries_per_k) == 0:
            break
        full += not focused
        vnd(r, deadline, work_end)
        r.focus = None
        if r.objective() < best_obj - 1e-9:
            best = ([row[:] for row in r.x], [row[:] for row in r.a])
            best_obj, k = r.objective(), k_min
            if verbose:
                print(f"{stamp()}  beste = {best_obj:.6f}")
        else:
            r = roster_cls(inst, best[0], best[1], floating, allow_transfer, kinds)
            k = k + k_step if k + k_step <= k_max else k_min
    secs, work = time.time() - t0, work_done() - w0
    if vnd_mode == "gericht":
        r = roster_cls(inst, best[0], best[1], floating, allow_transfer, kinds)
        vnd(r, None)
        full += 1
        if r.objective() < best_obj - 1e-9:
            best = ([row[:] for row in r.x], [row[:] for row in r.a])
            if verbose:
                print(f"{stamp()}  volledige VND op het einde: "
                      f"{best_obj:.6f} -> {r.objective():.6f}")
            best_obj = r.objective()
    if verbose:
        print(f"{stamp()}  einde: {it} iteraties ({vnd_mode} VND, "
              f"{full} volledige), beste = {best_obj:.6f}")
        print(f"        zoekfase: {work / 1e6:.2f}M rekenwerk in {secs:.0f} s "
              f"= {work / max(secs, 1e-9) / 1000:.1f}k per s (snelheid van de computer)")
        print(f"        k gebruikt: " + (", ".join(f"k={kk}: {n}x" for kk, n in sorted(k_hist.items()))
                                         or "geen") + f"; hoogste k = {max(k_hist, default=0)}")
    out = roster_cls(inst, best[0], best[1], floating, allow_transfer, kinds)
    out.iterations, out.full_vnds, out.k_hist = it, full, k_hist
    out.work_units, out.search_secs = work, secs
    return out


def staff_cost(inst, r=None):
    total = 0.0
    for i in range(inst.n):
        if r is not None and not r._used(i):
            continue
        avg = sum(inst.wage[i][d][s] for d in range(inst.days) for s in WORK) / (3 * inst.days)
        total += inst.target[i] * avg
    return total


def decision_score(inst, r, w_cost):
    return r.objective() + w_cost * staff_cost(inst, r)


def _wage_row(t, days):
    return [[(WAGE[t][s][1] if d % 7 >= 5 else WAGE[t][s][0]) if s != F else 0
             for s in range(NS)] for d in range(days)]


def _add_nurse(inst, k, t, target, number):
    def add(lst, v):
        return list(lst) + [v]
    return replace(
        inst,
        pref=add(inst.pref, [[5, 5, 5, 5] for _ in range(inst.days)]),
        typ=add(inst.typ, t), dept=add(inst.dept, k),
        cyclic=add(inst.cyclic, [None] * inst.days),
        target=add(inst.target, target), wage=add(inst.wage, _wage_row(t, inst.days)),
        ids=add(inst.ids, f"NEW{DEPT_NAMES[k]}{number:02d}_T{t + 1}"),
        employment=add(inst.employment, target / SHIFTS_FULL_TIME),
        can_work=add(inst.can_work, set(range(inst.K))),
        fixed=add(inst.fixed, [False] * inst.days),
        prev_last=add(inst.prev_last, F), prev_run=add(inst.prev_run, 0))


def _remove_nurse(inst, i):
    def rm(lst):
        return [v for j, v in enumerate(lst) if j != i]
    return replace(inst, pref=rm(inst.pref), typ=rm(inst.typ), dept=rm(inst.dept),
                   cyclic=rm(inst.cyclic), target=rm(inst.target), wage=rm(inst.wage),
                   ids=rm(inst.ids), employment=rm(inst.employment),
                   can_work=rm(inst.can_work), fixed=rm(inst.fixed),
                   prev_last=rm(inst.prev_last), prev_run=rm(inst.prev_run))


def _aversion(inst, i):
    vals = [min(inst.pref[i][d][s] for s in WORK) for d in range(inst.days)]
    vals = [v for v in vals if v < inst.leave_threshold]
    return sum(vals) / len(vals) if vals else 0.0


def _per_dept_type(r, index):
    out = {}
    for k in range(r.I.K):
        for d in range(r.I.days):
            for s in WORK:
                s1, s2, o1, o2 = r._short_over(k, d, s)
                vals = (s1, s2) if index == 0 else (o1, o2)
                for t in (0, 1):
                    out[(k, t)] = out.get((k, t), 0) + vals[t]
    return sorted(out.items(), key=lambda q: -q[1])


def hire_fire(inst, r, floating=True, allow_transfer=True, w_cost=0.25,
              hire_threshold=10, fire_threshold=20, new_target=SHIFTS_FULL_TIME,
              fire_candidates=5, keep_shortage=True, verbose=False, **vns_args):
    log = []
    score = decision_score(inst, r, w_cost)
    hired = 0

    def run(new_inst, x, a):
        return vns(new_inst, x, a, floating=floating, allow_transfer=allow_transfer,
                   **vns_args)

    while True:
        accepted = False
        for (k, t), amount in _per_dept_type(r, 0):
            if amount < hire_threshold:
                break
            new_inst = _add_nurse(inst, k, t, min(new_target, amount), hired + 1)
            new_r = run(new_inst, r.x + [[F] * inst.days], r.a + [[k] * inst.days])
            new_score = decision_score(new_inst, new_r, w_cost)
            if verbose:
                print(f"  aanwerving {DEPT_NAMES[k]} type {t + 1}: score {score:.0f} -> {new_score:.0f}")
            if new_score < score - 1e-9:
                hired += 1
                log.append(f"aanwerving afdeling {DEPT_NAMES[k]}, type {t + 1} "
                           f"(tekort {amount}, score {score:.0f} -> {new_score:.0f})")
                inst, r, score, accepted = new_inst, new_r, new_score, True
                break
        if not accepted:
            break

    while True:
        accepted = False
        for (k, t), amount in _per_dept_type(r, 1):
            if amount < fire_threshold:
                break
            cands = [i for i in range(inst.n) if inst.dept[i] == k and inst.typ[i] == t
                     and inst.hire[i]]
            cands.sort(key=lambda i: -_aversion(inst, i))
            for i in cands[:fire_candidates]:
                new_inst = _remove_nurse(inst, i)
                new_r = run(new_inst, [row for j, row in enumerate(r.x) if j != i],
                            [row for j, row in enumerate(r.a) if j != i])
                new_score = decision_score(new_inst, new_r, w_cost)
                worse_care = keep_shortage and new_r.kpis()["shortage"] > r.kpis()["shortage"]
                if verbose:
                    print(f"  ontslag {inst.ids[i]}: score {score:.0f} -> {new_score:.0f}"
                          f"{' (tekort stijgt)' if worse_care else ''}")
                if new_score < score - 1e-9 and not worse_care:
                    log.append(f"ontslag {inst.ids[i]} uit afdeling {DEPT_NAMES[k]}, type {t + 1} "
                               f"(overschot {amount}, score {score:.0f} -> {new_score:.0f})")
                    inst, r, score, accepted = new_inst, new_r, new_score, True
                    break
            if accepted:
                break
        if not accepted:
            break
    return inst, r, log


def _numbers(line):
    return [t for t in re.split(r"[\s,;]+", line.strip()) if t]


def _read_cyclic(path):
    rows = []
    with open(path) as f:
        lines = [ln for ln in f if ln.strip()]
    for ln in lines:
        toks = _numbers(ln)
        if len(toks) == 1 and not rows:
            continue
        vals = [int(float(v)) for v in toks]
        if len(vals) == 7:
            vals = vals * 4
        rows.append([CODE_TO_SHIFT[v] for v in vals])
    return rows


def _read_personnel(path, days):
    nurses = []
    with open(path) as f:
        for ln in f:
            toks = _numbers(ln)
            if len(toks) < 5 * days + 3:
                continue
            pid, nums = toks[0], [float(v) for v in toks[1:]]
            prefs = nums[:5 * days]
            emp, typ = nums[5 * days], int(nums[5 * days + 1])
            pref = [[prefs[5 * d + PREF_COLUMN[s]] for s in range(NS)] for d in range(days)]
            nurses.append((pid, pref, emp, typ))
    return nurses


def _prev_from_cyclic(row):
    run = 0
    while run < len(row) and row[len(row) - 1 - run] != F:
        run += 1
    return row[-1], run


def load_spoor1(files_dir, depts=DEPT_NAMES, days=28, **instance_args):
    pref, typ, dept, cyclic, target, wage, ids, emp = [], [], [], [], [], [], [], []
    for k, X in enumerate(depts):
        roster = _read_cyclic(os.path.join(files_dir, f"Cyclic_roster_dpt_{X}.txt"))
        staff = _read_personnel(os.path.join(files_dir, f"Personnel_dpt_{X}.txt"), days)
        if len(roster) != len(staff):
            raise ValueError(f"afdeling {X}: {len(roster)} roosterlijnen, "
                             f"{len(staff)} verpleegkundigen")
        for row, (pid, p, e, t) in zip(roster, staff):
            if len(row) != days:
                raise ValueError(f"afdeling {X}, {pid}: {len(row)} dagen in plaats van {days}")
            t0 = t - 1
            pref.append(p)
            typ.append(t0)
            dept.append(k)
            cyclic.append(row)
            target.append(round(SHIFTS_FULL_TIME * e))
            wage.append(_wage_row(t0, days))
            ids.append(pid)
            emp.append(e)
    demand = [[[[MIN_TYPE1, REQ[DEPT_NAMES.index(X)][s] - MIN_TYPE1] for s in WORK]
               for _ in range(days)] for X in depts]
    prev = [_prev_from_cyclic(row) for row in cyclic]
    return Instance(pref=pref, typ=typ, dept=dept, demand=demand, cyclic=cyclic,
                    target=target, wage=wage, ids=ids, employment=emp,
                    prev_last=[p[0] for p in prev], prev_run=[p[1] for p in prev],
                    **instance_args)


DAYS_NL = ["ma", "di", "wo", "do", "vr", "za", "zo"]


def write_roster(r, path, dept_names=None):
    I = r.I
    names = dept_names or DEPT_NAMES
    head = " ".join(f"{DAYS_NL[d % 7]}{d // 7 + 1}".ljust(4) for d in range(I.days))
    cyc = dict(r.cyclicity())
    lines = []
    for k in range(I.K):
        lines.append(f"\n=== Afdeling {names[k]} ===")
        lines.append("id           type  #dn  wissels  cyc%  " + head)
        for i in range(I.n):
            if I.dept[i] != k:
                continue
            cells = []
            for d in range(I.days):
                s = NAMES[r.x[i][d]]
                if r.x[i][d] != F and r.a[i][d] != k:
                    s += ">" + names[r.a[i][d]]
                cells.append(s.ljust(4))
            c = f"{100 * cyc[i]:5.1f}" if i in cyc else "    -"
            lines.append(f"{I.ids[i]:<12} {I.typ[i] + 1:<5} {r.work[i]:<4} "
                         f"{r.dept_changes(i):<8} {c} " + " ".join(cells))
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")


def print_kpis(title, kpis):
    keys = ("objective", "shortage", "shortage_type1", "shortage_type2", "overstaffing",
            "nurse_pref", "fairness_dev", "shifts_outside_home", "float_nurses",
            "transferred_nurses", "cyclicity_mean_pct", "cyclicity_min_pct",
            "fully_cyclic_nurses", "wage_cost", "nurses", "unused_hires",
            "norm_deviation", "hard_violations", "feasible")
    print(f"\n{title}")
    for key in keys:
        print(f"  {key:<22} {kpis[key]}")


def compare_staff(before_r, after_r):
    b = before_r.kpis()["nurses_per_dept_type"]
    a = after_r.kpis()["nurses_per_dept_type"]
    print("\nVerpleegkundigen per afdeling (type 1 / type 2): voor -> na aanwerven/ontslaan")
    for k in range(before_r.I.K):
        print(f"  {DEPT_NAMES[k]}: {b[k][0]:>3} / {b[k][1]:<3} -> {a[k][0]:>3} / {a[k][1]:<3}"
              f"   (verschil {a[k][0] - b[k][0]:+d} / {a[k][1] - b[k][1]:+d})")
    print(f"  Totaal: {sum(map(sum, b))} -> {sum(map(sum, a))}")


HERE = os.path.dirname(os.path.abspath(__file__))
FILES_DIR = os.path.join(HERE, "..", "files")
RESULTS_DIR = os.path.join(HERE, "..", "results")

FLOAT_SETTINGS = (False, True)
ALLOW_TRANSFER = True

VNS_SETTINGS = dict(
    vnd_mode="volledig",
    full_every=50,
    time_limit=300,
    k_min=1,
    k_max=10,
    k_step=1,
    shake_tries_per_k=200,
    seed=0,
)
HIRE_FIRE_SETTINGS = dict(
    w_cost=0.25,
    hire_threshold=1,
    fire_threshold=20,
    fire_candidates=5,
    keep_shortage=True,
)
HIRE_FIRE_VNS_TIME = 30


def run_scenario(floating):
    label = "met floats" if floating else "zonder floats"
    tag = "floats" if floating else "geen_floats"
    inst = load_spoor1(FILES_DIR)
    start = Roster(inst, prepare_start(inst, inst.cyclic), floating=floating,
                   allow_transfer=ALLOW_TRANSFER)
    print_kpis(f"[{label}] Cyclisch rooster spoor 1", start.kpis())

    r = vns(inst, inst.cyclic, floating=floating, allow_transfer=ALLOW_TRANSFER,
            verbose=True, **VNS_SETTINGS)
    print_kpis(f"[{label}] Na VNS", r.kpis())
    print("  overtredingen:", check_roster(inst, r.x))
    write_roster(r, os.path.join(RESULTS_DIR, f"spoor2_{tag}_na_vns.txt"))

    hf_vns = {**VNS_SETTINGS, "time_limit": HIRE_FIRE_VNS_TIME}
    inst2, r2, log = hire_fire(inst, r, floating=floating, allow_transfer=ALLOW_TRANSFER,
                               verbose=True, **HIRE_FIRE_SETTINGS, **hf_vns)
    for line in log:
        print("  " + line)
    print_kpis(f"[{label}] Na aanwerven/ontslaan", r2.kpis())
    print("  overtredingen:", check_roster(inst2, r2.x))
    compare_staff(r, r2)
    write_roster(r2, os.path.join(RESULTS_DIR, f"spoor2_{tag}_na_hire_fire.txt"))
    return r, r2

if __name__ == "__main__":
    for floating in FLOAT_SETTINGS:
        run_scenario(floating)
    for naam in sorted(os.listdir(RESULTS_DIR)):
        if naam.startswith("spoor2_") and naam.endswith(".txt"):
            print(f"\n##### {naam} #####")
            with open(os.path.join(RESULTS_DIR, naam)) as f:
                print(f.read())