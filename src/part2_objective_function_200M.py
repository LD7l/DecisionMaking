"""
Spoor 2 - doelfunctie Z in euro (vervangt de payoff-normalisatie van spoor2_z.py).

Alles staat in euro per periode van 28 dagen, per dienst:

    Z = lam_N * (S + F + p_Y * Y)                       nurse-pijler
      + lam_P * p_P * N_eis * (1 - O_w / som W)         patiënt-pijler (continuïteit)
      + lam_C * C                                       kost
      + p_T * T                                         tekort (praktisch hard)
      + w_H4 * H4                                       afwijking contract (hard)

  S   voorkeur: per gewerkte shift de prijs van de score (100 -> € 120,
      0..9 -> 40 * (2^((s-5)/4) - 1), dus 9 = € 40, 5 = € 0, 1 = -€ 20, 0 = -€ 23,18).
      Vrije dagen: prijs 0, tenzij prijs_vrije_dag = true (zie config).
      Aanwervingen hebben score 5 overal, dus prijs 0: ze tellen niet mee in S.
  F   fairness (Fehr-Schmidt, paarsgewijs, alleen EIGEN nurses):
      F = alpha / (N-1) * som_i W_i * som_j max(0, D_i - D_j),  D_i = S_i / W_i
      S_i = voorkeurprijs van de gewerkte shiften van nurse i (ook onvermijdbare 100's).
  Y   cycliciteit: per nurse en weekdag 4 - (frequentie van de modus), alle nurses.
  O_w gewogen paren (zelfde shift op t en t+1): E en L tellen 1, N telt 0,9.
  C   loonkost (tabel 9.16) + c_H per aanwerving.
  T   ontbrekende shifts per (dag, shift, type), t.o.v. de eis uit spoor 1 (tab Dekking).
  H4  verschil tussen gewerkte shiften en 20 x FTE (moet 0 zijn).

Overplaatsingen uit spoor 1: een nurse met status "overgeplaatst uit X" is eigen
personeel van haar nieuwe dienst (telt mee in S en F) en behoudt haar eigen voorkeuren
uit het tabblad 'Department X - Preferences' van haar oude dienst. Dit bestand leest
daarom de voorkeuren van alle diensten, ook met de oude versie van spoor2_z.py.

De buurten, het schudden, de gerichte VND en de herstelfase komen uit spoor2.py en
spoor2_z.py; dit bestand verandert alleen de evaluatie (RosterEuro) en de rapportering.
De cache van de herstelfase (files/herstel_dpt_X_seedS_<code>.txt) is dezelfde als in
spoor2_z.py: de herstelfase hangt niet van de prijzen af.

Gebruik (vanuit de projectmap):
  python src/spoor2euro.py --dept A --label basis                    # basisrun, 200M werk
  python src/spoor2euro.py --modus herstel --dept C --fte NEWC001=0.5 --label C_NEWC001_050
  python src/spoor2euro.py --dept C --fte NEWC001=0.5 --label C_NEWC001_050
  python src/spoor2euro.py --modus kandidaten --dept C --label basis    # welke --fte proberen?
  python src/spoor2euro.py --modus vergelijk --dept C --label basis,C_NEWC001_050
"""

import argparse
import csv
import hashlib
import json
import os
import random
import statistics
import time
from dataclasses import dataclass, field, replace, asdict

import part2_heuristic as spoor2
import part2_objective_function as spoor2_z
from part2_heuristic import E, L, N, F, WORK, NS, NAMES, W_HARD, Roster, check_roster, prepare_start
from part2_objective_function import RosterZ

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
FILES_DIR = os.path.join(ROOT, "files")
RESULTS_DIR = os.path.join(ROOT, "results")
CONFIG_FILE = os.path.join(ROOT, "config_euro.json")
PERIODS_PER_YEAR = 13

SEARCH = {"vnd": "gericht", "full_every": 50, "k_max": 3, "werk": 200.0, "seed": 1}
SEEDS = [1, 2, 3]                       # standaard drie seeds na elkaar


# ---------------------------------------------------------------------------
# Parameters
# ---------------------------------------------------------------------------
@dataclass
class EuroConfig:
    modus: str = "euro"                 # "euro" (gewone run) of "haalbaar" (herstelfase)
    lam_N: float = 1.0                  # strategische factor nurse-pijler (S, F, Y)
    lam_P: float = 1.0                  # strategische factor patiënt-pijler (P)
    lam_C: float = 1.0                  # kost = ijkpunt
    p100: float = 120.0                 # prijs van een gewerkte 100-shift
    p_scale: float = 40.0               # p(s) = p_scale * (2^((s-5)/4) - 1)
    prijs_vrije_dag: bool = False       # ook de F-kolom (voorkeur om vrij te zijn) prijzen
    alpha: float = 0.43                 # fairness (Nunnari & Pozzi, 2022)
    p_Y: float = 3.44                   # per afwijking van de modus
    p_P: float = 25.0                   # per paar
    pair_w: dict = field(default_factory=lambda: {"E": 1.0, "L": 1.0, "N": 0.9})
    p_T: float = 50000.0                # per ontbrekende shift
    w_H4: float = 100000.0              # per shift verschil met 20 x FTE (moet > p_T)
    c_H: float = 40.0                   # per aanwerving per 28 dagen
    check_every: int = 1000             # om de zoveel zetten alles herberekenen (controle)
    H: int = 0                          # aantal aanwervingen die meedoen (ingevuld)

    def price(self, score):
        if score >= 100:
            return self.p100
        s = round(score)
        if not 0 <= s <= 9:
            raise ValueError(f"onverwachte voorkeurscore {score}")
        return self.p_scale * (2 ** ((s - 5) / 4) - 1)


def load_config(path):
    if not os.path.exists(path):
        raise SystemExit(f"config niet gevonden: {path}")
    with open(path, encoding="utf-8-sig") as f:
        text = f.read()
    if not text.strip():
        raise SystemExit(f"{path} is leeg: vul het met de parameters (zie EuroConfig)")
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise SystemExit(f"{path} is geen geldige JSON (regel {e.lineno}, kolom {e.colno}): "
                         f"{e.msg}. JSON kent geen commentaar (# of //) en schrijft false/true klein.")


def make_config(cfg, modus="euro"):
    keys = EuroConfig.__dataclass_fields__
    ez = EuroConfig(**{k: v for k, v in cfg.items() if k in keys and k not in ("modus", "H")})
    ez.modus = modus
    if ez.w_H4 <= ez.p_T:
        raise SystemExit("w_H4 moet groter zijn dan p_T: anders verkiest de zoektocht een "
                         "contractbreuk boven een tekort")
    return ez


# ---------------------------------------------------------------------------
# Inlezen: hergebruikt spoor2_z.load_dienst en zet de voorkeuren om naar euro
# ---------------------------------------------------------------------------
_READ_ONE = getattr(spoor2_z.read_preferences, "_origineel", spoor2_z.read_preferences)
_PREFS_CACHE = {}


def _read_all_preferences(wb, dept, days=28):
    """Voorkeuren van ALLE diensten, opgezocht op id. Zo vindt een overgeplaatste nurse
    (bv. 302C015 in dienst A) haar voorkeuren in het tabblad van haar oude dienst.
    Eén keer per werkmap ingelezen (ook als spoor2_z zelf al alle diensten afloopt)."""
    key = (id(wb), days)
    if key not in _PREFS_CACHE:
        prefs = {}
        for d in "ABCD":
            prefs.update(_READ_ONE(wb, d, days))
        _PREFS_CACHE[key] = prefs
    return _PREFS_CACHE[key]


_read_all_preferences._origineel = _READ_ONE
spoor2_z.read_preferences = _read_all_preferences       # geldt voor load_dienst hieronder


def moved_in(dept):
    """Ids met status 'overgeplaatst uit X' in het spoor 1-overzicht van deze dienst."""
    nurses, _ = spoor2_z.read_spoor1(
        os.path.join(spoor2_z.RESULTS_DIR, f"spoor1_overzicht_dpt_{dept}.xlsx"))
    return {nid: status for nid, _, _, status, _ in nurses if status.startswith("overgeplaatst")}


def load_dienst(dept, ez, fte=None):
    dummy = spoor2_z.ZConfig(modus="haalbaar")          # alleen om spoor2_z te laten inlezen
    inst = spoor2_z.load_dienst(dept, dummy, fte)
    inst.moved = moved_in(dept)
    if inst.moved:
        print(f"  dienst {dept}: {len(inst.moved)} overgeplaatste nurse(s), eigen personeel met "
              f"hun eigen voorkeuren: " + ", ".join(f"{k} ({v})" for k, v in sorted(inst.moved.items())))
    inst.raw = inst.pref                                 # ruwe scores (0..9, 100)
    inst.pref = [[[(ez.price(row[s]) if (s != F or ez.prijs_vrije_dag) else 0.0)
                   for s in range(NS)] for row in nurse] for nurse in inst.raw]
    ez.H = sum(inst.hire)
    configure(inst, ez)
    return inst


def configure(inst, ez):
    """Hangt de config aan de instance en zet de lineaire gewichten voor de DP-buurt
    (die kent alleen S en C exact; F, Y en P controleert _try_row met objective())."""
    inst.z = ez
    inst.N_eis = inst.days * sum(inst.req.values())
    if ez.modus == "euro":
        inst.w_pref, inst.w_wage, inst.w_fair = ez.lam_N, ez.lam_C, ez.w_H4
    elif ez.modus == "haalbaar":
        inst.w_pref, inst.w_wage, inst.w_fair = 0.0, 0.0, W_HARD
    else:
        raise ValueError(f"onbekende modus {ez.modus}")
    return inst


# ---------------------------------------------------------------------------
# Rooster met Z in euro en delta-evaluatie
# ---------------------------------------------------------------------------
class RosterEuro(RosterZ):
    """Evaluatie van Z in euro. Elke zet bestaat uit aanroepen van _set; per aanroep
    worden alleen de termen van die ene cel bijgewerkt (S, C, T, H4 via Roster;
    S_i en F, Y op de weekdag, de paren rond de dag hier)."""

    def _rebuild(self):
        I, z = self.I, self.I.z
        self.own = [not h for h in I.hire]
        self.own_idx = [i for i in range(I.n) if self.own[i]]
        self.R = [sum(all(I.raw[i][d][s] >= 100 for s in WORK) for d in range(I.days))
                  for i in range(I.n)]
        self.u = [max(0, self.R[i] - (I.days - I.target[i])) for i in range(I.n)]
        self.sum_W = sum(I.target)
        self.tw = z.p_T if z.modus == "euro" else W_HARD
        self.C_hire = z.c_H * z.H
        self.pw = [z.pair_w["E"], z.pair_w["L"], z.pair_w["N"], 0.0]
        n_own = len(self.own_idx)
        self.f_scale = z.alpha / (n_own - 1) if n_own > 1 else 0.0
        self.moves = 0
        Roster._rebuild(self)
        full = self.full_terms()
        self.swork, self.w100, self.D = full["swork"], full["w100"], full["D"]
        self.Fraw, self.y, self.Y_tot = full["Fraw"], full["y"], full["Y"]
        self.O, self.O_tot = full["O"], full["O_tot"]

    # --- paren, gewogen --------------------------------------------------------
    def _o_around(self, i, d):
        row, n, pw = self.x[i], 0.0, self.pw
        for t in (d - 1, d):
            if 0 <= t and t + 1 < self.I.days and row[t] == row[t + 1] != F:
                n += pw[row[t]]
        return n

    # --- fairness: bijdrage van nurse i als haar D gelijk is aan x ---------------
    def _g(self, i, x):
        """W_i * som_j max(0, x - D_j) + som_j W_j * max(0, D_j - x), j eigen, j != i."""
        D, W = self.D, self.I.target
        up = down = 0.0
        for j in self.own_idx:
            if j == i:
                continue
            diff = x - D[j]
            if diff > 0:
                up += diff
            elif diff < 0:
                down -= W[j] * diff
        return W[i] * up + down

    def _set(self, i, d, s, k):
        old = self.x[i][d]
        if old == s:
            return Roster._set(self, i, d, s, k)
        I = self.I
        wd = d % 7
        o0 = self._o_around(i, d)
        Roster._set(self, i, d, s, k)                      # S, C, T, H4, werkdagen
        p = I.pref[i][d]
        ds = (p[s] if s != F else 0.0) - (p[old] if old != F else 0.0)
        self.swork[i] += ds
        r = I.raw[i][d]
        self.w100[i] += (s != F and r[s] >= 100) - (old != F and r[old] >= 100)
        if self.own[i] and ds != 0.0:
            new_d = self.swork[i] / I.target[i]
            self.Fraw += self._g(i, new_d) - self._g(i, self.D[i])
            self.D[i] = new_d
        y1 = self._y_of(i, wd)
        self.Y_tot += y1 - self.y[i][wd]
        self.y[i][wd] = y1
        o1 = self._o_around(i, d)
        self.O[i] += o1 - o0
        self.O_tot += o1 - o0

    # --- criteria en doelfunctie -------------------------------------------------
    def crit(self):
        """Ruwe criteria: S, F, C in euro; Y in afwijkingen; P als aandeel zonder paar."""
        return {"S": self.pref_tot, "F": self.f_scale * self.Fraw, "Y": self.Y_tot,
                "P": 1 - self.O_tot / self.sum_W, "C": self.wage_tot + self.C_hire}

    def parts(self):
        """Bijdrage van elke term aan Z, in euro per 28 dagen."""
        z, c = self.I.z, self.crit()
        return {"Z_S": z.lam_N * c["S"], "Z_F": z.lam_N * c["F"],
                "Z_Y": z.lam_N * z.p_Y * c["Y"],
                "Z_P": z.lam_P * z.p_P * self.I.N_eis * c["P"],
                "Z_C": z.lam_C * c["C"], "Z_T": self.staff_tot,
                "Z_H4": self.I.w_fair * self.fair_tot}

    def objective(self):
        I = self.I
        hard = self.staff_tot + I.w_fair * self.fair_tot
        z = I.z
        if z.modus != "euro":
            return hard
        return (z.lam_N * (self.pref_tot + self.f_scale * self.Fraw + z.p_Y * self.Y_tot)
                + z.lam_P * z.p_P * I.N_eis * (1 - self.O_tot / self.sum_W)
                + z.lam_C * (self.wage_tot + self.C_hire) + hard)

    def raw(self):
        t = self.crit()
        t["T"] = self.staff_tot / self.tw
        t["H4"] = self.fair_tot
        return t

    def normalized(self, t=None):
        return None

    # --- volledige herberekening (controle) -------------------------------------
    def full_terms(self):
        I, x, pw = self.I, self.x, self.pw
        swork, w100, D, y, O = [], [], [], [], []
        S = C = 0.0
        work = [0] * I.n
        cnt = [[[[0, 0] for _ in WORK] for _ in range(I.days)] for _ in range(I.K)]
        for i in range(I.n):
            row, p, r = x[i], I.pref[i], I.raw[i]
            sw = sum(p[d][row[d]] for d in range(I.days) if row[d] != F)
            swork.append(sw)
            w100.append(sum(1 for d in range(I.days) if row[d] != F and r[d][row[d]] >= 100))
            D.append(sw / I.target[i] if self.own[i] else 0.0)
            S += sum(p[d][row[d]] for d in range(I.days))
            C += sum(I.wage[i][d][row[d]] for d in range(I.days))
            yi = []
            for wd in range(7):
                vals = [row[wd + 7 * w] for w in range(I.weeks)]
                yi.append(len(vals) - max(vals.count(v) for v in set(vals)))
            y.append(yi)
            O.append(sum(pw[row[t]] for t in range(I.days - 1) if row[t] == row[t + 1] != F))
            for d in range(I.days):
                if row[d] != F:
                    work[i] += 1
                    cnt[self.a[i][d]][d][row[d]][I.typ[i]] += 1
        # fairness met sorteren (zoals in de fairness-pdf), alleen eigen nurses
        order = sorted(self.own_idx, key=lambda i: D[i])
        Fraw = lower_sum = lower_cnt = 0.0
        for i in order:                       # som_i W_i * som_{j: D_j < D_i} (D_i - D_j)
            Fraw += I.target[i] * (lower_cnt * D[i] - lower_sum)
            lower_sum += D[i]
            lower_cnt += 1
        T = 0
        for k in range(I.K):
            for d in range(I.days):
                for s in WORK:
                    c1, c2 = cnt[k][d][s]
                    d1, d2 = I.demand[k][d][s]
                    T += max(0, d1 - c1) + max(0, d2 - c2)
        H4 = sum(abs(work[i] - I.target[i]) for i in range(I.n))
        return {"swork": swork, "w100": w100, "D": D, "Fraw": Fraw, "y": y,
                "Y": sum(map(sum, y)), "O": O, "O_tot": sum(O), "S": S, "C": C, "T": T,
                "H4": H4, "work": work}

    def verify(self, tol=1e-6):
        full = self.full_terms()
        pairs = {"S": (self.pref_tot, full["S"]), "F": (self.Fraw, full["Fraw"]),
                 "Y": (self.Y_tot, full["Y"]), "O": (self.O_tot, full["O_tot"]),
                 "C": (self.wage_tot, full["C"]), "T": (self.staff_tot / self.tw, full["T"]),
                 "H4": (self.fair_tot, full["H4"])}
        for name, (kept, true) in pairs.items():
            assert abs(kept - true) <= tol * max(1.0, abs(true)), \
                f"delta-evaluatie fout in {name}: bijgehouden {kept}, volledig {true} " \
                f"(na {self.moves} zetten)"
        self.Fraw, self.D = full["Fraw"], full["D"]          # afrondingsfouten wegwerken
        self.O_tot, self.O = full["O_tot"], full["O"]


# ---------------------------------------------------------------------------
# Herstelfase (zelfde cache als spoor2_z.py), eerste VND en VNS
# ---------------------------------------------------------------------------
def make_feasible(inst, x, tijd, seed):
    ez = inst.z
    configure(inst, replace(ez, modus="haalbaar"))
    random.seed(seed)
    t0 = time.time()
    deadline = t0 + tijd
    r = RosterEuro(inst, prepare_start(inst, x), None, False, False)
    spoor2.vnd(r, deadline)
    best, best_obj = [row[:] for row in r.x], r.objective()
    k, it = 1, 0
    while best_obj > 0 and time.time() < deadline:
        it += 1
        focused = SEARCH["vnd"] == "gericht" and it % SEARCH["full_every"] != 0
        r.focus = (set(), set()) if focused else None
        r.shake(k)
        spoor2.vnd(r, deadline)
        r.focus = None
        if r.objective() < best_obj:
            best, best_obj, k = [row[:] for row in r.x], r.objective(), 1
        else:
            r = RosterEuro(inst, best, None, False, False)
            k = k + 1 if k < SEARCH["k_max"] else 1
    t = RosterEuro(inst, best, None, False, False).raw()
    configure(inst, ez)
    print(f"  herstelfase: {time.time() - t0:.0f} s, T = {t['T']:.0f}, afwijking W_i = {t['H4']}")
    return best, time.time() - t0


def is_feasible(inst, x):
    full = RosterEuro(inst, x, None, False, False).full_terms()
    return full["T"] == 0 and full["H4"] == 0 and not check_roster(inst, x)


def feasible_start(inst, herstel, seed):
    key = ("|".join(inst.ids) + "#" + ",".join(map(str, inst.target)) + "#"
           + "".join(NAMES[s] for row in inst.cyclic for s in row))
    tag = hashlib.md5(key.encode()).hexdigest()[:8]
    path = os.path.join(FILES_DIR, f"herstel_dpt_{inst.dept_name}_seed{seed}_{tag}.txt")
    if os.path.exists(path):
        with open(path) as f:
            lines = f.read().split("\n")
        if lines[0] == key:
            x = [[NAMES.index(c) for c in ln] for ln in lines[1:1 + inst.n]]
            if is_feasible(inst, x):
                print(f"  herstelfase: rooster uit {os.path.basename(path)}")
                return x, 0.0
    x, secs = make_feasible(inst, inst.cyclic, herstel, seed)
    if is_feasible(inst, x):
        os.makedirs(FILES_DIR, exist_ok=True)
        with open(path, "w") as f:
            f.write(key + "\n" + "\n".join("".join(NAMES[s] for s in row) for row in x) + "\n")
    else:
        print(f"  herstelfase NIET haalbaar binnen {herstel:.0f} s (niet bewaard).")
    return x, secs


def first_vnd_start(inst, x, seed):
    """Eerste volledige VND, met cache. De sleutel bevat alle prijzen: een andere
    prijs geeft een nieuwe berekening."""
    key = ("".join(NAMES[s] for row in x for s in row) + "#"
           + json.dumps(asdict(inst.z), sort_keys=True) + f"#seed{seed}")
    tag = hashlib.md5(key.encode()).hexdigest()[:8]
    path = os.path.join(FILES_DIR, f"vndstart_euro_dpt_{inst.dept_name}_seed{seed}_{tag}.txt")
    if os.path.exists(path):
        with open(path) as f:
            lines = f.read().split("\n")
        if lines[0] == tag:
            print(f"  eerste VND: rooster uit {os.path.basename(path)} ({lines[1]})")
            return [[NAMES.index(c) for c in ln] for ln in lines[2:2 + inst.n]]
    random.seed(seed)
    t0 = time.time()
    r = RosterEuro(inst, prepare_start(inst, x), None, False, False)
    spoor2.vnd(r, None)
    secs = time.time() - t0
    y = [row[:] for row in r.x]
    print(f"  eerste VND: {secs:.0f} s, Z = € {r.objective():,.0f} (bewaard)")
    os.makedirs(FILES_DIR, exist_ok=True)
    with open(path, "w") as f:
        f.write(tag + "\n" + f"berekend in {secs:.0f} s, Z {r.objective():.2f}\n"
                + "\n".join("".join(NAMES[s] for s in row) for row in y) + "\n")
    return y


def run_vns(inst, seed, x):
    settings = {**spoor2.VNS_SETTINGS, "seed": seed, "vnd_mode": SEARCH["vnd"],
                "full_every": SEARCH["full_every"], "k_max": SEARCH["k_max"]}
    t0 = time.time()
    x = first_vnd_start(inst, x, seed)
    r = spoor2.vns(inst, x, floating=False, allow_transfer=False, verbose=True,
                   roster_cls=RosterEuro, first_vnd=False,
                   work_limit=SEARCH["werk"] * 1e6, **settings)
    r.verify()
    return r, time.time() - t0


# ---------------------------------------------------------------------------
# KPI's
# ---------------------------------------------------------------------------
KPI_FIELDS = [
    "label", "dienst", "fte_aanpassing", "nurses", "eigen", "overgeplaatst_in", "H_personen", "H_FTE",
    "Z", "Z_S", "Z_F", "Z_Y", "Z_P", "Z_C", "Z_T", "Z_H4",
    "S_euro", "F_euro", "Y_afwijkingen", "Y_pct_max", "O_w", "P_zonder_paar",
    "loon_28d", "c_H_28d", "jaarkost_totaal",
    "pen100_gewerkt", "pen100_onvermijdbaar", "pen100_vermijdbaar",
    "score_per_shift_eigen", "D_min", "D_max", "D_gem", "D_std",
    "gelijk_spoor1_pct", "T", "H4", "harde_overtredingen", "haalbaar",
    "over_T1", "over_T2", "over_E", "over_L", "over_N",
    "werk_M", "iteraties", "k_gebruik", "looptijd_s", "seed", "k_max", "vnd",
    "prijs_vrije_dag",
]


def kpi_row(r, label, secs):
    I = r.I
    full = r.full_terms()
    own = r.own_idx
    t, parts = r.raw(), r.parts()
    D = [full["D"][i] for i in own]
    raw_own = [I.raw[i][d][r.x[i][d]] for i in own for d in range(I.days) if r.x[i][d] != F]
    over = {s: sum(sum(r.cnt[0][day][s]) - I.req[s] for day in range(I.days)) for s in WORK}
    over_t = [sum(max(0, r.cnt[0][day][s][tp] - I.demand[0][day][s][tp])
                  for day in range(I.days) for s in WORK) for tp in (0, 1)]
    same = [sum(r.x[i][d] == I.cyclic[i][d] for d in range(I.days)) / I.days for i in range(I.n)]
    viol = len(check_roster(I, r.x))
    hires = [i for i in range(I.n) if I.hire[i]]
    return {
        "label": label, "dienst": I.dept_name, "fte_aanpassing": getattr(I, "fte_note", ""),
        "nurses": I.n, "eigen": len(own), "overgeplaatst_in": len(getattr(I, "moved", {})),
        "H_personen": len(hires),
        "H_FTE": sum(I.employment[i] for i in hires),
        "Z": r.objective(), **parts,
        "S_euro": t["S"], "F_euro": t["F"], "Y_afwijkingen": t["Y"],
        "Y_pct_max": 100 * t["Y"] / (21 * I.n), "O_w": full["O_tot"],
        "P_zonder_paar": t["P"],
        "loon_28d": full["C"], "c_H_28d": r.C_hire,
        "jaarkost_totaal": (full["C"] + r.C_hire) * PERIODS_PER_YEAR,
        "pen100_gewerkt": sum(full["w100"]), "pen100_onvermijdbaar": sum(r.u),
        "pen100_vermijdbaar": sum(max(0, full["w100"][i] - r.u[i]) for i in range(I.n)),
        "score_per_shift_eigen": statistics.mean(v for v in raw_own if v < 100),
        "D_min": min(D), "D_max": max(D), "D_gem": statistics.mean(D),
        "D_std": statistics.pstdev(D),
        "gelijk_spoor1_pct": 100 * statistics.mean(same),
        "T": full["T"], "H4": full["H4"], "harde_overtredingen": viol,
        "haalbaar": full["T"] == 0 and full["H4"] == 0 and viol == 0,
        "over_T1": over_t[0], "over_T2": over_t[1],
        "over_E": over[E], "over_L": over[L], "over_N": over[N],
        "werk_M": getattr(r, "work_units", 0) / 1e6 if hasattr(r, "work_units") else None,
        "iteraties": getattr(r, "iterations", None),
        "k_gebruik": " ".join(f"{k}:{n}" for k, n in sorted(getattr(r, "k_hist", {}).items())),
        "looptijd_s": round(secs, 1), "seed": SEARCH["seed"], "k_max": SEARCH["k_max"],
        "vnd": SEARCH["vnd"], "prijs_vrije_dag": I.z.prijs_vrije_dag,
    }


def kpi_path(dept):
    return os.path.join(FILES_DIR, f"kpi_euro_dpt_{dept}.csv")


def write_kpis(dept, row):
    path = kpi_path(dept)
    os.makedirs(FILES_DIR, exist_ok=True)
    if os.path.exists(path):
        with open(path, newline="") as f:
            header = f.readline().strip().split(";")
        if header != KPI_FIELDS:                # bestand is hier al gesloten (nodig op Windows)
            old = path.replace(".csv", f"_oud_{time.strftime('%Y%m%d_%H%M%S')}.csv")
            os.rename(path, old)
            print(f"  (oude KPI-csv met andere kolommen hernoemd naar {os.path.basename(old)})")
    new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=KPI_FIELDS, delimiter=";")
        if new:
            w.writeheader()
        w.writerow({k: spoor2_z._fmt(row.get(k)) for k in KPI_FIELDS})


def read_kpis(dept, label):
    path = kpi_path(dept)
    if not os.path.exists(path):
        return None
    with open(path, newline="") as f:
        rows = [r for r in csv.DictReader(f, delimiter=";") if r["label"] == label]
    return rows[-1] if rows else None


SHOW = [("Z", "Z (euro / 28 d)", ",.0f"), ("Z_S", "  lam_N x S  (voorkeur)", ",.0f"),
        ("Z_F", "  lam_N x F  (fairness)", ",.0f"), ("Z_Y", "  lam_N x pY x Y (cycliciteit)", ",.0f"),
        ("Z_P", "  lam_P x pP x Neis x P (continuïteit)", ",.0f"), ("Z_C", "  lam_C x C  (kost)", ",.0f"),
        ("Z_T", "  pT x T  (tekort)", ",.0f"), ("Z_H4", "  contractafwijking", ",.0f"),
        ("T", "tekort (shiften, moet 0)", ".0f"), ("H4", "afwijking W_i (moet 0)", ".0f"),
        ("harde_overtredingen", "overige harde regels (moet 0)", ".0f"),
        ("pen100_gewerkt", "gewerkte 100-shiften", ".0f"),
        ("pen100_onvermijdbaar", "  onvermijdbaar", ".0f"), ("pen100_vermijdbaar", "  vermijdbaar", ".0f"),
        ("score_per_shift_eigen", "gem. score per shift (eigen, zonder 100)", ".2f"),
        ("D_min", "D_i min (euro/shift)", ".2f"), ("D_max", "D_i max (euro/shift)", ".2f"),
        ("D_std", "D_i standaardafwijking", ".2f"),
        ("Y_afwijkingen", "Y afwijkingen van de modus", ".0f"), ("Y_pct_max", "Y in % van max", ".1f"),
        ("O_w", "gewogen paren", ".1f"), ("P_zonder_paar", "aandeel zonder paar", ".3f"),
        ("gelijk_spoor1_pct", "gelijk aan spoor 1 (% dagen)", ".1f"),
        ("loon_28d", "loonkost / 28 d", ",.0f"), ("jaarkost_totaal", "jaarkost (loon + c_H)", ",.0f"),
        ("over_T1", "overbezetting type 1 (shiften)", ".0f"), ("over_T2", "overbezetting type 2", ".0f"),
        ("werk_M", "rekenwerk (M)", ".1f"), ("iteraties", "iteraties", ".0f"),
        ("looptijd_s", "looptijd (s)", ".0f"),
        ("nurses", "nurses (personen)", ".0f"), ("eigen", "  eigen personeel", ".0f"),
        ("overgeplaatst_in", "    waarvan overgeplaatst", ".0f"),
        ("H_personen", "  aanwervingen", ".0f"), ("H_FTE", "  aanwervingen (FTE)", ".2f")]


def print_table(title, columns):
    w = 15
    print(f"\n{title}")
    print(f"  {'KPI':<40}" + "".join(f"{h:>{w}}" for h, _ in columns))
    for key, name, fm in SHOW:
        cells = []
        for _, row in columns:
            v = row.get(key)
            cells.append(f"{'-':>{w}}" if v in (None, "") else f"{format(float(v), fm):>{w}}")
        print(f"  {name:<40}" + "".join(cells))
    for h, row in columns:
        if str(row.get("haalbaar")) != "True":
            print(f"  ONHAALBAAR: {h}")


# ---------------------------------------------------------------------------
# Modi
# ---------------------------------------------------------------------------
def run_euro(dept, cfg, label, seed, fte, herstel):
    ez = make_config(cfg)
    inst = load_dienst(dept, ez, fte)
    if inst.fte_note:
        print(f"  scenario: {inst.fte_note}")
    start = RosterEuro(inst, inst.cyclic, None, False, False)
    start_row = kpi_row(start, f"{label}:start", 0.0)
    write_kpis(dept, start_row)
    x, t_fix = feasible_start(inst, herstel, seed)
    fix_row = kpi_row(RosterEuro(inst, x, None, False, False), f"{label}:herstel", t_fix)
    write_kpis(dept, fix_row)
    if not fix_row["haalbaar"]:
        print("  De herstelfase vond geen haalbaar rooster: VNS niet gestart. "
              "Geef meer tijd met --herstel.")
        return
    print(f"\n=== Dienst {dept}: Z in euro, budget {SEARCH['werk']:g}M rekenwerk ===")
    r, secs = run_vns(inst, seed, x)
    row = kpi_row(r, label, secs + t_fix)
    write_kpis(dept, row)
    spoor2.write_roster(r, os.path.join(RESULTS_DIR, f"spoor2_euro_{label}_dpt_{dept}.txt"),
                        dept_names=[dept])
    print_table(f"Dienst {dept} - {label}",
                [("start spoor 1", start_row), ("na herstel", fix_row), ("na VNS", row)])


def run_herstel(dept, cfg, label, seed, fte, tijd):
    ez = make_config(cfg)
    inst = load_dienst(dept, ez, fte)
    print(f"\n=== Dienst {dept}: haalbaarheidscheck (max {tijd:.0f} s)"
          f"{', scenario ' + inst.fte_note if inst.fte_note else ''} ===")
    x, secs = feasible_start(inst, tijd, seed)
    row = kpi_row(RosterEuro(inst, x, None, False, False), f"{label}:herstel", secs)
    write_kpis(dept, row)
    print("  HAALBAAR" if row["haalbaar"] else
          f"  NIET HAALBAAR (T = {row['T']}, H4 = {row['H4']}); niet gevonden bewijst niet "
          f"dat het onmogelijk is")


def run_kandidaten(dept, cfg, label):
    """Welke aanwervingen kunnen omlaag? Leest de marge per type uit de run 'label'."""
    row = read_kpis(dept, label)
    if row is None:
        raise SystemExit(f"geen run '{label}' in {kpi_path(dept)}: draai eerst de basisrun")
    inst = load_dienst(dept, make_config(cfg))
    margin = {1: int(float(row["over_T1"])), 2: int(float(row["over_T2"]))}
    print(f"\nDienst {dept}, run '{label}': overbezetting type 1 = {margin[1]}, "
          f"type 2 = {margin[2]} shiften per 28 dagen")
    found = False
    for i in range(inst.n):
        if not inst.hire[i]:
            continue
        t, e = inst.typ[i] + 1, inst.employment[i]
        steps = min(int(e / 0.25 + 1e-9), margin[t] // 5)
        if steps == 0:
            print(f"  {inst.ids[i]} (type {t}, {e:g} FTE): geen marge")
            continue
        found = True
        for s in range(1, steps + 1):
            new = e - 0.25 * s
            tag = f"{dept}_{inst.ids[i]}_{int(round(new * 100)):03d}"
            print(f"  {inst.ids[i]} -> {new:g} FTE ({5 * s} shiften minder):\n"
                  f"    python src/spoor2euro.py --modus herstel --dept {dept} "
                  f"--fte {inst.ids[i]}={new:g} --label {tag}\n"
                  f"    python src/spoor2euro.py --dept {dept} --fte {inst.ids[i]}={new:g} "
                  f"--label {tag}")
    if not found:
        print("  Geen enkele aanwerving past in de marge: de bezetting uit spoor 1 blijft.")
    print("  Let op: marge is nodig, niet voldoende (de overbezetting moet op de juiste dagen "
          "en shiften vallen). De herstelfase beslist.")


def run_vergelijk(dept, labels):
    rows = []
    for lab in labels:
        row = read_kpis(dept, lab)
        if row is None:
            raise SystemExit(f"geen run '{lab}' in {kpi_path(dept)}")
        rows.append((lab, row))
    print_table(f"Dienst {dept}: vergelijking (lager Z = beter; alleen geldig met dezelfde "
                f"prijzen, seed en budget)", rows)
    base = float(rows[0][1]["Z"])
    for lab, row in rows[1:]:
        dz = float(row["Z"]) - base
        print(f"  {lab}: Z {'+' if dz >= 0 else '-'}€ {abs(dz):,.0f} per 28 dagen t.o.v. "
              f"{rows[0][0]} -> {'slechter' if dz > 0 else 'beter'}")


def main():
    ap = argparse.ArgumentParser(description="Spoor 2 met doelfunctie Z in euro, per dienst")
    ap.add_argument("--modus", default="euro",
                    choices=("euro", "herstel", "kandidaten", "vergelijk"))
    ap.add_argument("--dept", default="A", help="één dienst, standaard A")
    ap.add_argument("--label", default="basis")
    ap.add_argument("--fte", default=None)
    ap.add_argument("--config", default=CONFIG_FILE)
    ap.add_argument("--werk", type=float, help="budget in miljoen rekenwerk (standaard config)")
    ap.add_argument("--seed", type=int, help="één seed i.p.v. de standaard 1, 2, 3")
    ap.add_argument("--herstel", type=float, help="max. seconden herstelfase (standaard config)")
    ap.add_argument("--kmax", type=int)
    args = ap.parse_args()

    cfg = load_config(args.config)
    SEARCH["vnd"] = cfg.get("vnd", SEARCH["vnd"])
    SEARCH["full_every"] = cfg.get("full_every", SEARCH["full_every"])
    SEARCH["k_max"] = args.kmax or cfg.get("k_max", SEARCH["k_max"])
    SEARCH["werk"] = args.werk or SEARCH["werk"]          # vast 200M (config wordt genegeerd)
    herstel = args.herstel or cfg.get("herstel", 900)
    fte = spoor2_z.parse_fte(args.fte)
    depts = args.dept.upper()
    if len(depts) != 1:
        raise SystemExit("geef precies één dienst, bv. --dept A")
    seeds = [args.seed] if args.seed is not None else SEEDS
    for seed in seeds:
        SEARCH["seed"] = seed
        label = f"{args.label}_s{seed}" if len(seeds) > 1 else args.label
        print(f"\nZoeken: {SEARCH['vnd']} VND, k_max = {SEARCH['k_max']}, "
              f"budget {SEARCH['werk']:g}M rekenwerk, seed {SEARCH['seed']}")
        for d in depts:
            if args.modus == "euro":
                run_euro(d, cfg, label, SEARCH["seed"], fte, herstel)
            elif args.modus == "herstel":
                run_herstel(d, cfg, label, SEARCH["seed"], fte, herstel)
            elif args.modus == "kandidaten":
                run_kandidaten(d, cfg, args.label)
            else:
                run_vergelijk(d, args.label.split(","))
        if args.modus in ("kandidaten", "vergelijk"):
            break                                   # hangt niet van de seed af: één keer


if __name__ == "__main__":
    main()