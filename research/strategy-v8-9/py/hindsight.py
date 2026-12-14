"""Training-only attribution of recovery sensitivity, no look at the validation years."""

from control import OUTPUT
from ledger import run
from market import Tape
from scores import dump, metrics


def decompose():
    p = Tape(1980, 1994)
    rows = []
    for name in ["EL06J", "EL06N", "ML12J", "FL12J", "RL12J", "PL12J"]:
        a = run(p, name, 1980, 1994, 25, detail=True)
        sched = {k: (w if b else {}, b) for k, (w, b) in a.schedule.items()}
        for rate in [1.0, 0.3, 0.0]:
            for which, fixed in [
                ("registered", a.schedule),
                ("bills_when_bear", sched),
            ]:
                if name.endswith("N") and which == "bills_when_bear":
                    continue
                z = run(p, name, 1980, 1994, 25, detail=True, haircut=rate, fixed=fixed)
                data = metrics(p, 1980, 1994, z.ret, z)
                loss = [(d, t) for d, t, k, v in z.exceptions if k == "terminal_loss"]
                holding = {}
                for s, d, _, bull, w, v, *_ in z.ledger:
                    for t in v:
                        if t in w:
                            holding.setdefault(int(p.ids[t]), []).append((d, bull))
                tags = [
                    max((d, bull) for d, bull in holding[t] if d <= day)[1]
                    for day, t in loss
                ]
                rows.append(
                    {
                        "code": name,
                        "scenario": which,
                        "haircut": rate,
                        "cagr": data["cagr"],
                        "drawdown": data["drawdown"],
                        "n_bull": sum(tags),
                        "n_bear": len(loss) - sum(tags),
                    }
                )
    dump(rows, OUTPUT / "timing_diagnostic.csv")


if __name__ == "__main__":
    decompose()
