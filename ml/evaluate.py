#!/usr/bin/env python3
"""Print the saved Phase 3 holdout metrics and compare against reference anchors."""
import argparse, json
from pathlib import Path
import pandas as pd
ROOT = Path(__file__).resolve().parents[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--metrics', type=Path, default=ROOT / 'ml/artifacts/metrics.json')
    ap.add_argument('--reference', type=Path, default=ROOT / 'data/reference_curves.csv')
    args = ap.parse_args()
    if not args.metrics.exists():
        raise SystemExit('Metrics not found. Run: python -m ml.train')
    metrics = json.loads(args.metrics.read_text())
    print('HOLDOUT MODEL METRICS')
    print(json.dumps(metrics, indent=2))
    if args.reference.exists():
        refs = pd.read_csv(args.reference)
        print('\nREFERENCE CURVE ANCHORS (context only; not a directly comparable SoH model benchmark)')
        print(refs[['source','publication_year','metric','value','units','cohort_or_condition']].to_string(index=False))
        print('\nNote: cohort, age mix, chemistry and measurement methodology differ; do not treat these as labels or direct pass/fail thresholds.')

if __name__ == '__main__': main()
