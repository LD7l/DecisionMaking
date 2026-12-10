"""
Experiment 3 - de runs starten (run length bepalen + keuze k_max controleren).

Wat dit script doet:
  - het start de runs van experiment 3: k_max = 3, seeds 1, 2 en 3, elk met modus
    payoffS op dienst A en een budget van 100M rekenwerk (3 runs);
  - het laat er standaard 2 tegelijk lopen (zoals 'twee terminals');
  - het bewaart de VOLLEDIGE uitvoer van elke run in logs/experiment3/E3_k<k>_seed<s>.log.
    Uit die logs haalt experiment3_analyse.py daarna het verloop van de score.

Alle andere instellingen (vnd, full_every, gewichten, ...) komen uit config_z.json, net als
bij E2c. Verander config_z.json dus NIET zolang dit experiment loopt.

Gebruik (in de projectmap, dus de map met src/, data/, results/, files/ en config_z.json):
    python src/experiment3.py                 # k_max 3, seeds 1-3, 2 tegelijk
    python src/experiment3.py --parallel 3    # alle 3 tegelijk (laptop met >= 4 kernen)
    python src/experiment3.py --droog         # toont alleen wat er zou draaien
    python src/experiment3.py --kmax 3 --seeds 1 2 3 4    # andere k_max'en / seeds

Onderbroken? Start het script gewoon opnieuw: runs met een volledige log (regel 'einde:')
worden overgeslagen, een onvolledige log wordt hernoemd en die run begint opnieuw.
"""

import argparse
import glob
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                        # de projectmap
LOG_DIR = os.path.join(ROOT, "logs", "experiment3")

MODUS = "payoffS"           # zelfde modus als E2c
DEPT = "A"                  # zelfde dienst als E2c
WERK = 100                  # miljoen eenheden rekenwerk per run
K_VALUES = (3,)             # standaard; aan te passen met --kmax
SEEDS = (1, 2, 3)           # standaard; aan te passen met --seeds

_print_lock = threading.Lock()


def say(text):
    with _print_lock:
        print(f"[{time.strftime('%H:%M:%S')}] {text}", flush=True)


def all_runs(k_values, seeds):
    """Per seed alle k_max'en na elkaar. Met 2 tegelijk en 2 k_max'en lopen die van dezelfde
    seed samen: bij een onderbreking heb je dan altijd volledige paren om te vergelijken."""
    return [(k, s) for s in seeds for k in k_values]


def log_path(k, s):
    return os.path.join(LOG_DIR, f"E3_k{k}_seed{s}.log")


def is_complete(path):
    """Een log is volledig als de VNS haar slotregel 'einde: ... iteraties' schreef."""
    if not os.path.exists(path):
        return False
    with open(path, encoding="utf-8", errors="replace") as f:
        return any("einde:" in ln and "iteraties" in ln for ln in f)


def command(k, s):
    # -u   : uitvoer meteen naar de log schrijven (niet bufferen), zodat je kan meekijken
    # -X utf8: tekens als 'ï' (continuïteit) geven geen fout bij het wegschrijven op Windows
    return [sys.executable, "-u", "-X", "utf8", os.path.join("src", "part2_objective_function.py"),
            "--modus", MODUS, "--dept", DEPT, "--werk", str(WERK),
            "--kmax", str(k), "--seed", str(s)]


def check_project():
    """Stopt met een duidelijke melding als we niet in de juiste map staan."""
    needed = [os.path.join("src", "part2_objective_function.py"), os.path.join("src", "part2_heuristic.py"),
              "config_z.json", os.path.join("results", f"spoor1_overzicht_dpt_{DEPT}.xlsx")]
    missing = [p for p in needed if not os.path.exists(os.path.join(ROOT, p))]
    if missing:
        raise SystemExit("Niet gevonden in " + ROOT + ":\n  " + "\n  ".join(missing) +
                         "\nZet experiment3.py in de map src/ van het project.")


def check_caches(seeds):
    """Waarschuwt als het startpunt van een seed niet uit de cache van E2c komt.
    Dan is de herstelfase of de doelfunctie veranderd en vertrekt deze run van een ander
    rooster dan E2c (de run zelf werkt wel, maar is niet meer vergelijkbaar met E2c)."""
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
    if os.path.exists(path):                        # onvolledige log van een vorige poging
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