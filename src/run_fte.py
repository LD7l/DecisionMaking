"""
Haalbaarheidstest: kunnen aanwervingen uit spoor 1 omlaag nu het rooster flexibel is?

De overbezetting per type (shiften per 28 dagen) staat vast zodra de bezetting vastligt:
elke nurse werkt exact 20 x FTE. Ze zegt dus hoeveel capaciteit er hoogstens weg kan.
Of het rooster dan nog rond komt (dekking per dag en shift, contractregels), beslist de
herstelfase. Dit script test dat voor één dienst, in twee rondes:

  ronde 1: per type een ladder van reducties (5 shiften = 0,25 FTE per stap), parallel;
  ronde 2: de grootste haalbare reducties van type 1 en type 2 samen (alleen als beide er zijn).

Bij een reductie van r shiften schrapt het script liefst volledige aanwervingen (FTE 0 =
niet aanwerven) en raakt het zo weinig mogelijk personen aan.

Gebruik (vanuit de projectmap, één dienst per laptop):
    python -u -X utf8 src/run_fte.py --dept C
    python -u -X utf8 src/run_fte.py --dept A --parallel 4
    python -u -X utf8 src/run_fte.py --dept A --plan          # alleen tonen wat het zou testen

Labels in files/kpi_euro_dpt_X.csv: <dienst>_T1_min10:herstel enz. Logs: logs/fte_<label>.txt.
Een scenario dat al in de csv staat, wordt niet opnieuw gedraaid (na een onderbreking start
je gewoon hetzelfde commando opnieuw).
"""
import argparse
import itertools
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
SCRIPT = os.path.join(HERE, "spoor2euro.py")
LOG_DIR = os.path.join(ROOT, "logs")
SHIFTS_PER_STEP = 5            # 0,25 FTE = 5 shiften per 28 dagen

# overbezetting na herstel/VNS uit de sensitiviteit (bezetting houd1), als de csv ze niet heeft
KNOWN_MARGIN = {"A": (27, 29), "B": (12, 20), "C": (12, 16), "D": (12, 27)}


# ---------------------------------------------------------------------------
# Plannen (zonder data, testbaar)
# ---------------------------------------------------------------------------

def allocate(hires, r):
    """hires: [(id, fte)] van één type; r: te schrappen shiften (veelvoud van 5).
    Geeft {id: nieuwe fte} of None. Liefst hele aanwervingen weg, zo weinig mogelijk personen."""
    best = None
    n = len(hires)
    for mask in range(1 << n):
        zero = [hires[i] for i in range(n) if mask >> i & 1]
        s = sum(round(20 * f) for _, f in zero)
        if s > r:
            continue
        rem = r - s
        rest = [h for i, h in enumerate(hires) if not mask >> i & 1]
        shave = None
        if rem:
            fits = [h for h in rest if round(20 * h[1]) > rem]
            if not fits:
                continue
            shave = max(fits, key=lambda h: (h[1], h[0]))
        touched = len(zero) + (1 if shave else 0)
        key = (touched, -s)
        if best is None or key < best[0]:
            out = {nid: 0.0 for nid, _ in zero}
            if shave:
                out[shave[0]] = shave[1] - rem / 20
            best = (key, out)
    return best[1] if best else None


def ladder(hires, margin):
    """Reducties r (hoogste eerst) die in de marge passen en die de aanwervingen kunnen dragen."""
    cap = sum(round(20 * f) for _, f in hires)
    top = min(margin // SHIFTS_PER_STEP * SHIFTS_PER_STEP, cap)
    return list(range(top, 0, -SHIFTS_PER_STEP))


def fte_arg(*allocs):
    merged = {}
    for a in allocs:
        merged.update(a)
    return ",".join(f"{k}={v:g}" for k, v in sorted(merged.items()))


# ---------------------------------------------------------------------------
# Draaien
# ---------------------------------------------------------------------------

def load_hires(dept, config):
    sys.path.insert(0, HERE)
    import spoor2euro as s2e
    cfg = s2e.load_config(config)
    inst = s2e.load_dienst(dept, s2e.make_config(cfg))
    hires = {1: [], 2: []}
    for i in range(inst.n):
        if inst.hire[i]:
            hires[inst.typ[i] + 1].append((inst.ids[i], inst.employment[i]))
    return s2e, hires


def margins(s2e, dept, label):
    row = s2e.read_kpis(dept, label)
    if row is not None:
        return int(float(row["over_T1"])), int(float(row["over_T2"])), f"run '{label}'"
    return (*KNOWN_MARGIN[dept], "sensitiviteitsruns (label niet gevonden in de csv)")


def herstel(s2e, dept, config, tag, fte):
    """Draait de herstelfase voor één scenario (of leest het resultaat uit de csv)."""
    row = s2e.read_kpis(dept, f"{tag}:herstel")
    if row is None:
        os.makedirs(LOG_DIR, exist_ok=True)
        cmd = [sys.executable, "-u", "-X", "utf8", SCRIPT, "--modus", "herstel", "--dept", dept,
               "--config", config, "--fte", fte, "--label", tag]
        with open(os.path.join(LOG_DIR, f"fte_{tag}.txt"), "w", encoding="utf-8") as log:
            subprocess.run(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
        row = s2e.read_kpis(dept, f"{tag}:herstel")
    ok = row is not None and str(row.get("haalbaar")) == "True"
    print(f"  {tag:<24} {fte:<40} {'HAALBAAR' if ok else 'NIET HAALBAAR'}", flush=True)
    return ok


def run_batch(s2e, dept, config, jobs, parallel):
    with ThreadPoolExecutor(max_workers=parallel) as pool:
        futs = {tag: pool.submit(herstel, s2e, dept, config, tag, fte) for tag, fte in jobs}
        return {tag: f.result() for tag, f in futs.items()}


def main():
    ap = argparse.ArgumentParser(description="Haalbaarheidstest voor minder aanwervingen")
    ap.add_argument("--dept", required=True)
    ap.add_argument("--label", default="Y6_s1", help="basisrun waaruit de marge komt")
    ap.add_argument("--config", default=None, help="standaard configs/config_Y6.json")
    ap.add_argument("--parallel", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument("--plan", action="store_true", help="alleen het plan tonen, niets draaien")
    args = ap.parse_args()
    dept = args.dept.upper()
    config = args.config or os.path.join(ROOT, "configs", "config_Y6.json")
    if not os.path.exists(config):
        config = os.path.join(ROOT, "config_euro.json")
        print(f"  (configs/config_Y6.json niet gevonden: ik gebruik config_euro.json)")

    s2e, hires = load_hires(dept, config)
    m1, m2, src = margins(s2e, dept, args.label)
    marg = {1: m1, 2: m2}
    print(f"\nDienst {dept}: overbezetting type 1 = {m1}, type 2 = {m2} shiften/28 d (uit {src})")
    for t in (1, 2):
        txt = ", ".join(f"{i} {f:g}" for i, f in hires[t]) or "geen"
        print(f"  aanwervingen type {t}: {txt}")

    plan = {}
    for t in (1, 2):
        plan[t] = []
        for r in ladder(hires[t], marg[t]):
            a = allocate(hires[t], r)
            if a is not None:
                plan[t].append((r, a, f"{dept}_T{t}_min{r}"))
    jobs = [(tag, fte_arg(a)) for t in (1, 2) for r, a, tag in plan[t]]
    if not jobs:
        print("\n  Geen enkele aanwerving past in de marge: niets te testen, de bezetting blijft.")
        return
    print(f"\nRonde 1: {len(jobs)} scenario's, {args.parallel} tegelijk (max. 'herstel' s per stuk)")
    if args.plan:
        for tag, fte in jobs:
            print(f"  {tag:<24} --fte {fte}")
        return
    ok = run_batch(s2e, dept, config, jobs, args.parallel)

    best = {}
    for t in (1, 2):
        good = [(r, a) for r, a, tag in plan[t] if ok[tag]]
        best[t] = good                        # hoogste reductie eerst
        if plan[t]:
            print(f"  type {t}: hoogste haalbare reductie = "
                  f"{good[0][0] if good else 0} shiften ({(good[0][0] if good else 0) / 20:g} FTE)")

    final = None
    if best[1] and best[2]:
        combos = sorted(itertools.product(best[1], best[2]),
                        key=lambda c: -(c[0][0] + c[1][0]))
        print(f"\nRonde 2: beide types samen ({len(combos)} combinaties, grootste eerst)")
        for i in range(0, len(combos), args.parallel):
            batch = [(f"{dept}_T1min{c1[0]}_T2min{c2[0]}", fte_arg(c1[1], c2[1]))
                     for c1, c2 in combos[i:i + args.parallel]]
            res = run_batch(s2e, dept, config, batch, args.parallel)
            hit = [(tag, fte) for tag, fte in batch if res[tag]]
            if hit:
                final = hit[0]
                break
        if final is None:
            print("  geen enkele combinatie haalbaar: kies het beste type alleen")
    if final is None:
        single = [(r, a, t) for t in (1, 2) for r, a in best[t][:1]]
        if single:
            r, a, t = max(single, key=lambda s: s[0])
            final = (f"{dept}_T{t}_min{r}", fte_arg(a))

    if final is None:
        print("\nGeen enkel scenario haalbaar: de aanwervingen uit spoor 1 blijven zoals ze zijn.")
        return
    tag, fte = final
    cfg_rel = os.path.relpath(config, ROOT)
    print(f"\nBeste haalbare scenario: {tag}  (--fte {fte})")
    print("Volgende stap, de volledige run (zelfde seed en prijzen als de basisrun) en de vergelijking:")
    print(f"  python -u -X utf8 src/spoor2euro.py --dept {dept} --config {cfg_rel} "
          f"--fte {fte} --label {tag}_Y6 > logs/fte_{tag}_Y6.txt")
    print(f"  python -u -X utf8 src/spoor2euro.py --modus vergelijk --dept {dept} "
          f"--label {args.label},{tag}_Y6")
    print("Let op: 'niet haalbaar' na de max. hersteltijd bewijst niet dat het onmogelijk is.")


if __name__ == "__main__":
    main()