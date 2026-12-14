#!/usr/bin/env bash
# Offline, from exported panels. Use a working copy because output CSVs are regenerated.
set -euo pipefail
export OPENBLAS_NUM_THREADS=1
export PYTHONDONTWRITEBYTECODE=1
python -m unittest test_v5
(cd forward && python -m unittest && python compare_eps.py snapshot.csv)
python study.py initial
python study.py final
python independent.py
python sensitivity.py
python continued.py
python reconcile.py .
sha256sum -c before_holdout.sha256
sha256sum -c outputs.sha256
