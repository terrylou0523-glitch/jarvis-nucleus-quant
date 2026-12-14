"""Registered model definitions. Do not edit after opening the 2020+ panel."""

import itertools
from pathlib import Path

DATA = Path("in")
OUT = Path("out")
OUT.mkdir(exist_ok=True)
TRAIN_END = "2019-12-31"
END = "2026-12-11"
SECTORS = "SPY QQQ IWM XLB XLE XLF XLI XLK XLP XLU XLV XLY VNQ IYZ IBB IGV SOXX IAI IAK IAT IYT ITB IHE IHI IHF IEO IEZ ITA".split()
GROWTH = "QQQ XLK IGV SOXX IBB".split()
ETFS = sorted(set(SECTORS + GROWTH + ["GLD", "IEF"]))
COUNT = {g: ((6, 12) if g < "D" else (1, 3)) for g in "ABCDE"}
START = {"A": 2012, "B": 2012, "C": 2015, "D": 2007, "E": 2007}
MODELS = {
    g + str(v) + str(n).zfill(2) + guard: (g, v, n, guard)
    for g in START
    for v, n, guard in itertools.product((1, 2), COUNT[g], "JT")
}


def neighbours(code):
    return sorted(
        name
        for name, other in MODELS.items()
        if other[0] == code[0] and sum(a != b for a, b in zip(other, MODELS[code])) == 1
    )
