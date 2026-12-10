import argparse
import glob
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LOG_DIR = os.path.join(ROOT, "logs", "experiment3")

MODUS = "payoffS"
DEPT = "A"
WERK = 100
K_VALUES = (3,)
SEEDS = (1, 2, 3)

_print_lock = threading.Lock()


def say(text):
    with _print_lock:
        print(f"[{time.strftime('%H:%M:%S')}] {text}", flush=True)


def all_runs(k_values, seeds):
    return [(k, s) for s in seeds for k in k_values]


def log_path(k, s):
    return os.path.join(LOG_DIR, f"E3_k{k}_seed{s}.log")


def is_complete(path):
    if not os.path.exists(path):
        return False
    with open(path, encoding="utf-8", errors="replace") as f:
        return any("einde:" in ln and "iteraties" in ln for ln in f)


def command(k, s):
    return [sys.executable, "-u", "-X", "utf8", os.path.join("src", "part2_objective_function.py"),
            "--modus", MODUS, "--dept", DEPT, "--werk", str(WERK),
            "--kmax", str(k), "--seed", str(s)]


def check_project():
    needed = [os.path.join("src", "part2_objective_function.py"), os.path.join("src", "part2_heuristic.py"),
              "config_z.json", os.path.join("results", f"spoor1_overzicht_dpt_{DEPT}.xlsx")]
    missing = [p for p in needed if not os.path.exists(os.path.join(ROOT, p))]
    if missing:
        raise SystemExit("Niet gevonden in " + ROOT + ":\n  " + "\n  ".join(missing) +
                         "\nZet experiment3.py in de map src/ van het project.")


def check_caches(seeds):
    for s in seeds:
        for name, what in ((f"herstel_dpt_{DEPT}_seed{s}_*.txt", "herstelfase"),
                           (f"vndstart_dpt_{DEPT}_seed{s}_*.txt", "eerste VND")):
            if not glob.glob(os.path.join(ROOT, "files", name)):
                say(f"LET OP: geen bewaarde {what} voor seed {s} (files/{name}). "
                    f"Die wordt nu eerst berekend; het startpunt is dan niet dat van E2c.")


def run_one(k, s, droog=False):
    path = log_path(k, s)
    tag = f"k_max={k}, seed={s}"
    if is_complete(path):
        say(f"overgeslagen (al klaar): {tag}")
        return "overgeslagen"
    cmd = command(k, s)
    if droog:
        say(f"zou draaien: {' '.join(cmd)}  > {os.path.relpath(path, ROOT)}")
        return "droog"
    if os.path.exists(path):
        old = path.replace(".log", f"_onvolledig_{time.strftime('%Y%m%d_%H%M%S')}.log")
        os.rename(path, old)
        say(f"onvolledige log hernoemd naar {os.path.basename(old)}")
    say(f"START {tag}  ->  {os.path.relpath(path, ROOT)}")
    t0 = time.time()
    with open(path, "w", encoding="utf-8") as f:
        f.write("# " + " ".join(cmd) + "\n")
        f.write(f"# gestart {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.flush()
        code = subprocess.run(cmd, cwd=ROOT, stdout=f, stderr=subprocess.STDOUT).returncode
    minutes = (time.time() - t0) / 60
    if code == 0 and is_complete(path):
        say(f"KLAAR {tag} na {minutes:.0f} min")
        return "klaar"
    say(f"FOUT  {tag} na {minutes:.0f} min (code {code}). Kijk onderaan in {path}")
    return "fout"


def main():
    ap = argparse.ArgumentParser(description="Experiment 3: de 6 runs starten")
    ap.add_argument("--parallel", type=int, default=2, help="aantal runs tegelijk (standaard 2)")
    ap.add_argument("--droog", action="store_true", help="alleen tonen, niets draaien")
    ap.add_argument("--kmax", type=int, nargs="+", default=list(K_VALUES),
                    help="k_max-waarden, bv. --kmax 3  of  --kmax 3 1 (standaard 3)")
    ap.add_argument("--seeds", type=int, nargs="+", default=list(SEEDS),
                    help="seeds, bv. --seeds 1 2 3 4 (standaard 1 2 3)")
    args = ap.parse_args()

    check_project()
    os.makedirs(LOG_DIR, exist_ok=True)
    runs = all_runs(args.kmax, args.seeds)
    say(f"Experiment 3: {len(runs)} runs ({MODUS}, dienst {DEPT}, {WERK}M rekenwerk; "
        f"k_max {', '.join(map(str, args.kmax))}; seeds {', '.join(map(str, args.seeds))}), "
        f"{args.parallel} tegelijk. Python: {sys.executable}")
    check_caches(args.seeds)
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
        results = list(pool.map(lambda ks: run_one(*ks, droog=args.droog), runs))
    say(f"Alles gedaan in {(time.time() - t0) / 3600:.1f} uur: "
        + ", ".join(f"{r}: {results.count(r)}" for r in sorted(set(results))))
    if not args.droog:
        say("Volgende stap: python src/experiment3_analyse.py")


if __name__ == "__main__":
    main()