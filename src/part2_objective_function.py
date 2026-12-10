"""
Spoor 2 - doelfunctie Z: evaluatie en rapportering voor de VNS uit spoor2.py.

Wat dit bestand toevoegt (de buurten en de zoeklogica van spoor2.py blijven gelijk):
  - RosterZ: het rooster van spoor2.py, maar met doelfunctie Z en delta-evaluatie per cel;
  - de payoff-procedure: per criterium (S, F, Y, P, C) één run, met als uitvoer de
    payoff-tabel en de normalisatieconstanten (ideaal en nadir) per dienst;
  - scenario's met een andere tewerkstelling voor aanwervingen (--fte) en een snelle
    haalbaarheidscheck (--modus herstel);
  - de KPI-rapportering (tabel op het scherm + csv per dienst).

De VNS draait PER DIENST (één afdeling per Instance, geen floats, geen overplaatsingen).
Nurses liggen vast: eigen personeel + aanwervingen uit spoor 1 (eventueel met een andere
FTE via --fte); ontslagen nurses doen niet mee.

Criteria (allemaal minimaliseren):
  S  = som van de voorkeurscores op alle dagen (ook de score voor vrij), alle nurses
  F  = som over de eigen nurses van d_i^2,
       d_i = (score op de gewerkte dagen - 100 * u_i) / W_i,
       u_i = max(0, R_i - (28 - W_i)), R_i = dagen waarop E, L en N alle drie 100 zijn
  Y  = som over nurses en weekdagen van 4 - (aantal keer de modus voorkomt)   (voorspelbaarheid)
  P  = 1 - (som O_i) / (som W_i), O_i = dagen t met x[t] = x[t+1] != vrij      (continuïteit)
  C  = loonkost + c_H * H   (c_H = kost per aanwerving per periode van 28 dagen)
  T  = per (dag, shift): max(0, min. type 1 - type 1) + max(0, (eis - min. type 1) - type 2)
       (type 1 en type 2 vervangen elkaar niet; eis = minimum Case C + 25% buffer = eis Case D)

Normalisatie (payoff-tabel): X^ = (X - X_min) / (X_nad - X_min), met X_min = beste en
X_nad = slechtste waarde van X over de vijf payoff-runs.

Doelfunctie (minimaliseren):
    Z  = wZ_N * N^ + wZ_P * P^ + wZ_C * C^ + w_T * T
    N^ = wN_S * S^ + wN_F * F^ + wN_Y * Y^
Daarnaast blijft de harde regel H4 (exact W_i shiften) zoals in spoor2.py: W_HARD per
shift verschil. Z is lineair in de ruwe criteria; configure() rekent de coëfficiënten één
keer uit (inst.coef, inst.const).

Payoff-run voor criterium X (modus payoffX):
    X / X_ref + eps_payoff * som over de andere criteria K van K / K_ref + harde termen
    met K_ref = waarde van K in het herstelde rooster, zodat de tiebreakers klein blijven.

Een score 100 is GEEN verlof: werken op een 100-dag mag (leave_threshold = oneindig),
het is gewoon heel duur via S en F.

Bestanden (in de projectmap):
  data/Excel_Group11_Case_A_B_C_D.xlsx       voorkeuren (tabbladen 'Department X - Preferences')
  results/spoor1_overzicht_dpt_X.xlsx        cyclisch rooster ('Cyclisch rooster') en eis ('Dekking')
  config_z.json                              parameters
  files/payoff_dpt_X.txt                     normalisatieconstanten (uitvoer van --modus payoff)
  files/payoff_tabel_dpt_X.csv               payoff-tabel (5 runs x 5 criteria)
  files/herstel_dpt_X_seedS_<code>.txt       cache van de herstelfase (één per bezetting)
  files/kpi_dpt_X.csv, files/kpi_totaal.csv  KPI's, één rij per run

Gebruik:
  python src/spoor2_z.py --modus payoff  --dept A --tijd 600         # payoff-runs (5 per dienst)
  python src/spoor2_z.py --modus payoffS --dept A --tijd 1800        # één payoff-run (rekentijd testen)
  python src/spoor2_z.py --modus normaal --dept ABCD --tijd 600      # gewone run
  python src/spoor2_z.py --modus herstel --dept A --fte NEWA03=0.5   # haalbaarheidscheck scenario
  python src/spoor2_z.py --modus normaal --dept A --fte NEWA03=0.5 --label A_NEWA03_050
  gevoeligheid:  --cH 80 | --w_fair 0.3 | --w_kost 0.1 | --w_patient 0.3  (+ --label)
  totaal van de vier diensten opnieuw opbouwen uit de csv's: --modus totaal --label ...
  zoeken:  --vnd gericht|volledig  --kmax 5  --full_every 50   (ook als sleutels in config_z.json)

VND na het schudden (--vnd):
  volledig = alle stappen van alle nurses opnieuw testen;
  gericht  = alleen stappen waarin een nurse uit het zoekgebied meedoet OF die een dag uit
             het zoekgebied raken; zoekgebied = de geschudde nurses en dagen, groeit bij elke
             verbetering. De DP-buurt herplant alleen de nurses uit het zoekgebied. Om de
             full_every iteraties en op het einde (op het beste rooster) een volledige VND.
"""

import argparse
import csv
import hashlib
import json
import math
import os
import re
import statistics
import time
import random
from dataclasses import dataclass, replace

import openpyxl

import part2_heuristic as spoor2
from part2_heuristic import (E, L, N, F, WORK, NS, NAMES, W_HARD, HIRE_PREFIX, SHIFTS_FULL_TIME,
                    Instance, Roster, check_roster, prepare_start, vns, _wage_row, _prev_from_cyclic)

DEPT_NAMES = "ABCD"
SHIFT_OF = {"Early": E, "Late": L, "Night": N}
LETTER_OF = {"E": E, "L": L, "N": N, "-": F}
PREF_COLUMN = spoor2.PREF_COLUMN            # per dag 5 kolommen E, D, L, N, F (D niet gebruikt)
HIRE_PREF = 5                               # aanwerving: score 5 op elke optie, elke dag
PERIODS_PER_YEAR = 13                       # 13 periodes van 28 dagen = 364 dagen

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
DATA_DIR = os.path.join(ROOT, "data")
RESULTS_DIR = os.path.join(ROOT, "results")
FILES_DIR = os.path.join(ROOT, "files")
EXCEL_FILE = "Excel_Group11_Case_A_B_C_D.xlsx"
CONFIG_FILE = os.path.join(ROOT, "config_z.json")

CRITERIA = ("S", "F", "Y", "P", "C")
PAYOFF_MODES = {f"payoff{c}": c for c in CRITERIA}         # payoffS, payoffF, ...
MODES = tuple(PAYOFF_MODES) + ("normaal", "haalbaar")
PAYOFF_KEYS = tuple(f"{c}_{k}" for c in CRITERIA for k in ("min", "nad"))
# Zoekinstellingen (main() vult ze aan uit config_z.json en de opdrachtregel)
SEARCH = {"vnd": "gericht", "full_every": 50, "k_max": spoor2.VNS_SETTINGS["k_max"]}

CRIT_NAMES = {"S": "voorkeur", "F": "fairness", "Y": "voorspelbaarheid",
              "P": "continuïteit", "C": "kost"}


# ---------------------------------------------------------------------------
# Parameters
# ---------------------------------------------------------------------------
@dataclass
class ZConfig:
    modus: str = "normaal"                  # payoffS/F/Y/P/C, normaal of haalbaar
    c_H: float = 40.0                       # kost per aanwerving per periode van 28 dagen (EUR)
    w_N: tuple = (0.7, 0.2, 0.1)            # gewichten binnen N: S, F, Y
    w_Z: tuple = (0.6, 0.05, 0.35)          # gewichten in Z: N, P, C
    w_T: float = 10.0                       # tekortgewicht in Z
    w_T_payoff: float = W_HARD              # tekortgewicht in de payoff-runs en de herstelfase
    eps_payoff: float = 0.001               # gewicht van de tiebreakers in de payoff-runs
    check_every: int = 1000                 # om de zoveel zetten alles volledig herberekenen
    H: int = 0                              # aantal aanwervingen (personen) in deze dienst
    payoff: dict = None                     # normalisatieconstanten (PAYOFF_KEYS)
    ref: dict = None                        # schaal per criterium in de payoff-runs

    def weights(self):
        """Gewicht van elk criterium in Z (vóór normalisatie)."""
        (wS, wF, wY), (wN, wP, wC) = self.w_N, self.w_Z
        return {"S": wN * wS, "F": wN * wF, "Y": wN * wY, "P": wP, "C": wC}


def load_config(path=CONFIG_FILE):
    with open(path) as f:
        return json.load(f)


def reweight(weights, index, value):
    """Gewicht 'index' wordt 'value'; de andere gewichten worden proportioneel
    herschaald zodat de som gelijk blijft (bv. fairness 0,3 binnen N)."""
    total = sum(weights)
    rest = total - weights[index]
    return tuple(value if j == index else w * (total - value) / rest
                 for j, w in enumerate(weights))


def parse_fte(text):
    """'NEWA03=0.5,NEWA07=0' -> {'NEWA03': 0.5, 'NEWA07': 0.0}"""
    out = {}
    if not text:
        return out
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise SystemExit(f"--fte: '{part}' heeft niet de vorm ID=FTE")
        nid, val = part.split("=", 1)
        out[nid.strip()] = float(val)
    return out


# ---------------------------------------------------------------------------
# Inlezen van één dienst
# ---------------------------------------------------------------------------
_WB_CACHE = {}


def _workbook(path):
    if path not in _WB_CACHE:
        _WB_CACHE[path] = openpyxl.load_workbook(path, data_only=True)
    return _WB_CACHE[path]


def read_preferences(wb, dept, days=28):
    """Voorkeurscores per nurse: dict id -> pref[d][s] (s = E, L, N, F).
    Lege of niet-numerieke cellen worden 0, met een waarschuwing (bv. 302A024, dag 7)."""
    ws = wb[f"Department {dept} - Preferences"]
    head = next(r for r in range(1, ws.max_row + 1)
                if str(ws.cell(r, 2).value or "").strip() == "E")
    assert [ws.cell(head, c).value for c in range(2, 7)] == ["E", "D", "L", "N", "F"], \
        f"onverwachte kolomkoppen in 'Department {dept} - Preferences'"
    prefs = {}
    for row in ws.iter_rows(min_row=head + 1, values_only=True):
        nid = row[0]
        if not (isinstance(nid, str) and re.fullmatch(r"30[12][A-D]\d{3}", nid.strip())):
            continue
        nid = nid.strip()
        vals = list(row[1:1 + 5 * days])
        empty = {}
        for c, v in enumerate(vals):
            if not isinstance(v, (int, float)):
                empty.setdefault(c // 5 + 1, []).append("EDLNF"[c % 5])
                vals[c] = 0
        for day, cols in empty.items():
            print(f"  WAARSCHUWING: {nid}, dag {day}: lege cellen {', '.join(cols)} -> 0")
        prefs[nid] = [[vals[5 * d + PREF_COLUMN[s]] for s in range(NS)] for d in range(days)]
    return prefs


def read_spoor1(path, days=28):
    """Cyclisch rooster en eis uit spoor1_overzicht_dpt_X.xlsx.
    Geeft (nurses, demand): nurses = lijst (id, type 1/2, FTE, status, standaardweek),
    demand[s] = (eis Case D = minimum Case C + 25% buffer, min. type 1)."""
    wb = _workbook(path)
    ws = wb["Cyclisch rooster"]
    rows = list(ws.iter_rows(values_only=True))
    hdr = rows[0]
    col = {h: j for j, h in enumerate(hdr)}
    day_cols = [col[d] for d in ("Ma", "Di", "Wo", "Do", "Vr", "Za", "Zo")]
    nurses = []
    for r in rows[1:]:
        if not r[0]:
            continue
        status = str(r[col["Status"]]).strip()
        if status == "ontslagen":                   # ontslagen nurses doen niet mee
            continue
        week = [LETTER_OF[str(r[c]).strip()] for c in day_cols]
        nurses.append((str(r[0]).strip(), int(r[col["Type"]]), float(r[col["Tewerkstelling"]]),
                       status, week))
    ws = wb["Dekking"]
    demand = {}
    for r in list(ws.iter_rows(values_only=True))[1:]:
        if r[0] in SHIFT_OF:
            val = (int(r[5]), int(r[6]))            # eis Case D (met buffer), min. type I
            s = SHIFT_OF[r[0]]
            # de eis is per shift elke dag gelijk; anders zou de code hieronder fout zijn
            assert demand.get(s, val) == val, f"eis voor {r[0]} verschilt per dag in {path}"
            demand[s] = val
    assert set(demand) == set(WORK), f"tabblad Dekking onvolledig in {path}"
    return nurses, demand


def load_dienst(dept, z, fte=None, data_dir=DATA_DIR, results_dir=RESULTS_DIR, days=28):
    """Instance voor één dienst. 'z' (ZConfig) wordt aan de instance gehangen als inst.z.
    fte: dict id -> nieuwe tewerkstelling voor aanwervingen (0 = niet aanwerven)."""
    fte = dict(fte or {})
    nurses, dem = read_spoor1(os.path.join(results_dir, f"spoor1_overzicht_dpt_{dept}.xlsx"), days)
    prefs = read_preferences(_workbook(os.path.join(data_dir, EXCEL_FILE)), dept, days)
    known = {n[0] for n in nurses}
    unknown = [nid for nid in fte if nid not in known]
    if unknown:
        raise SystemExit(f"--fte: {', '.join(unknown)} niet gevonden in dienst {dept}")
    pref, typ, cyclic, target, wage, ids, emp, notes = [], [], [], [], [], [], [], []
    for nid, t, e, status, week in nurses:
        hire = nid.startswith(HIRE_PREFIX)
        assert hire == (status == "aanwerving"), f"{nid}: status '{status}' past niet bij het id"
        if nid in fte:
            new = fte[nid]
            if not hire:
                raise SystemExit(f"--fte: {nid} is eigen personeel; alleen aanwervingen "
                                 f"({HIRE_PREFIX}...) kunnen een andere FTE krijgen")
            if abs(4 * new - round(4 * new)) > 1e-9 or new < 0:
                raise SystemExit(f"--fte: {nid}={new} is geen veelvoud van 0,25")
            if new > e + 1e-9:
                raise SystemExit(f"--fte: {nid}={new} is hoger dan in spoor 1 ({e})")
            notes.append(f"{nid}={new:g}")
            if new == 0:
                continue                            # niet aanwerven: doet niet mee
            e = new
        if hire:
            p = [[HIRE_PREF] * NS for _ in range(days)]
        else:
            if nid not in prefs:
                raise ValueError(f"{nid} ontbreekt in 'Department {dept} - Preferences'")
            p = prefs[nid]
        W = SHIFTS_FULL_TIME * e
        assert abs(W - round(W)) < 1e-9, f"{nid}: W_i = 20 x {e} is geen geheel getal"
        pref.append(p)
        typ.append(t - 1)                           # type 1/2 -> 0/1
        cyclic.append(week * (days // 7))
        target.append(round(W))
        wage.append(_wage_row(t - 1, days))
        ids.append(nid)
        emp.append(e)
    demand = [[[[dem[s][1], dem[s][0] - dem[s][1]] for s in WORK] for _ in range(days)]]
    prev = [_prev_from_cyclic(row) for row in cyclic]
    inst = Instance(pref=pref, typ=typ, dept=[0] * len(pref), demand=demand, cyclic=cyclic,
                    target=target, wage=wage, ids=ids, employment=emp,
                    prev_last=[q[0] for q in prev], prev_run=[q[1] for q in prev],
                    leave_threshold=math.inf,       # 100 = liever niet, geen verlof
                    w_away=0.0, w_over=0.0, w_dev=0.0, w_fair=W_HARD)
    inst.dept_name = dept
    inst.req = {s: dem[s][0] for s in WORK}
    inst.fte_note = ",".join(notes)
    z.H = sum(inst.hire)                            # alleen aanwervingen die meedoen
    configure(inst, z)
    return inst


def configure(inst, z):
    """Hangt z aan de instance en rekent de doelfunctie uit als lineaire functie van de
    ruwe criteria: objective = som coef[X] * X + const + harde termen.
    De DP-buurt gebruikt de lineaire gewichten van S en C (w_pref, w_wage); F, Y en P kan
    hij niet exact meenemen (_try_row controleert met de echte doelfunctie)."""
    if z.modus not in MODES:
        raise ValueError(f"onbekende modus {z.modus}")
    inst.z = z
    coef, const = {c: 0.0 for c in CRITERIA}, 0.0
    if z.modus in PAYOFF_MODES:
        if not z.ref:
            raise ValueError("payoff-modus zonder schaal (z.ref): gebruik payoff_instance()")
        main = PAYOFF_MODES[z.modus]
        for c in CRITERIA:
            coef[c] = (1.0 if c == main else z.eps_payoff) / z.ref[c]
    elif z.modus == "normaal":
        p, w = z.payoff, z.weights()
        if not p:
            raise ValueError("modus normaal zonder payoff-constanten")
        for c in CRITERIA:
            coef[c] = w[c] / (p[f"{c}_nad"] - p[f"{c}_min"])
            const -= coef[c] * p[f"{c}_min"]
    inst.coef, inst.const = coef, const
    inst.w_pref, inst.w_wage = coef["S"], coef["C"]
    return inst


# ---------------------------------------------------------------------------
# Rooster met doelfunctie Z en delta-evaluatie
# ---------------------------------------------------------------------------
class RosterZ(Roster):
    """Roster uit spoor2.py met doelfunctie Z. Alle buurten, de harde regels en de
    zoeklogica komen uit Roster; hier verandert alleen de evaluatie.

    Delta-evaluatie: elke zet (uit elke buurt, ook schudden en DP) bestaat uit een reeks
    aanroepen van _set(i, d, s, k). Per aanroep worden alleen de bijdragen van die ene
    cel bijgewerkt: S en C (via Roster), Swork_i en d_i (F), y_i,d voor de weekdag d % 7
    (Y), de paren (d-1, d) en (d, d+1) (O) en het tekort voor (d, oude shift) en
    (d, nieuwe shift) (T). Omdat de aanroepen na elkaar gebeuren, is de som van de
    verschillen exact de delta van de hele zet: niets telt dubbel, ook niet als twee
    gewijzigde dagen op dezelfde weekdag of naast elkaar vallen."""

    def _rebuild(self):
        I, z = self.I, self.I.z
        self.own = [not h for h in I.hire]
        self.R = [sum(all(I.pref[i][d][s] >= 100 for s in WORK) for d in range(I.days))
                  for i in range(I.n)]
        self.u = [max(0, self.R[i] - (I.days - I.target[i])) for i in range(I.n)]
        self.sum_W = sum(I.target)
        self.tw = z.w_T if z.modus == "normaal" else z.w_T_payoff
        self.C_hire = z.c_H * z.H
        self.moves = 0
        super()._rebuild()
        full = self.full_terms()
        self.swork, self.w100, self.dv = full["swork"], full["w100"], full["dv"]
        self.F_tot, self.y, self.Y_tot = full["F"], full["y"], full["Y"]
        self.O, self.O_tot = full["O"], full["O_tot"]

    # --- H8/H9: in spoor 2 met Z doet iedereen mee, ook elke aanwerving ------
    def _used(self, i):
        return True

    # --- T: tekort per (dag, shift), type 1 en type 2 apart --------------------
    def _cell(self, k, d, s):
        s1, s2, _, _ = self._short_over(k, d, s)
        return self.tw * (s1 + s2)

    # --- kleine hulpfuncties ---------------------------------------------------
    def _y_of(self, i, wd):
        """4 - (aantal keer de modus voorkomt) op weekdag wd."""
        vals = [self.x[i][wd + 7 * w] for w in range(self.I.weeks)]
        return len(vals) - max(vals.count(v) for v in set(vals))

    def _o_around(self, i, d):
        """Aantal O-paren (t, t+1) met t in {d-1, d}: zelfde shift, niet vrij."""
        row, n = self.x[i], 0
        for t in (d - 1, d):
            if 0 <= t and t + 1 < self.I.days and row[t] == row[t + 1] != F:
                n += 1
        return n

    def _d_of(self, i):
        return (self.swork[i] - 100 * self.u[i]) / self.I.target[i]

    # --- één cel wijzigen --------------------------------------------------------
    def _set(self, i, d, s, k):
        old = self.x[i][d]
        if old == s:                        # alleen een andere afdeling: Z verandert niet
            return super()._set(i, d, s, k)
        wd = d % 7
        o0 = self._o_around(i, d)
        super()._set(i, d, s, k)            # S, C, T, werkdagen, H4
        p = self.I.pref[i][d]
        self.swork[i] += (p[s] if s != F else 0) - (p[old] if old != F else 0)
        self.w100[i] += ((s != F and p[s] >= 100) - (old != F and p[old] >= 100))
        if self.own[i]:
            dn = self._d_of(i)
            self.F_tot += dn * dn - self.dv[i] * self.dv[i]
            self.dv[i] = dn
        y1 = self._y_of(i, wd)
        self.Y_tot += y1 - self.y[i][wd]
        self.y[i][wd] = y1
        o1 = self._o_around(i, d)
        self.O[i] += o1 - o0
        self.O_tot += o1 - o0

    # --- de criteria -------------------------------------------------------------
    def crit(self):
        """De vijf ruwe criteria uit de bijgehouden totalen."""
        return {"S": self.pref_tot, "F": self.F_tot, "Y": self.Y_tot,
                "P": 1 - self.O_tot / self.sum_W, "C": self.wage_tot + self.C_hire}

    def raw(self):
        """Ruwe criteria + tekort T en afwijking van W_i (H4)."""
        t = self.crit()
        t["T"] = self.staff_tot / self.tw
        t["H4"] = self.fair_tot
        return t

    def normalized(self, t=None):
        """Genormaliseerde criteria en Z (None als er geen payoff-constanten zijn)."""
        z, p = self.I.z, self.I.z.payoff
        if not p:
            return None
        t = t or self.raw()
        out = {f"{c}_hat": (t[c] - p[f"{c}_min"]) / (p[f"{c}_nad"] - p[f"{c}_min"])
               for c in CRITERIA}
        wS, wF, wY = z.w_N
        out["N_hat"] = wS * out["S_hat"] + wF * out["F_hat"] + wY * out["Y_hat"]
        w = z.weights()
        out["Z"] = sum(w[c] * out[f"{c}_hat"] for c in CRITERIA) + z.w_T * t["T"]
        return out

    def objective(self):
        c, I = self.I.coef, self.I
        hard = self.staff_tot + I.w_fair * self.fair_tot     # tw * T (via _cell) + H4
        return (c["S"] * self.pref_tot + c["F"] * self.F_tot + c["Y"] * self.Y_tot
                + c["P"] * (1 - self.O_tot / self.sum_W)
                + c["C"] * (self.wage_tot + self.C_hire) + I.const + hard)

    # --- de snelle ruilfilter van spoor2.py kent Z niet: altijd exact evalueren ------
    def _swap_delta(self, changes):
        return None

    # --- DP: zonder het 'volledig vrij'-plan voor aanwervingen ---------------------
    def dp_step(self):
        """Zoals Roster.dp_step, maar zonder het plan 'deze aanwerving werkt niet':
        in spoor 2 met Z werkt elke nurse exact W_i, dus dat plan wordt altijd afgewezen.
        Gerichte VND: alleen de nurses uit het zoekgebied (de nurse-lijst)."""
        nurses = (list(range(self.I.n)) if self.focus is None else sorted(self.focus[0]))
        random.shuffle(nurses)
        for i in nurses:
            plan = self._best_row(i)
            if plan is None:
                continue
            ch = [(i, d, s, k) for d, (s, k) in enumerate(plan)]
            if self.changes_something(ch) and self._try_row(i, ch):
                return True
        return False

    # --- controle: om de check_every zetten alles volledig herberekenen -----------
    def try_move(self, changes, accept=lambda delta: delta < -1e-9):
        ok = super().try_move(changes, accept)
        self._tick()
        return ok

    def _try_row(self, i, changes):
        ok = super()._try_row(i, changes)
        self._tick()
        return ok

    def _tick(self):
        self.moves += 1
        every = self.I.z.check_every
        if every and self.moves % every == 0:
            self.verify()

    def full_terms(self):
        """Alle termen volledig opnieuw uit x, zonder de bijgehouden tellers."""
        I, x = self.I, self.x
        swork, w100, dv, y, O = [], [], [], [], []
        S = C = 0.0
        F_tot = 0.0
        work = [0] * I.n
        cnt = [[[[0, 0] for _ in WORK] for _ in range(I.days)] for _ in range(I.K)]
        for i in range(I.n):
            row, p = x[i], I.pref[i]
            sw = sum(p[d][row[d]] for d in range(I.days) if row[d] != F)
            swork.append(sw)
            w100.append(sum(1 for d in range(I.days) if row[d] != F and p[d][row[d]] >= 100))
            S += sum(p[d][row[d]] for d in range(I.days))
            C += sum(I.wage[i][d][row[d]] for d in range(I.days))
            di = (sw - 100 * self.u[i]) / I.target[i]
            dv.append(di if self.own[i] else 0.0)
            if self.own[i]:
                F_tot += di * di
            yi = []
            for wd in range(7):
                vals = [row[wd + 7 * w] for w in range(I.weeks)]
                yi.append(len(vals) - max(vals.count(v) for v in set(vals)))
            y.append(yi)
            O.append(sum(1 for t in range(I.days - 1) if row[t] == row[t + 1] != F))
            for d in range(I.days):
                if row[d] != F:
                    work[i] += 1
                    cnt[self.a[i][d]][d][row[d]][I.typ[i]] += 1
        T = 0
        for k in range(I.K):
            for d in range(I.days):
                for s in WORK:
                    c1, c2 = cnt[k][d][s]
                    d1, d2 = I.demand[k][d][s]
                    T += max(0, d1 - c1) + max(0, d2 - c2)
        H4 = sum(abs(work[i] - I.target[i]) for i in range(I.n))
        return {"swork": swork, "w100": w100, "dv": dv, "F": F_tot, "y": y,
                "Y": sum(map(sum, y)), "O": O, "O_tot": sum(O), "S": S, "C": C, "T": T,
                "H4": H4}

    def verify(self, tol=1e-6):
        full = self.full_terms()
        pairs = {"S": (self.pref_tot, full["S"]), "F": (self.F_tot, full["F"]),
                 "Y": (self.Y_tot, full["Y"]), "O": (self.O_tot, full["O_tot"]),
                 "C": (self.wage_tot, full["C"]), "T": (self.staff_tot / self.tw, full["T"]),
                 "H4": (self.fair_tot, full["H4"])}
        for name, (kept, true) in pairs.items():
            assert abs(kept - true) <= tol, \
                f"delta-evaluatie fout in {name}: bijgehouden {kept}, volledig {true} " \
                f"(na {self.moves} zetten)"
        self.F_tot = full["F"]              # afrondingsfouten wegwerken
        self.dv = full["dv"]


# ---------------------------------------------------------------------------
# Herstelfase en VNS per dienst
# ---------------------------------------------------------------------------
SPEED_TEST_N = 1000


def make_feasible(inst, x, tijd, seed=0):
    """Herstelfase vóór de VNS: alleen de harde termen (T en de afwijking van W_i)
    minimaliseren, met dezelfde buurten en hetzelfde schudden. Hier krijgen o.a. de
    deeltijdsen hun extra vrije dagen (het cyclische rooster van spoor 1 geeft iedereen
    een 5-2-patroon; case §6.4: die vrije dagen horen pas in het maandrooster).
    Stopt zodra het rooster haalbaar is of de tijd op is."""
    z = inst.z
    configure(inst, replace(z, modus="haalbaar"))
    random.seed(seed)
    t0 = time.time()
    deadline = t0 + tijd
    r = RosterZ(inst, prepare_start(inst, x), None, False, False)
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
            r = RosterZ(inst, best, None, False, False)
            k = k + 1 if k < SEARCH["k_max"] else 1
    t = RosterZ(inst, best, None, False, False).raw()
    configure(inst, z)
    print(f"  herstelfase: {time.time() - t0:.0f} s, T = {t['T']:.0f}, afwijking W_i = {t['H4']}")
    return best, time.time() - t0


def feasible_start(inst, herstel, seed=0):
    """Herstelfase met cache: files/herstel_dpt_X_seedS_<code>.txt (één rij per nurse, ELNF).
    De cache wordt alleen gebruikt als de nurses, hun W_i en het cyclische rooster
    dezelfde zijn."""
    key = ("|".join(inst.ids) + "#" + ",".join(map(str, inst.target)) + "#"
           + "".join(NAMES[s] for row in inst.cyclic for s in row))
    tag = hashlib.md5(key.encode()).hexdigest()[:8]         # één bestand per bezetting
    path = os.path.join(FILES_DIR, f"herstel_dpt_{inst.dept_name}_seed{seed}_{tag}.txt")
    if os.path.exists(path):
        with open(path) as f:
            lines = f.read().split("\n")
        if lines[0] == key:
            x = [[NAMES.index(c) for c in ln] for ln in lines[1:1 + inst.n]]
            if _is_feasible(inst, x):
                print(f"  herstelfase: rooster uit {os.path.basename(path)}")
                return x, 0.0
            print(f"  herstelfase: {os.path.basename(path)} is niet haalbaar, opnieuw zoeken")
    x, secs = make_feasible(inst, inst.cyclic, herstel, seed)
    if _is_feasible(inst, x):                       # alleen een haalbaar rooster bewaren
        os.makedirs(FILES_DIR, exist_ok=True)
        with open(path, "w") as f:
            f.write(key + "\n" + "\n".join("".join(NAMES[s] for s in row) for row in x) + "\n")
    else:
        print(f"  herstelfase niet haalbaar binnen {herstel:.0f} s: niet bewaard in de cache. "
              f"Geef meer tijd (--herstel bij payoff/normaal, --tijd bij --modus herstel).")
    return x, secs


def _is_feasible(inst, x):
    """T = 0, exact W_i en geen andere overtredingen."""
    full = RosterZ(inst, x, None, False, False).full_terms()
    return full["T"] == 0 and full["H4"] == 0 and not check_roster(inst, x)


def budget_text(tijd):
    werk = SEARCH.get("werk")
    return f"budget {werk:g}M rekenwerk" if werk else f"{tijd:.0f} s"


def speed_test(inst, x, n=SPEED_TEST_N):
    """Vaste hoeveelheid rekenwerk (n keer alle termen van rooster x volledig berekenen).
    Dezelfde dienst en hetzelfde rooster geven altijd hetzelfde werk: de duur is dus een
    maat voor de snelheid van de computer op dat moment."""
    t0 = time.time()
    for _ in range(n):
        RosterZ(inst, x, None, False, False).full_terms()
    secs = time.time() - t0
    print(f"  snelheidstest: {secs:.2f} s ({n} volledige berekeningen)")
    return secs


def first_vnd_start(inst, x, seed=0):
    """Eerste (volledige) VND met cache: files/vndstart_dpt_X_seedS_<code>.txt.
    De eerste VND hangt alleen af van het startrooster, de doelfunctie en de seed, niet
    van k_max of de VND-modus: ze wordt per combinatie één keer berekend."""
    key = ("".join(NAMES[s] for row in x for s in row) + "#" + repr(inst.coef) + "#"
           + repr(inst.const) + f"#seed{seed}")
    tag = hashlib.md5(key.encode()).hexdigest()[:8]
    path = os.path.join(FILES_DIR, f"vndstart_dpt_{inst.dept_name}_seed{seed}_{tag}.txt")
    if os.path.exists(path):
        with open(path) as f:
            lines = f.read().split("\n")
        if lines[0] == tag:
            y = [[NAMES.index(c) for c in ln] for ln in lines[2:2 + inst.n]]
            print(f"  eerste VND: rooster uit {os.path.basename(path)} ({lines[1]})")
            return y
    random.seed(seed)
    t0 = time.time()
    r = RosterZ(inst, prepare_start(inst, x), None, False, False)
    spoor2.vnd(r, None)
    secs = time.time() - t0
    y = [row[:] for row in r.x]
    print(f"  eerste VND: {secs:.1f} s, score = {r.objective():.6f} (bewaard)")
    os.makedirs(FILES_DIR, exist_ok=True)
    with open(path, "w") as f:
        f.write(tag + "\n" + f"berekend in {secs:.1f} s, score {r.objective():.6f}\n"
                + "\n".join("".join(NAMES[s] for s in row) for row in y) + "\n")
    return y


def run_vns(inst, tijd, seed=0, verbose=True, x=None):
    """VNS van spoor2.py met RosterZ, vertrekkend van rooster x (het herstelde rooster).
    De eerste VND komt uit de cache (first_vnd_start); tijd = seconden voor de
    VNS-iteraties alleen. Met SEARCH["werk"] (miljoen eenheden rekenwerk, --werk) geldt
    dat budget in plaats van de tijd."""
    settings = {**spoor2.VNS_SETTINGS, "time_limit": tijd, "seed": seed,
                "vnd_mode": SEARCH["vnd"], "full_every": SEARCH["full_every"],
                "k_max": SEARCH["k_max"]}
    t0 = time.time()
    x = first_vnd_start(inst, x, seed)
    werk = SEARCH.get("werk")
    r = vns(inst, x, floating=False, allow_transfer=False, verbose=verbose,
            roster_cls=RosterZ, first_vnd=False,
            work_limit=werk * 1e6 if werk else None, **settings)
    r.verify()
    return r, time.time() - t0


# ---------------------------------------------------------------------------
# Payoff-procedure
# ---------------------------------------------------------------------------
def payoff_path(dept):
    return os.path.join(FILES_DIR, f"payoff_dpt_{dept}.txt")


def read_payoff(dept, required=True):
    path = payoff_path(dept)
    if not os.path.exists(path):
        if not required:
            return None
        raise SystemExit(f"{path} ontbreekt: draai eerst --modus payoff voor dienst {dept}.")
    out = {}
    with open(path) as f:
        for ln in f:
            if "=" in ln and not ln.startswith("#"):
                k, v = ln.split("=", 1)
                out[k.strip()] = float(v.split("#")[0])
    missing = [k for k in PAYOFF_KEYS if k not in out]
    if missing:
        raise SystemExit(f"{path} is in het oude formaat (ontbreekt: {', '.join(missing)}): "
                         f"draai --modus payoff opnieuw voor dienst {dept}.")
    return {k: out[k] for k in PAYOFF_KEYS}


def payoff_instance(dept, cfg, herstel, seed=0):
    """Instance in de basisbezetting (zonder --fte), het herstelde rooster en de schaal
    per criterium (waarde in het herstelde rooster) voor de payoff-runs."""
    z = make_config(cfg, "haalbaar")
    inst = load_dienst(dept, z)
    x, t_fix = feasible_start(inst, herstel, seed)
    t = RosterZ(inst, x, None, False, False).crit()
    ref = {c: (abs(v) if abs(v) > 1e-9 else 1.0) for c, v in t.items()}
    return inst, z, x, t_fix, ref


def run_payoff_mode(inst, z, x, ref, modus, tijd, seed, t_fix=0.0):
    zm = replace(z, modus=modus, ref=ref)
    configure(inst, zm)
    print(f"\n=== Dienst {inst.dept_name}: {modus} (alleen {CRIT_NAMES[PAYOFF_MODES[modus]]}, "
          f"{budget_text(tijd)}) ===")
    r, secs = run_vns(inst, tijd, seed, x=x)
    t = r.raw()
    print("  " + "   ".join(f"{c} = {t[c]:.4f}" if c == "P" else f"{c} = {t[c]:.1f}"
                            for c in CRITERIA) + f"   T = {t['T']:.0f}   H4 = {t['H4']}")
    if t["T"] > 0 or t["H4"] > 0:
        print(f"  WAARSCHUWING: {modus} is niet haalbaar (T = {t['T']:.0f}, "
              f"H4 = {t['H4']}); de payoff-constanten zijn dan onbetrouwbaar.")
    write_kpis(inst.dept_name, kpi_row(r, f"payoff:{modus}", secs + t_fix))
    return t


def run_payoff(dept, cfg, tijd, seed=0, herstel=300, modes=None):
    """Eén run per criterium. Alle modi: schrijft de payoff-tabel
    (files/payoff_tabel_dpt_X.csv) en de constanten (files/payoff_dpt_X.txt)."""
    modes = modes or list(PAYOFF_MODES)
    inst, z, x, t_fix, ref = payoff_instance(dept, cfg, herstel, seed)
    res = {}
    for j, modus in enumerate(modes):
        res[modus] = run_payoff_mode(inst, z, x, ref, modus, tijd, seed, t_fix if j == 0 else 0.0)
    if len(modes) < len(PAYOFF_MODES):
        return None                         # één losse run: geen tabel, geen constanten
    os.makedirs(FILES_DIR, exist_ok=True)
    with open(os.path.join(FILES_DIR, f"payoff_tabel_dpt_{dept}.csv"), "w", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["run"] + list(CRITERIA) + ["T", "H4"])
        for m in modes:
            w.writerow([m] + [_fmt(res[m][c]) for c in CRITERIA] + [_fmt(res[m]["T"]), res[m]["H4"]])
    p, notes = {}, []
    for c in CRITERIA:
        vals = [res[m][c] for m in modes]
        p[f"{c}_min"], p[f"{c}_nad"] = min(vals), max(vals)
        if p[f"{c}_nad"] - p[f"{c}_min"] <= 1e-9:
            notes.append(f"{c}_nad <= {c}_min: noemer van {c} op 1 gezet")
            p[f"{c}_nad"] = p[f"{c}_min"] + 1
    with open(payoff_path(dept), "w") as f:
        f.write(f"# Payoff-constanten dienst {dept} ({tijd:.0f} s per run, seed {seed}, "
                f"c_H = {cfg['c_H']}, {time.strftime('%Y-%m-%d %H:%M')})\n")
        f.write("# X_min = beste, X_nad = slechtste waarde over de vijf payoff-runs.\n")
        f.write("# Nooit herberekenen tijdens een run; gelijk voor alle scenario's en "
                "gevoeligheidsanalyses.\n")
        for note in notes:
            f.write(f"# {note}\n")
        for k in PAYOFF_KEYS:
            f.write(f"{k} = {p[k]:.6f}\n")
    print_payoff_table(dept, res, p, modes)
    for note in notes:
        print("  MELDING: " + note)
    print(f"  -> {payoff_path(dept)}")
    return p


def print_payoff_table(dept, res, p, modes):
    print(f"\nPayoff-tabel dienst {dept} (rij = run die alleen dat criterium optimaliseert)")
    print("  " + f"{'run':<10}" + "".join(f"{c:>14}" for c in CRITERIA))
    for m in modes:
        print("  " + f"{m:<10}" + "".join(
            f"{res[m][c]:>14.4f}" if c == "P" else f"{res[m][c]:>14.1f}" for c in CRITERIA))
    for k, lab in (("min", "ideaal"), ("nad", "nadir")):
        print("  " + f"{lab:<10}" + "".join(
            f"{p[f'{c}_{k}']:>14.4f}" if c == "P" else f"{p[f'{c}_{k}']:>14.1f}" for c in CRITERIA))
    print("  " + f"{'sprong':<10}" + "".join(
        f"{p[f'{c}_nad'] - p[f'{c}_min']:>14.4f}" if c == "P"
        else f"{p[f'{c}_nad'] - p[f'{c}_min']:>14.1f}" for c in CRITERIA))


# ---------------------------------------------------------------------------
# KPI's
# ---------------------------------------------------------------------------
KPI_FIELDS = [
    "label", "dienst", "modus", "fte_aanpassing", "nurses", "eigen", "H_personen", "H_FTE",
    "F", "F_hat", "d_min", "d_max", "d_gem", "d_std",
    "Y", "Y_hat", "Y_pct_max",
    "P", "P_hat", "O_paren",
    "cyc_gem", "cyc_min", "cyc_aandeel_50",
    "loon_28d", "jaarkost_loon", "jaarkost_aanwerving", "jaarkost_totaal",
    "S_eigen_gem", "S_eigen_per_shift", "S_aanw_gem", "S_aanw_per_shift",
    "pen100_gewerkt", "pen100_onvermijdbaar", "pen100_vermijdbaar",
    "Z", "N_hat", "S_hat", "C_hat", "S", "C", "T", "H4_afwijking",
    "over_E", "over_L", "over_N", "over_T1", "over_T2",
    "harde_overtredingen", "haalbaar", "looptijd_s", "vnd", "k_max", "iteraties", "k_hoogste", "k_gebruik", "werk_M", "zoektijd_s", "werk_per_s", "seed",
]


def kpi_row(r, label, secs):
    I, z = r.I, r.I.z
    full = r.full_terms()
    own = [i for i in range(I.n) if r.own[i]]
    hires = [i for i in range(I.n) if not r.own[i]]
    for i in own:                       # d_i >= 0 moet gelden als i exact W_i werkt
        if r.work[i] == I.target[i]:
            assert full["dv"][i] >= -1e-9, f"{I.ids[i]}: d_i < 0, fout in R_i, u_i of W_i"
    d = [full["dv"][i] for i in own]
    t = r.raw()
    nz = r.normalized(t) or {}
    loon = full["C"]
    over = {s: sum(sum(r.cnt[0][day][s]) - I.req[s] for day in range(I.days)) for s in WORK}
    over_t = [sum(max(0, r.cnt[0][day][s][tp] - I.demand[0][day][s][tp])
                  for day in range(I.days) for s in WORK) for tp in (0, 1)]
    cyc = [sum(r.x[i][day] == I.cyclic[i][day] for day in range(I.days)) / I.days
           for i in range(I.n)]
    viol = len(check_roster(I, r.x))
    sw = lambda ids: sum(full["swork"][i] for i in ids)
    W = lambda ids: sum(I.target[i] for i in ids)
    srow = lambda ids: sum(r.pref_row[i] for i in ids)
    row = {
        "label": label, "dienst": I.dept_name, "modus": z.modus,
        "fte_aanpassing": getattr(I, "fte_note", ""),
        "nurses": I.n, "eigen": len(own), "H_personen": len(hires),
        "H_FTE": sum(I.employment[i] for i in hires),
        "F": t["F"], "F_hat": nz.get("F_hat"),
        "d_min": min(d), "d_max": max(d), "d_gem": statistics.mean(d),
        "d_std": statistics.pstdev(d),
        "Y": t["Y"], "Y_hat": nz.get("Y_hat"), "Y_pct_max": 100 * t["Y"] / (21 * I.n),
        "P": t["P"], "P_hat": nz.get("P_hat"), "O_paren": full["O_tot"],
        "cyc_gem": 100 * statistics.mean(cyc), "cyc_min": 100 * min(cyc),
        "cyc_aandeel_50": 100 * sum(c >= 0.5 for c in cyc) / I.n,
        "loon_28d": loon, "jaarkost_loon": loon * PERIODS_PER_YEAR,
        "jaarkost_aanwerving": z.c_H * z.H * PERIODS_PER_YEAR,
        "jaarkost_totaal": (loon + z.c_H * z.H) * PERIODS_PER_YEAR,
        "S_eigen_gem": srow(own) / len(own), "S_eigen_per_shift": sw(own) / W(own),
        "S_aanw_gem": srow(hires) / len(hires) if hires else None,
        "S_aanw_per_shift": sw(hires) / W(hires) if hires else None,
        "pen100_gewerkt": sum(full["w100"]), "pen100_onvermijdbaar": sum(r.u),
        "pen100_vermijdbaar": sum(max(0, full["w100"][i] - r.u[i]) for i in range(I.n)),
        "Z": nz.get("Z"), "N_hat": nz.get("N_hat"), "S_hat": nz.get("S_hat"),
        "C_hat": nz.get("C_hat"), "S": t["S"], "C": t["C"],
        "T": full["T"], "H4_afwijking": full["H4"],
        "over_E": over[E], "over_L": over[L], "over_N": over[N],
        "over_T1": over_t[0], "over_T2": over_t[1],
        "harde_overtredingen": viol,
        "haalbaar": full["T"] == 0 and full["H4"] == 0 and viol == 0,
        "looptijd_s": round(secs, 1),
        "vnd": SEARCH["vnd"], "k_max": SEARCH["k_max"],
        "iteraties": getattr(r, "iterations", None),
        "k_hoogste": max(getattr(r, "k_hist", {}) or {0: 0}),
        "k_gebruik": " ".join(f"{k}:{n}" for k, n in sorted(getattr(r, "k_hist", {}).items())),
        "werk_M": r.work_units / 1e6 if hasattr(r, "work_units") else None,
        "zoektijd_s": getattr(r, "search_secs", None),
        "werk_per_s": (r.work_units / r.search_secs if getattr(r, "search_secs", 0) else None),
        "seed": SEARCH.get("seed"),
    }
    return row


def kpi_path(dept):
    return os.path.join(FILES_DIR, f"kpi_dpt_{dept}.csv")


def write_kpis(dept, row, path=None):
    path = path or kpi_path(dept)
    os.makedirs(FILES_DIR, exist_ok=True)
    if os.path.exists(path):
        with open(path, newline="") as f:
            header = f.readline().strip().split(";")
        if header != KPI_FIELDS:            # oud formaat: niet mengen
            old = path.replace(".csv", f"_oud_{time.strftime('%Y%m%d_%H%M%S')}.csv")
            os.rename(path, old)
            print(f"  (oude KPI-csv in een ander formaat hernoemd naar {os.path.basename(old)})")
    new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=KPI_FIELDS, delimiter=";")
        if new:
            w.writeheader()
        w.writerow({k: _fmt(row.get(k)) for k in KPI_FIELDS})


def _fmt(v):
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:.6g}" if abs(v) < 1e6 else f"{v:.2f}"
    return v


def totals(rows, label):
    """Totaal van de vier diensten: ruwe termen en kosten opgeteld; genormaliseerde
    waarden hebben per dienst een andere schaal en worden niet opgeteld. Z_som is de som
    van de vier Z's: alleen ter informatie, niet om scenario's te vergelijken."""
    tot = {"label": label, "dienst": "+".join(r["dienst"] for r in rows), "modus": rows[0]["modus"],
           "fte_aanpassing": ",".join(r["fte_aanpassing"] for r in rows if r.get("fte_aanpassing"))}
    for k in ("nurses", "eigen", "H_personen", "H_FTE", "F", "Y", "O_paren", "loon_28d",
              "jaarkost_loon", "jaarkost_aanwerving", "jaarkost_totaal", "pen100_gewerkt",
              "pen100_onvermijdbaar", "pen100_vermijdbaar", "S", "C", "T", "H4_afwijking",
              "over_E", "over_L", "over_N", "over_T1", "over_T2", "harde_overtredingen",
              "looptijd_s"):
        tot[k] = sum(float(r[k]) for r in rows)
    if all(r.get("Z") not in (None, "") for r in rows):
        tot["Z"] = sum(float(r["Z"]) for r in rows)
    tot["Y_pct_max"] = 100 * tot["Y"] / (21 * tot["nurses"])
    tot["haalbaar"] = all(str(r["haalbaar"]) == "True" for r in rows)
    tot["d_min"] = min(float(r["d_min"]) for r in rows)
    tot["d_max"] = max(float(r["d_max"]) for r in rows)
    tot["cyc_min"] = min(float(r["cyc_min"]) for r in rows)
    n_all = tot["nurses"]
    for k in ("cyc_gem", "cyc_aandeel_50"):        # gewogen naar het aantal nurses
        tot[k] = sum(float(r[k]) * float(r["nurses"]) for r in rows) / n_all
    # gemiddelden gewogen naar het aantal eigen nurses
    n_own = sum(float(r["eigen"]) for r in rows)
    tot["d_gem"] = sum(float(r["d_gem"]) * float(r["eigen"]) for r in rows) / n_own
    tot["S_eigen_gem"] = sum(float(r["S_eigen_gem"]) * float(r["eigen"]) for r in rows) / n_own
    # d_std over alle eigen nurses samen (uit gemiddelde en variantie per dienst)
    ex2 = sum((float(r["d_std"]) ** 2 + float(r["d_gem"]) ** 2) * float(r["eigen"])
              for r in rows) / n_own
    tot["d_std"] = math.sqrt(max(0.0, ex2 - tot["d_gem"] ** 2))
    return tot


def read_kpis(dept, label):
    path = kpi_path(dept)
    if not os.path.exists(path):
        return None
    with open(path, newline="") as f:
        rows = [r for r in csv.DictReader(f, delimiter=";") if r["label"] == label]
    return rows[-1] if rows else None


SHOW = [("Z", "Z", ".4f"), ("N_hat", "N^", ".3f"), ("S_hat", "S^", ".3f"), ("F_hat", "F^", ".3f"),
        ("Y_hat", "Y^", ".3f"), ("P_hat", "P^", ".3f"), ("C_hat", "C^", ".3f"),
        ("T", "T (tekort, moet 0 zijn)", ".0f"), ("H4_afwijking", "afwijking W_i (moet 0 zijn)", ".0f"),
        ("harde_overtredingen", "overige harde regels (moet 0)", ".0f"),
        ("S", "S (ruw)", ".0f"),
        ("F", "F (ruw)", ".2f"), ("d_min", "d_i min", ".2f"), ("d_max", "d_i max", ".2f"),
        ("d_gem", "d_i gemiddelde", ".2f"), ("d_std", "d_i standaardafwijking", ".2f"),
        ("Y", "Y (ruw)", ".0f"), ("Y_pct_max", "Y in % van max", ".1f"),
        ("P", "P (ruw, 1 - O/som W)", ".4f"), ("O_paren", "O (paren zelfde shift)", ".0f"),
        ("cyc_gem", "gelijk aan spoor 1 (% dagen, gem.)", ".1f"),
        ("cyc_min", "gelijk aan spoor 1 (% dagen, min)", ".1f"),
        ("cyc_aandeel_50", "nurses >= 50% gelijk aan spoor 1", ".1f"),
        ("loon_28d", "loonkost per 28 dagen", ",.0f"), ("jaarkost_loon", "jaarkost loon", ",.0f"),
        ("jaarkost_aanwerving", "jaarkost aanwervingen", ",.0f"),
        ("jaarkost_totaal", "jaarkost totaal", ",.0f"),
        ("H_personen", "aanwervingen (personen)", ".0f"), ("H_FTE", "aanwervingen (FTE)", ".2f"),
        ("S_eigen_gem", "S per eigen nurse", ".1f"), ("S_eigen_per_shift", "score per gewerkte shift (eigen)", ".2f"),
        ("S_aanw_per_shift", "score per gewerkte shift (aanw.)", ".2f"),
        ("pen100_gewerkt", "gewerkte 100-dagen", ".0f"), ("pen100_onvermijdbaar", "  onvermijdbaar (som u_i)", ".0f"),
        ("pen100_vermijdbaar", "  vermijdbaar", ".0f"),
        ("over_E", "overbezetting E", ".0f"), ("over_L", "overbezetting L", ".0f"), ("over_N", "overbezetting N", ".0f"),
        ("over_T1", "overbezetting type 1", ".0f"), ("over_T2", "overbezetting type 2", ".0f"),
        ("looptijd_s", "looptijd (s)", ".0f"), ("iteraties", "iteraties (keer geschud)", ".0f")]


def print_table(title, columns):
    """columns = lijst (kolomkop, kpi-rij)."""
    w = 16
    print(f"\n{title}")
    print(f"  {'KPI':<36}" + "".join(f"{h:>{w}}" for h, _ in columns))
    for key, name, fm in SHOW:
        cells = []
        for _, row in columns:
            v = row.get(key)
            if v in (None, ""):
                cells.append(f"{'-':>{w}}")
            else:
                cells.append(f"{format(float(v), fm):>{w}}")
        print(f"  {name:<36}" + "".join(cells))
    for h, row in columns:
        if str(row.get("haalbaar")) != "True":
            print(f"  ONHAALBAAR: {h} (T = {row.get('T')}, afwijking W_i = {row.get('H4_afwijking')}, "
                  f"overige = {row.get('harde_overtredingen')})")


# ---------------------------------------------------------------------------
# Gewone run en haalbaarheidscheck
# ---------------------------------------------------------------------------
def make_config(cfg, modus, payoff=None):
    return ZConfig(modus=modus, c_H=cfg["c_H"], w_N=tuple(cfg["w_N"]), w_Z=tuple(cfg["w_Z"]),
                   w_T=cfg["w_T"], w_T_payoff=cfg["w_T_payoff"], eps_payoff=cfg["eps_payoff"],
                   check_every=cfg["check_every"], payoff=payoff)


def run_normal(dept, cfg, tijd, label, seed=0, fte=None, herstel=300):
    z = make_config(cfg, "normaal", read_payoff(dept))
    inst = load_dienst(dept, z, fte)
    if inst.fte_note:
        print(f"  scenario: {inst.fte_note}")
    start = RosterZ(inst, inst.cyclic, floating=False, allow_transfer=False)   # zonder herstel
    start_row = kpi_row(start, f"{label}:start", 0.0)
    write_kpis(dept, start_row)
    x, t_fix = feasible_start(inst, herstel, seed)
    fix_row = kpi_row(RosterZ(inst, x, None, False, False), f"{label}:herstel", t_fix)
    write_kpis(dept, fix_row)
    print(f"\n=== Dienst {dept}: normaal ({budget_text(tijd)}) ===")
    r, secs = run_vns(inst, tijd, seed, x=x)
    row = kpi_row(r, label, secs + t_fix)
    write_kpis(dept, row)
    spoor2.write_roster(r, os.path.join(RESULTS_DIR, f"spoor2_z_{label}_dpt_{dept}.txt"),
                        dept_names=[dept])
    print_table(f"Dienst {dept} - {label}",
                [("start (spoor 1)", start_row), ("na herstel", fix_row), ("na VNS", row)])
    return start_row, fix_row, row


def run_herstel(dept, cfg, tijd, label, seed=0, fte=None):
    """Alleen de herstelfase: is deze bezetting haalbaar (T = 0 en exact W_i)?"""
    payoff = read_payoff(dept, required=False)
    z = make_config(cfg, "normaal" if payoff else "haalbaar", payoff)
    inst = load_dienst(dept, z, fte)
    print(f"\n=== Dienst {dept}: haalbaarheidscheck (max {tijd:.0f} s)"
          f"{', scenario ' + inst.fte_note if inst.fte_note else ''} ===")
    x, secs = feasible_start(inst, tijd, seed)
    r = RosterZ(inst, x, None, False, False)
    row = kpi_row(r, f"{label}:herstel", secs)
    write_kpis(dept, row)
    if row["haalbaar"]:
        print(f"  HAALBAAR (overbezetting type 1 = {row['over_T1']}, type 2 = {row['over_T2']})")
    else:
        print(f"  NIET HAALBAAR (T = {row['T']}, afwijking W_i = {row['H4_afwijking']}, "
              f"overige = {row['harde_overtredingen']}). Niet gevonden binnen {tijd:.0f} s "
              f"bewijst niet dat het onmogelijk is.")
    return row


def report_totals(label, depts):
    cols = []
    for suffix, head in ((":start", "start (spoor 1)"), (":herstel", "na herstel"), ("", "na VNS")):
        rows = [read_kpis(d, label + suffix) for d in depts]
        if any(r is None for r in rows):
            print(f"(totaal niet gemaakt: geen run '{label}{suffix}' voor elke dienst)")
            return
        tot = totals(rows, label + suffix)
        write_kpis(None, tot, os.path.join(FILES_DIR, "kpi_totaal.csv"))
        cols.append((head, tot))
    print_table(f"Vier diensten samen - {label} (Z = som van de vier Z's, alleen ter info)", cols)


def main():
    ap = argparse.ArgumentParser(description="Spoor 2: VNS met doelfunctie Z, per dienst")
    ap.add_argument("--modus", default="normaal",
                    choices=("payoff",) + tuple(PAYOFF_MODES) + ("normaal", "herstel", "totaal"))
    ap.add_argument("--dept", default=DEPT_NAMES)
    ap.add_argument("--tijd", type=float, help="seconden per VNS-run (standaard: config)")
    ap.add_argument("--herstel", type=float, default=300,
                    help="maximale tijd van de herstelfase in seconden (standaard 300)")
    ap.add_argument("--config", default=CONFIG_FILE)
    ap.add_argument("--label", default=None, help="naam van de run in de csv")
    ap.add_argument("--fte", default=None,
                    help="andere FTE voor aanwervingen, bv. NEWA03=0.5,NEWA07=0 (0 = niet aanwerven)")
    ap.add_argument("--cH", type=float, help="gevoeligheid c_H")
    ap.add_argument("--w_fair", type=float, help="gewicht van F binnen N")
    ap.add_argument("--w_kost", type=float, help="gewicht van C in Z")
    ap.add_argument("--w_patient", type=float, help="gewicht van P (continuïteit) in Z")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--vnd", choices=("gericht", "volledig"),
                    help="VND na het schudden (standaard: config, anders gericht)")
    ap.add_argument("--kmax", type=int, help="maximale schudsterkte k (standaard: config, anders 10)")
    ap.add_argument("--werk", type=float,
                    help="budget per VNS-run in miljoen eenheden rekenwerk (vervangt --tijd)")
    ap.add_argument("--full_every", type=int,
                    help="gerichte VND: om de zoveel iteraties een volledige VND (standaard 50)")
    args = ap.parse_args()

    cfg = load_config(args.config)
    if args.cH is not None:
        cfg["c_H"] = args.cH
    if args.w_fair is not None:
        cfg["w_N"] = reweight(cfg["w_N"], 1, args.w_fair)
    if args.w_kost is not None:
        cfg["w_Z"] = reweight(cfg["w_Z"], 2, args.w_kost)
    if args.w_patient is not None:
        cfg["w_Z"] = reweight(cfg["w_Z"], 1, args.w_patient)
    tijd = args.tijd if args.tijd is not None else cfg["tijd"]
    seed = args.seed if args.seed is not None else cfg["seed"]
    SEARCH["vnd"] = args.vnd or cfg.get("vnd", SEARCH["vnd"])
    SEARCH["k_max"] = args.kmax or cfg.get("k_max", SEARCH["k_max"])
    SEARCH["full_every"] = args.full_every or cfg.get("full_every", SEARCH["full_every"])
    SEARCH["seed"] = seed
    SEARCH["werk"] = args.werk or cfg.get("werk")
    print(f"Zoeken: {SEARCH['vnd']} VND, k_max = {SEARCH['k_max']}, {budget_text(tijd)}"
          + (f", volledige VND om de {SEARCH['full_every']} iteraties"
             if SEARCH["vnd"] == "gericht" else ""))
    depts = args.dept.upper()
    label = args.label or args.modus
    fte = parse_fte(args.fte)
    if fte and len(depts) > 1:
        raise SystemExit("--fte kan alleen met één dienst tegelijk (--dept A, B, C of D)")

    if args.modus == "payoff" or args.modus in PAYOFF_MODES:
        if fte:
            raise SystemExit("payoff-runs gebeuren altijd met de bezetting uit spoor 1 (zonder --fte)")
        modes = None if args.modus == "payoff" else [args.modus]
        for d in depts:
            run_payoff(d, cfg, tijd, seed, args.herstel, modes)
    elif args.modus == "normaal":
        print(f"Parameters: c_H = {cfg['c_H']}, w_N = {tuple(round(w, 4) for w in cfg['w_N'])}, "
              f"w_Z = {tuple(round(w, 4) for w in cfg['w_Z'])}, w_T = {cfg['w_T']}, seed = {seed}")
        for d in depts:
            run_normal(d, cfg, tijd, label, seed, fte, args.herstel)
        if len(depts) > 1:
            report_totals(label, depts)
    elif args.modus == "herstel":
        for d in depts:
            run_herstel(d, cfg, tijd, label, seed, fte)
    else:
        report_totals(label, depts)


if __name__ == "__main__":
    main()
