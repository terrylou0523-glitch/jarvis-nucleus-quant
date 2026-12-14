"""Fixed combinations under docs/strategy-protocol-v8.md."""

import hashlib
import json
from dataclasses import dataclass
from itertools import product
from pathlib import Path

INPUT = Path("in")
OUTPUT = Path("out")
CACHE = INPUT / "cache"
FEATURES = [
    "REV6",
    "EarningsSurprise",
    "RevenueSurprise",
    "IndMom",
    "DelBreadth",
    "roaq",
]
COSTS = (10, 25)
STYLES = "MPREF"


@dataclass(frozen=True)
class Setup:
    style: str
    scope: int
    count: int
    guard: str

    @property
    def code(self):
        return f"{self.style}{'L' if self.scope == 500 else 'U'}{self.count:02d}{self.guard}"


SETS = [Setup(*args) for args in product(STYLES, (500, 1500), (6, 12), "JWN")]
ALL = {s.code: s for s in SETS}
MODELS = {c: s for c, s in ALL.items() if s.guard != "N"}


def neighbors(code, models=None):
    models = MODELS if models is None else models
    x = models[code]
    names = [
        c
        for c, s in models.items()
        if s.style == x.style
        and sum((x.scope != s.scope, x.count != s.count, x.guard != s.guard)) == 1
    ]
    assert len(names) == 3
    return sorted(names)


def sha(p):
    with Path(p).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def mapping(path, items):
    Path(path).write_text(
        json.dumps(items, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        + "\n"
    )


EXT_STYLES = "EARDZ"
EXT_SET = [Setup(*args) for args in product(EXT_STYLES, (500, 2500), (6, 12), "DKN")]
EXT_ALL = {s.code: s for s in EXT_SET}
EXT_MODELS = {c: s for c, s in EXT_ALL.items() if s.guard != "N"}


def universe(version):
    if version == 8:
        return STYLES, MODELS, ALL
    if version == 9:
        return EXT_STYLES, EXT_MODELS, EXT_ALL
    raise ValueError(version)


def signals_dir(version, extra=0):
    return CACHE / (("screen_" if version == 8 else "enhanced_") + str(extra))


def target(version):
    return OUTPUT / ("training" if version == 8 else "training9")
