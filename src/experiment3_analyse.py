"""
Experiment 3 - analyse: de run length bepalen en de keuze van k_max controleren.

Leest de logs van experiment3.py (logs/experiment3/E3_k<k>_seed<s>.log) en maakt:
  - op het scherm en in logs/experiment3/E3_samenvatting.txt: tabellen + conclusie;
  - logs/experiment3/E3_verloop.csv: de score bij elk budget (0..100M, per 1M), per run en
    gemiddeld per k_max (handig voor een eigen grafiek in Excel);
  - logs/experiment3/E3_verloop.png: de grafiek (alleen als matplotlib geïnstalleerd is).

Gebruik (in de projectmap):
    python src/experiment3_analyse.py
    python src/experiment3_analyse.py --drempel 0.5 --venster 10 --kies 3

Je kan dit ook tussendoor draaien: onvolledige runs worden dan gewoon overgeslagen.

Definities
  score(b)      beste payoffS-score (S/S_ref + kleine tiebreakers) na b miljoen eenheden
                rekenwerk. Komt uit de regels 'beste = ...' in de log: de score verandert
                alleen als de VNS een beter rooster vindt. b = 0 is de start van de VNS
                (het rooster na de eerste VND, uit de cache).
  totale winst  score(0) - score(100)
  winst(b)      score(b) - score(b + venster): wat 'venster' M extra rekenwerk nog oplevert
  run length    het kleinste budget b vanaf waar winst(b) < drempel % van de totale winst,
                voor b ÉN voor elk groter budget ('blijvend'). Ter info toont het script ook
                de eerste b waar het één keer lukt ('eerste keer'): die kan te vroeg vallen
                als de zoektocht even op een plateau zit en daarna toch nog verbetert.
                Beslist op de gemiddelde curve over de seeds (zoals de figuur van E2c).
  vergelijking  zoals de beslisregel van E2c: per seed het verschil met de beste k_max;
                gelijkwaardig als het gemiddelde verschil <= de standaardafwijking ervan.
"""

import argparse
import csv
import glob
import math
import os
import re
import statistics

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LOG_DIR = os.path.join(ROOT, "logs", "experiment3")
MAX_M = 100                                     # budget per run (miljoen eenheden)

# Regels zoals spoor2.vns() en spoor2_z.run_payoff_mode() ze schrijven
STAMP = r"^\s*[\d.]+s\s+([\d.]+)M\s+"           # bv. ' 285.6s   12.34M  '
RE_START = re.compile(STAMP + r"(?:na eerste VND|start \(eerste VND uit cache\)) = (\S+)")
RE_BEST = re.compile(STAMP + r"beste = (\S+)")
RE_FINAL_VND = re.compile(r"volledige VND op het einde: (\S+) -> (\S+)")
RE_END = re.compile(r"einde: (\d+) iteraties.*beste = (\S+)")
RE_SPEED = re.compile(r"zoekfase: ([\d.]+)M rekenwerk in (\d+) s")
RE_KUSE = re.compile(r"k gebruikt: (.*?); hoogste k = (\d+)")
RE_S = re.compile(r"^\s*S = ([-\d.]+)\s+F = ")
RE_FEAS = re.compile(r"WAARSCHUWING: payoff\w+ is niet haalbaar")
RE_NAME = re.compile(r"E3_k(\d+)_seed(\d+)\.log$")


# ---------------------------------------------------------------------------
# Logs inlezen
# ---------------------------------------------------------------------------
def read_log(path):
    run = {"path": path, "points": [], "complete": False, "iterations": None,
           "S": None, "final_vnd": None, "k_use": "", "speed": None, "feasible": True}
    with open(path, encoding="utf-8", errors="replace") as f:
        for ln in f:
            if ln.startswith("#"):
                continue
            m = RE_START.match(ln) or RE_BEST.match(ln)
            if m:
                run["points"].append((float(m.group(1)), float(m.group(2))))
                continue
            if (m := RE_FINAL_VND.search(ln)):
                run["final_vnd"] = (float(m.group(1)), float(m.group(2)))
            elif (m := RE_END.search(ln)):
                run["complete"], run["iterations"] = True, int(m.group(1))
                run["score_end"] = float(m.group(2))
            elif (m := RE_SPEED.search(ln)):
                work, secs = float(m.group(1)), int(m.group(2))
                run["speed"] = 1000 * work / max(secs, 1)          # k eenheden per seconde
                run["minutes"] = secs / 60
            elif (m := RE_KUSE.search(ln)):
                run["k_use"] = m.group(1)
            elif (m := RE_S.match(ln)):
                run["S"] = float(m.group(1))
            elif RE_FEAS.search(ln):
                run["feasible"] = False
    run["points"].sort()
    return run


def score_at(points, b):
    """Beste score na b M rekenwerk = de laatste verbetering die vóór of op b viel."""
    best = None
    for work, score in points:
        if work <= b + 1e-9:
            best = score
        else:
            break
    return best


def curve_of(points):
    return [score_at(points, b) for b in range(MAX_M + 1)]


def load_runs():
    runs = {}
    for path in sorted(glob.glob(os.path.join(LOG_DIR, "E3_k*_seed*.log"))):
        m = RE_NAME.search(os.path.basename(path))
        if not m:                                   # bv. ..._onvolledig_....log
            continue
        k, s = int(m.group(1)), int(m.group(2))
        run = read_log(path)
        run["k"], run["seed"] = k, s
        if run["complete"] and run["points"]:
            run["curve"] = curve_of(run["points"])
        runs[(k, s)] = run
    return runs


# ---------------------------------------------------------------------------
# Rekenwerk
# ---------------------------------------------------------------------------
def gain_table(curve, venster):
    """Per budget b: (b, score(b), winst over de volgende 'venster' M, die winst in %)."""
    total = curve[0] - curve[MAX_M]
    rows = []
    for b in range(0, MAX_M - venster + 1):
        gain = curve[b] - curve[b + venster]
        rows.append((b, curve[b], gain, 100 * gain / total if total > 0 else 0.0))
    return total, rows


def run_length(curve, drempel, venster):
    """(eerste keer, blijvend). None = niet gehaald binnen 100M."""
    _, rows = gain_table(curve, venster)
    ok = [pct < drempel for *_, pct in rows]
    first = next((rows[i][0] for i in range(len(rows)) if ok[i]), None)
    lasting = None
    for i in range(len(rows) - 1, -1, -1):          # van achter naar voor zolang het lukt
        if not ok[i]:
            break
        lasting = rows[i][0]
    return first, lasting


def paired(values, ks, label, fmt):
    """values[k][seed]. Beslisregel E2c, gepaard per seed. Geeft (tekstregels, gelijkwaardig)."""
    seeds = sorted(set.intersection(*(set(values[k]) for k in ks)))
    if len(seeds) < 2:
        return [f"  {label}: te weinig seeds met alle k_max'en ({len(seeds)})"], None
    means = {k: statistics.mean(values[k][s] for s in seeds) for k in ks}
    best = min(ks, key=lambda k: means[k])
    lines = [f"  {label} (seeds {', '.join(map(str, seeds))}; beste gemiddelde: k_max = {best})",
             "    k_max " + "".join(f"{'seed ' + str(s):>12}" for s in seeds)
             + f"{'gemiddeld':>12}{'verschil':>11}{'sd':>9}  gelijkwaardig?"]
    equiv = {}
    for k in ks:
        diffs = [values[k][s] - values[best][s] for s in seeds]
        md, sd = statistics.mean(diffs), statistics.stdev(diffs)
        equiv[k] = k == best or md <= sd
        tail = ("   (beste)" if k == best else
                f"{md:>+11{fmt}}{sd:>9{fmt}}  {'ja' if equiv[k] else 'nee'}")
        lines.append(f"    {k:>5} " + "".join(f"{values[k][s]:>12{fmt}}" for s in seeds)
                     + f"{means[k]:>12{fmt}}" + tail)
    return lines, equiv


def choose(equiv, preferred):
    """Beslisregel E2c stap 3: de voorkeurs-k_max als die gelijkwaardig is, anders de
    kleinste gelijkwaardige."""
    if equiv is None:
        return None
    if equiv.get(preferred):
        return preferred
    return min(k for k, e in equiv.items() if e)


def round_up(b, step=5):
    return int(math.ceil(b / step) * step)


# ---------------------------------------------------------------------------
# Uitvoer
# ---------------------------------------------------------------------------
def write_csv(path, runs, avg, ks):
    keys = [key for key in sorted(runs) if "curve" in runs[key]]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["budget_M"] + [f"k{k}_seed{s}" for k, s in keys]
                   + [f"k{k}_gemiddeld" for k in ks])
        for b in range(MAX_M + 1):
            w.writerow([b] + [f"{runs[key]['curve'][b]:.6f}".replace(".", ",") for key in keys]
                       + [f"{avg[k][b]:.6f}".replace(".", ",") for k in ks])


def make_figure(path, runs, avg, ks, rl, chosen, drempel, venster):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return "matplotlib niet geïnstalleerd: geen figuur (de csv kan je in Excel plotten)"
    colors = {1: "#257de0", 3: "#f47230"}           # zelfde kleuren als de figuur van E2c
    extra = ["#00b894", "#f2a600", "#ee7fac"]
    for k in ks:
        if k not in colors:
            colors[k] = extra.pop(0)
    ink, ink2, grid = "#1f1f1f", "#6b6b6b", "#e6e6e6"
    x0 = 15                                        # zoals de figuur van E2c
    xs = list(range(x0, MAX_M + 1))
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(9, 7.5), sharex=True,
                                   gridspec_kw={"height_ratios": [3, 2]})
    for k in ks:
        for (kk, s), run in sorted(runs.items()):
            if kk == k and "curve" in run:
                ax1.plot(xs, run["curve"][x0:], color=colors[k], lw=1, alpha=0.3)
        ax1.plot(xs, avg[k][x0:], color=colors[k], lw=2,
                 label=f"k_max = {k}: gemiddelde, {avg[k][MAX_M]:.4f} op {MAX_M}M")
        total, rows = gain_table(avg[k], venster)
        ax2.plot([b for b, *_ in rows if b >= x0], [p for b, *_, p in rows if b >= x0],
                 color=colors[k], lw=2, label=f"k_max = {k}")
    ax2.axhline(drempel, color=ink2, lw=1, ls="--")
    ax2.annotate(f"drempel {drempel}%", (MAX_M - venster, drempel), xytext=(-4, 4),
                 textcoords="offset points", ha="right", color=ink2, fontsize=9)
    if rl is not None:
        for ax in (ax1, ax2):
            ax.axvline(rl, color=ink2, lw=1, ls=":")
        ax1.annotate(f"run length k_max = {chosen}: {rl}M", (rl, 1), xycoords=("data", "axes fraction"),
                     xytext=(-4, -12), textcoords="offset points", ha="right", color=ink, fontsize=9)
    ax1.set_ylabel("score payoffS (lager is beter)", color=ink)
    ax1.set_title(f"Experiment 3: verloop over het rekenwerk (dunne lijnen = per seed, vanaf {x0}M)",
                  color=ink, fontsize=11, loc="left")
    ax2.set_ylabel(f"winst volgende {venster}M\n(% van totale winst)", color=ink)
    ax2.set_xlabel("rekenwerk (miljoen eenheden)", color=ink)
    ax2.set_ylim(0, max(10 * drempel, 2))
    for ax in (ax1, ax2):
        ax.grid(True, color=grid, lw=0.8)
        ax.set_axisbelow(True)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color(grid)
        ax.tick_params(colors=ink2)
        ax.legend(frameon=False, fontsize=9, loc="upper right")
    ax1.set_xlim(x0, MAX_M)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return f"figuur: {os.path.relpath(path, ROOT)}"


def main():
    ap = argparse.ArgumentParser(description="Experiment 3: run length en k_max")
    ap.add_argument("--drempel", type=float, default=0.5,
                    help="max. winst (in %% van de totale winst) die 'venster' M extra nog mag "
                         "opleveren (standaard 0.5)")
    ap.add_argument("--venster", type=int, default=10, help="extra budget in M (standaard 10)")
    ap.add_argument("--kies", type=int, default=3,
                    help="k_max met voorrang als ze gelijkwaardig is (standaard 3, zoals E2c)")
    args = ap.parse_args()

    runs = load_runs()
    if not runs:
        raise SystemExit(f"Geen logs gevonden in {LOG_DIR}. Draai eerst experiment3.py.")
    out = []
    p = out.append

    # --- 1. overzicht per run ------------------------------------------------
    p("EXPERIMENT 3 - run length en controle k_max")
    p(f"Regel: run length = kleinste budget b waarna {args.venster}M extra (blijvend) minder dan "
      f"{args.drempel}% van de totale winst (0M -> {MAX_M}M) oplevert.\n")
    p("1. Per run (score = payoffS, lager is beter; S = ruwe voorkeur na de slot-VND)")
    p(f"  {'run':<12}{'0M':>9}{'25M':>9}{'50M':>9}{'75M':>9}{'100M':>9}{'winst':>8}"
      f"{'laatste 10M':>13}{'S':>9}{'iter.':>7}{'k/s':>6}{'min':>6}  k-gebruik")
    for (k, s), run in sorted(runs.items()):
        name = f"k{k} seed {s}"
        if "curve" not in run:
            last = run["points"][-1][0] if run["points"] else 0
            p(f"  {name:<12}ONVOLLEDIG (nog bezig of afgebroken, laatste verbetering bij {last:.1f}M)")
            continue
        c = run["curve"]
        total = c[0] - c[MAX_M]
        last10 = 100 * (c[MAX_M - 10] - c[MAX_M]) / total if total > 0 else 0
        p(f"  {name:<12}" + "".join(f"{c[b]:>9.4f}" for b in (0, 25, 50, 75, 100))
          + f"{total:>8.4f}{last10:>12.2f}%"
          + (f"{run['S']:>9.0f}" if run["S"] is not None else f"{'-':>9}")
          + f"{run['iterations']:>7}"
          + (f"{run['speed']:>6.0f}{run['minutes']:>6.0f}" if run["speed"] else f"{'-':>6}{'-':>6}")
          + f"  {run['k_use']}" + ("" if run["feasible"] else "  NIET HAALBAAR"))

    ks = sorted({k for (k, _), run in runs.items() if "curve" in run})
    if not ks:
        p("\nNog geen enkele run is af.")
        print("\n".join(out))
        return
    curves = {k: {s: run["curve"] for (kk, s), run in runs.items() if kk == k and "curve" in run}
              for k in ks}
    avg = {k: [statistics.mean(curves[k][s][b] for s in curves[k]) for b in range(MAX_M + 1)]
           for k in ks}

    # --- 2. verloop van de gemiddelde curve -----------------------------------
    p(f"\n2. Gemiddelde curve per k_max: winst van de volgende {args.venster}M "
      f"(in % van de totale winst)")
    p("  budget " + "".join(f"{'k' + str(k) + ' score':>13}{'k' + str(k) + ' winst%':>12}" for k in ks))
    tables = {k: gain_table(avg[k], args.venster)[1] for k in ks}
    for b in range(0, MAX_M - args.venster + 1, 5):
        cells = ""
        for k in ks:
            _, sc, _, pct = tables[k][b]
            cells += f"{sc:>13.4f}{pct:>11.2f}{'*' if pct < args.drempel else ' '}"
        p(f"  {b:>5}M" + cells)
    p(f"  (* = onder de drempel van {args.drempel}%; seeds per k_max: "
      + ", ".join(f"k{k}: {len(curves[k])}" for k in ks) + ")")

    # --- 3. run length --------------------------------------------------------
    p("\n3. Run length")
    rl = {}
    for k in ks:
        first, lasting = run_length(avg[k], args.drempel, args.venster)
        rl[k] = lasting
        per_seed = []
        for s, c in sorted(curves[k].items()):
            _, ls = run_length(c, args.drempel, args.venster)
            per_seed.append(f"seed {s}: {ls}M" if ls is not None else f"seed {s}: >{MAX_M - args.venster}M")
        ratios = [runs[(k, s)]["S"] / runs[(k, s)]["score_end"] for s in curves[k]
                  if runs[(k, s)].get("S") and runs[(k, s)].get("score_end")]
        total_k = avg[k][0] - avg[k][MAX_M]
        if ratios:
            r = statistics.mean(ratios)
            p(f"  k_max = {k}: totale winst {total_k:.4f} score (≈ {total_k * r:,.0f} punten S); "
              f"de drempel {args.drempel}% = {total_k * args.drempel / 100:.5f} score "
              f"(≈ {total_k * args.drempel / 100 * r:,.0f} punten S) per {args.venster}M")
        if lasting is None:
            p(f"  k_max = {k}: NIET GEHAALD binnen {MAX_M}M: ook de laatste {args.venster}M "
              f"levert nog >= {args.drempel}% op. 100M is te kort om de run length te bepalen.")
        else:
            p(f"  k_max = {k}: blijvend vanaf {lasting}M (afgerond: {round_up(lasting)}M); "
              f"eerste keer bij {first}M.  Per seed (blijvend): {'; '.join(per_seed)}")

    # --- 4. houdt de keuze van k_max stand? -----------------------------------
    p(f"\n4. Houdt de keuze stand? (beslisregel E2c, voorrang voor k_max = {args.kies})")
    seeds_all = {k: set(curves[k]) for k in ks}
    chosen = None
    if len(ks) < 2:
        p(f"  Alleen k_max = {ks[0]} afgewerkt: geen vergelijking tussen k_max-waarden.")
    else:
        S_vals = {k: {s: runs[(k, s)]["S"] for s in seeds_all[k] if runs[(k, s)]["S"] is not None}
                  for k in ks}
        lines, eq100 = paired(S_vals, ks, f"ruwe voorkeur S na {MAX_M}M (+ slot-VND)", ".0f")
        out.extend(lines)
        chosen = choose(eq100, args.kies)
        budget = rl.get(chosen) if chosen is not None else None
        if budget is not None:
            budget = round_up(budget)
            sc_vals = {k: {s: curves[k][s][budget] for s in seeds_all[k]} for k in ks}
            lines, eqb = paired(sc_vals, ks, f"score payoffS op de run length ({budget}M)", ".4f")
            out.extend(lines)
            chosen_b = choose(eqb, args.kies)
            if chosen_b != chosen:
                p(f"  LET OP: op {budget}M kiest de regel k_max = {chosen_b}, op {MAX_M}M "
                  f"k_max = {chosen}. Bespreek dit in de groep.")
    # --- 5. conclusie ---------------------------------------------------------
    p("\n5. Conclusie")
    pick = chosen if chosen is not None else args.kies
    if pick not in rl:
        p(f"  Nog geen afgewerkte runs voor k_max = {pick}.")
    elif rl[pick] is None:
        p(f"  k_max = {pick}; run length NIET bepaald: 100M is niet genoeg (zie 3).")
    else:
        p(f"  k_max = {pick}; run length = {round_up(rl[pick])}M rekenwerk per run "
          f"(blijvend onder {args.drempel}% per {args.venster}M vanaf {rl[pick]}M).")
        speeds = [run["speed"] for run in runs.values() if run.get("speed")]
        if speeds:
            sp = statistics.median(speeds)
            p(f"  Ter info: bij de gemeten snelheid (mediaan {sp:.0f}k eenheden/s) is dat "
              f"±{1000 * round_up(rl[pick]) / sp / 60:.0f} min per run (+ herstelfase en eerste VND).")
    incomplete = [f"k{k} seed {s}" for (k, s), run in sorted(runs.items()) if "curve" not in run]
    if incomplete:
        p(f"  VOORLOPIG: nog niet af: {', '.join(incomplete)}.")

    p("\n6. Controle tegen E2c (met de hand): zelfde seed en k_max = tot 50M exact dezelfde "
      "berekening.")
    p("   Open de E2c-log met dezelfde k_max en seed: de startscore en de laatste regel "
      "'beste = ...' vóór 50M moeten gelijk zijn.")
    for (k, s), run in sorted(runs.items()):
        if not run["points"]:
            continue
        start = run["points"][0][1]
        before = [(w, sc) for w, sc in run["points"] if w <= 50 + 1e-9]
        w50, sc50 = before[-1]
        p(f"  k{k} seed {s}: start = {start:.6f};  laatste verbetering vóór 50M: "
          f"beste = {sc50:.6f} bij {w50:.2f}M")

    os.makedirs(LOG_DIR, exist_ok=True)
    csv_path = os.path.join(LOG_DIR, "E3_verloop.csv")
    write_csv(csv_path, runs, avg, ks)
    p(f"\ncsv: {os.path.relpath(csv_path, ROOT)} (decimale komma, ; als scheidingsteken: opent zo in Excel)")
    fig_rl = round_up(rl[pick]) if rl.get(pick) is not None else None
    p(make_figure(os.path.join(LOG_DIR, "E3_verloop.png"), runs, avg, ks, fig_rl, pick,
                  args.drempel, args.venster))

    text = "\n".join(out)
    print(text)
    with open(os.path.join(LOG_DIR, "E3_samenvatting.txt"), "w", encoding="utf-8") as f:
        f.write(text + "\n")


if __name__ == "__main__":
    main()