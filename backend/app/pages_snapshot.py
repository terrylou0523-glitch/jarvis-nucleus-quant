"""One static payload writer for normal scans and same-close P10 repairs."""

import gzip
import hashlib
import json


def write_snapshot(out_dir, static_dir, meta_payload, stocks_payload):
    # Same public snapshot as the static app. The authenticated client only
    # imports data from Pages, never executable third-party HTML or scripts.
    snapshot = json.dumps(
        {"meta": meta_payload, "stocks": stocks_payload},
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )
    (out_dir / "jarvis-data.json.gz").write_bytes(
        gzip.compress(snapshot.encode("utf-8"), compresslevel=6, mtime=0)
    )
    # Two fixed cross-user assets. Never send a portfolio or a ticker to the CDN.
    chart_version = hashlib.sha256(snapshot.encode()).hexdigest()
    chart_keys = ("bars", "barDates", "waves", "wyBars")
    main_rows = {
        t: {k: v for k, v in row.items() if k not in chart_keys}
        for t, row in stocks_payload.items()
    }
    charts = {
        t: {k: row[k] for k in chart_keys if k in row}
        for t, row in stocks_payload.items()
    }
    for name, payload in [
        (
            "main",
            {
                "meta": dict(meta_payload, chart_version=chart_version),
                "stocks": main_rows,
            },
        ),
        ("charts", {"version": chart_version, "charts": charts}),
    ]:
        (out_dir / f"jarvis-{name}.json.gz").write_bytes(
            gzip.compress(
                json.dumps(
                    payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")
                ).encode(),
                compresslevel=6,
                mtime=0,
            )
        )
    template_lines = (
        (static_dir / "index.html").read_text(encoding="utf-8").splitlines(True)
    )
    idx_meta = next(i for i, l in enumerate(template_lines) if "window.__META__ =" in l)
    idx_stocks = next(
        i for i, l in enumerate(template_lines) if "window.__STOCKS__ =" in l
    )
    template_lines[idx_meta] = (
        "    window.__META__ = "
        + json.dumps(meta_payload, ensure_ascii=False, separators=(",", ":")).replace(
            "</", "<\\/"
        )
        + ";\n"
    )
    template_lines[idx_stocks] = (
        "    window.__STOCKS__ = "
        + json.dumps(stocks_payload, ensure_ascii=False, separators=(",", ":")).replace(
            "</", "<\\/"
        )
        + ";\n"
    )
    (out_dir / "index.html").write_text("".join(template_lines), encoding="utf-8")
