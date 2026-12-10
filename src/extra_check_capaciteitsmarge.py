"""
Snelle check (enkele seconden) na spoor 1: heeft elke dienst per type genoeg capaciteit
voor de eis die spoor 2 gebruikt (tabblad Dekking: eis Case D met buffer, min. type I)?

    marge type 1 = 20 x FTE type 1 - 4 x som over de week (min. type I)
    marge type 2 = 20 x FTE type 2 - 4 x som over de week (eis Case D - min. type I)

in shiften per 28 dagen. Type 1 en type 2 vervangen elkaar niet (zoals in spoor 2).
Een marge < 0 is zeker onhaalbaar. Een marge >= 0 is nodig, maar niet voldoende: de
shiften moeten ook op de juiste dagen vallen. Hoe kleiner de marge, hoe moeilijker de
herstelfase. De herstelfase van spoor 2 beslist.

Gebruik (vanuit de projectmap):  python src/check_marge.py
"""
import os

import openpyxl

HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS_DIR = os.path.join(HERE, "..", "results")
DAYS, SHIFTS_FULL_TIME = 28, 20


def marge(dept):
    path = os.path.join(RESULTS_DIR, f"spoor1_overzicht_dpt_{dept}.xlsx")
    if not os.path.exists(path):
        return None
    wb = openpyxl.load_workbook(path, data_only=True)
    rows = list(wb["Cyclisch rooster"].iter_rows(values_only=True))
    col = {h: j for j, h in enumerate(rows[0])}
    fte = {1: 0.0, 2: 0.0}
    people = {1: 0, 2: 0}
    for r in rows[1:]:
        if not r[0] or str(r[col["Status"]]).strip() == "ontslagen":
            continue
        t = int(r[col["Type"]])
        fte[t] += float(r[col["Tewerkstelling"]])
        people[t] += 1
    need = {1: 0, 2: 0}
    for r in list(wb["Dekking"].iter_rows(values_only=True))[1:]:
        if r[0] in ("Early", "Late", "Night"):
            eis, min1 = int(r[5]), int(r[6])
            need[1] += (DAYS // 7) * min1
            need[2] += (DAYS // 7) * (eis - min1)
    return {t: (people[t], fte[t], SHIFTS_FULL_TIME * fte[t], need[t],
                SHIFTS_FULL_TIME * fte[t] - need[t]) for t in (1, 2)}


def main():
    print(f"{'dienst':<7}{'type':>5}{'personen':>10}{'FTE':>8}{'capaciteit':>12}{'eis':>8}"
          f"{'marge':>8}   (shiften per 28 dagen)")
    for dept in "ABCD":
        m = marge(dept)
        if m is None:
            print(f"{dept:<7}  spoor1_overzicht_dpt_{dept}.xlsx niet gevonden")
            continue
        for t in (1, 2):
            n, f, cap, need, mg = m[t]
            flag = ("ONHAALBAAR" if mg < 0 else "krap: herstel kan lang duren of falen"
                    if mg < 10 else "")
            print(f"{dept:<7}{t:>5}{n:>10}{f:>8.2f}{cap:>12.0f}{need:>8}{mg:>8.0f}   {flag}")


if __name__ == "__main__":
    main()