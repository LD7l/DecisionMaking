"""
Gevoeligheidsanalyse op de prijs van cycliciteit: p_Y = lambda_Y x 3,44 euro per afwijking.

Draait spoor2euro.py voor één dienst, voor elke lambda_Y en elke seed, en zet op het einde
alle resultaten in één tabel (files/sens_Y_dpt_X.csv).

Gebruik (vanuit de projectmap, één dienst per laptop):
    python -u -X utf8 src/run_sens_Y.py --dept A
    python -u -X utf8 src/run_sens_Y.py --dept A --basis basis_lam1_houd1   # die run = lambda 1, seed 1
    python -u -X utf8 src/run_sens_Y.py --dept A --parallel 2               # 2 runs tegelijk
    python -u -X utf8 src/run_sens_Y.py --dept A --samenvatting             # alleen de tabel

Wat het doet:
  1. maakt per lambda een config in configs/ (kopie van config_euro.json, alleen p_Y anders);
  2. draait per seed eerst de herstelfase (één keer, daarna uit de cache voor alle lambda's);
  3. draait de runs, standaard zoveel tegelijk als de laptop fysieke kernen heeft, in deze volgorde: eerst alle lambda's voor seed 1,
     dan seed 2, dan seed 3. Moet je stoppen, dan heb je zo al een volledige curve;
  4. een run die al in files/kpi_euro_dpt_X.csv staat (zelfde label), wordt overgeslagen:
     na een onderbreking start je gewoon hetzelfde commando opnieuw.
Labels: Y<lambda>_s<seed>, bv. Y2_5_s1. Logs: logs/sensY_<dienst>_<label>.txt.
"""
import argparse
import csv
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
BASE_CONFIG = os.path.join(ROOT, "config_euro.json")
CONFIG_DIR = os.path.join(ROOT, "configs")
LOG_DIR = os.path.join(ROOT, "logs")
FILES_DIR = os.path.join(ROOT, "files")
SCRIPT = os.path.join(HERE, "spoor2euro.py")

LAMBDAS = [1, 2.5, 6, 0, 15]     # volgorde = prioriteit binnen een seed


def tag(lam):
    return f"{lam:g}".replace(".", "_")


def label(lam, seed):
    return f"Y{tag(lam)}_s{seed}"


def make_configs(lambdas):
    with open(BASE_CONFIG, encoding="utf-8-sig") as f:
        base = json.load(f)
    p_Y = base.get("p_Y", 3.44)
    os.makedirs(CONFIG_DIR, exist_ok=True)
    paths = {}
    for lam in lambdas:
        cfg = dict(base)
        cfg["p_Y"] = round(lam * p_Y, 6)
        path = os.path.join(CONFIG_DIR, f"config_Y{tag(lam)}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        paths[lam] = path
    print(f"basisprijs p_Y = € {p_Y:g}; configs in {CONFIG_DIR}: "
          + ", ".join(f"lambda {lam:g} -> € {lam * p_Y:.2f}" for lam in lambdas))
    return paths


def kpi_rows(dept):
    path = os.path.join(FILES_DIR, f"kpi_euro_dpt_{dept}.csv")
    if not os.path.exists(path):
        return {}
    with open(path, newline="", encoding="utf-8", errors="replace") as f:
        return {r["label"]: r for r in csv.DictReader(f, delimiter=";")}


def run(cmd, log):
    t0 = time.time()
    with open(log, "w", encoding="utf-8") as f:
        code = subprocess.call(cmd, stdout=f, stderr=subprocess.STDOUT, cwd=ROOT)
    return code, time.time() - t0


def py(*args):
    return [sys.executable, "-u", "-X", "utf8", SCRIPT, *args]


def herstel_phase(dept, seeds, herstel, parallel):
    """Per seed één herstelfase, vóór de runs: zo schrijven twee runs nooit tegelijk dezelfde
    cache. Elke seed heeft zijn eigen cachebestand, dus de seeds lopen wel naast elkaar."""
    def one(s):
        log = os.path.join(LOG_DIR, f"sensY_{dept}_herstel_s{s}.txt")
        print(f"[{time.strftime('%H:%M')}] herstelfase dienst {dept}, seed {s} ...", flush=True)
        code, secs = run(py("--modus", "herstel", "--dept", dept, "--seed", str(s),
                            "--label", f"sensY_herstel_s{s}", "--herstel", str(herstel)), log)
        with open(log, encoding="utf-8", errors="replace") as f:
            ok = "HAALBAAR" in f.read().replace("NIET HAALBAAR", "")
        print(f"    seed {s}: {'HAALBAAR' if ok else 'NIET HAALBAAR'} ({secs:.0f} s, "
              f"log: {os.path.basename(log)})", flush=True)
        if not ok:
            print(f"    seed {s} wordt overgeslagen. Probeer later opnieuw met --herstel 2700.")
        return s, ok
    with ThreadPoolExecutor(max_workers=max(1, min(parallel, len(seeds)))) as pool:
        res = dict(pool.map(one, seeds))
    return [s for s in seeds if res[s]]


def main_runs(dept, lambdas, seeds, parallel, herstel, basis):
    os.makedirs(LOG_DIR, exist_ok=True)
    all_seeds = list(seeds)
    configs = make_configs(lambdas)
    seeds = herstel_phase(dept, seeds, herstel, parallel)
    done = kpi_rows(dept)
    if basis:
        if basis in done:
            print(f"lambda 1, seed 1 = bestaande run '{basis}' (wordt niet opnieuw gedraaid)")
            done[label(1.0, 1)] = done[basis]
        else:
            print(f"LET OP: run '{basis}' niet gevonden in kpi_euro_dpt_{dept}.csv: "
                  f"lambda 1, seed 1 wordt gewoon gedraaid")
    jobs = [(lam, s) for s in seeds for lam in lambdas if label(lam, s) not in done]
    skipped = len(seeds) * len(lambdas) - len(jobs)
    print(f"\n{len(jobs)} runs te doen voor dienst {dept} ({skipped} al klaar), "
          f"{parallel} tegelijk.\n", flush=True)

    def one(job):
        lam, s = job
        lab = label(lam, s)
        log = os.path.join(LOG_DIR, f"sensY_{dept}_{lab}.txt")
        print(f"[{time.strftime('%H:%M')}] start {lab}", flush=True)
        code, secs = run(py("--dept", dept, "--label", lab, "--config", configs[lam],
                            "--seed", str(s), "--herstel", str(herstel)), log)
        status = "klaar" if code == 0 else f"FOUT (code {code}, zie {os.path.basename(log)})"
        print(f"[{time.strftime('%H:%M')}] {status}: {lab} na {secs / 60:.0f} min", flush=True)

    with ThreadPoolExecutor(max_workers=parallel) as pool:
        list(pool.map(one, jobs))
    summary(dept, lambdas, all_seeds, basis)


def summary(dept, lambdas, seeds, basis=None):
    rows = kpi_rows(dept)
    if basis and basis in rows and label(1.0, 1) not in rows:
        rows[label(1.0, 1)] = rows[basis]
    keys = [("Y_pct_max", "Y % max"), ("cyc", "cyclisch %"), ("gelijk_spoor1_pct", "= spoor1 %"),
            ("pen100_vermijdbaar", "vermijdb.100"), ("S_euro", "S (€)"), ("Z", "Z (€)")]
    out = []
    print(f"\nDienst {dept}: gevoeligheid op lambda_Y (cyclisch % = aandeel dagen gelijk aan de "
          f"modus = 100 - 0,75 x Y%)")
    print(f"  {'lambda':>6} {'seed':>5}" + "".join(f"{h:>14}" for _, h in keys))
    for lam in lambdas:
        vals = []
        for s in seeds:
            r = rows.get(label(lam, s))
            if r is None:
                continue
            v = {k: float(r[k]) for k, _ in keys if k != "cyc"}
            v["cyc"] = 100 - 0.75 * v["Y_pct_max"]
            vals.append(v)
            out.append({"dienst": dept, "lambda_Y": lam, "p_Y": round(3.44 * lam, 2), "seed": s,
                        **{k: round(v[k], 2) for k, _ in keys}})
            print(f"  {lam:>6g} {s:>5}" + "".join(f"{v[k]:>14,.1f}" for k, _ in keys))
        if len(vals) > 1:
            mean = {k: sum(v[k] for v in vals) / len(vals) for k, _ in keys}
            spread = {k: max(v[k] for v in vals) - min(v[k] for v in vals) for k, _ in keys}
            print(f"  {lam:>6g} {'gem.':>5}" + "".join(f"{mean[k]:>14,.1f}" for k, _ in keys))
            print(f"  {'':>6} {'spr.':>5}" + "".join(f"{spread[k]:>14,.1f}" for k, _ in keys))
    if out:
        path = os.path.join(FILES_DIR, f"sens_Y_dpt_{dept}.csv")
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(out[0]), delimiter=";")
            w.writeheader()
            w.writerows(out)
        print(f"\n  -> {path}  (spr. = max - min over de seeds)")
    else:
        print("  nog geen runs gevonden")


def main():
    ap = argparse.ArgumentParser(description="Gevoeligheid op de prijs van cycliciteit")
    ap.add_argument("--dept", required=True, help="één dienst: A, B, C of D")
    ap.add_argument("--lambdas", default=",".join(f"{x:g}" for x in LAMBDAS),
                    help="bv. 1,2.5,6,0,15 (volgorde = volgorde van de runs)")
    ap.add_argument("--seeds", default="1,2,3")
    ap.add_argument("--parallel", default="auto",
                    help="runs tegelijk; 'auto' = aantal fysieke kernen (logische kernen / 2)")
    ap.add_argument("--basis", default=None,
                    help="bestaande run die als lambda 1, seed 1 telt, bv. basis_lam1_houd1")
    ap.add_argument("--herstel", type=int, default=1800, help="max. seconden herstelfase")
    ap.add_argument("--samenvatting", action="store_true", help="alleen de tabel maken")
    args = ap.parse_args()
    dept = args.dept.upper()
    if len(dept) != 1 or dept not in "ABCD":
        raise SystemExit("--dept: één letter, A, B, C of D")
    lambdas = [float(x) for x in args.lambdas.split(",")]
    seeds = [int(x) for x in args.seeds.split(",")]
    if args.parallel == "auto":
        parallel = max(1, (os.cpu_count() or 2) // 2)
    else:
        parallel = max(1, int(args.parallel))
    print(f"Dienst {dept}: lambda_Y = {', '.join(f'{x:g}' for x in lambdas)}; seeds "
          f"{', '.join(map(str, seeds))}; {parallel} runs tegelijk "
          f"({os.cpu_count()} logische kernen op deze laptop)")
    if args.samenvatting:
        summary(dept, lambdas, seeds, args.basis)
    else:
        main_runs(dept, lambdas, seeds, parallel, args.herstel, args.basis)


if __name__ == "__main__":
    main()