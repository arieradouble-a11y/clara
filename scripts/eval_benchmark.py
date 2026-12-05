#!/usr/bin/env python3
"""Offline evaluation benchmark for Clara's deterministic faithfulness verifier.

Measures precision, recall, F1, false-positive/false-negative breakdown by
language and category, plus throughput (ms/doc) against `eval/benchmark.json`.

    py scripts/eval_benchmark.py
    py scripts/eval_benchmark.py --json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from clara.verify import verify  # noqa: E402

DEFAULT_CORPUS = ROOT / "eval" / "benchmark.json"


def run_benchmark(corpus_path: Path = DEFAULT_CORPUS) -> dict:
    data = json.loads(corpus_path.read_text(encoding="utf-8"))
    cases = data["cases"]

    tp = fp = tn = fn = 0
    by_lang: dict[str, dict[str, int]] = defaultdict(lambda: {"tp": 0, "fp": 0, "tn": 0, "fn": 0})
    by_cat: dict[str, dict[str, int]] = defaultdict(lambda: {"tp": 0, "fp": 0, "tn": 0, "fn": 0})
    failures: list[dict] = []

    t0 = time.perf_counter()
    for c in cases:
        r = verify(c["source"], c["rewrite"], lang=c["lang"])
        flagged = (not r.ok) or bool(r.warnings)
        expected = bool(c["expected_flag"])

        if expected and flagged:
            bucket = "tp"
            tp += 1
        elif (not expected) and flagged:
            bucket = "fp"
            fp += 1
        elif (not expected) and (not flagged):
            bucket = "tn"
            tn += 1
        else:
            bucket = "fn"
            fn += 1

        by_lang[c["lang"]][bucket] += 1
        by_cat[c["category"]][bucket] += 1

        if bucket in ("fp", "fn"):
            failures.append({
                "id": c["id"],
                "kind": bucket.upper(),
                "lang": c["lang"],
                "category": c["category"],
                "dropped_q": r.dropped_quantities,
                "invented_q": r.invented_quantities,
                "dropped_m": r.dropped_measurements,
                "invented_m": r.invented_measurements,
                "dropped_d": r.dropped_dates,
                "invented_d": r.invented_dates,
                "dropped_id": r.dropped_identifiers,
                "invented_id": r.invented_identifiers,
                "warnings": r.warnings,
            })
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    accuracy = (tp + tn) / len(cases) if cases else 1.0

    return {
        "total": len(cases),
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "accuracy": round(accuracy, 4),
        "elapsed_ms": round(elapsed_ms, 2),
        "ms_per_case": round(elapsed_ms / len(cases), 3) if cases else 0.0,
        "by_lang": dict(by_lang),
        "by_category": dict(by_cat),
        "failures": failures,
    }


def _print_report(res: dict) -> None:
    print(f"Cases: {res['total']}  (TP={res['tp']} FP={res['fp']} TN={res['tn']} FN={res['fn']})")
    print(
        f"Precision: {res['precision']:.1%}  "
        f"Recall: {res['recall']:.1%}  "
        f"F1: {res['f1']:.1%}  "
        f"Accuracy: {res['accuracy']:.1%}"
    )
    print(f"Latency: {res['elapsed_ms']:.1f} ms total ({res['ms_per_case']:.2f} ms/case)")
    print("\nBy language:")
    for lang, m in sorted(res["by_lang"].items()):
        tot = sum(m.values())
        ok = m["tp"] + m["tn"]
        print(f"  {lang}: {ok}/{tot}  (TP={m['tp']} FP={m['fp']} TN={m['tn']} FN={m['fn']})")
    if res["failures"]:
        print(f"\nFailures ({len(res['failures'])}):")
        for f in res["failures"]:
            print(f"  [{f['kind']}] {f['id']} ({f['lang']}/{f['category']})")
            if f["dropped_q"] or f["invented_q"]:
                print(f"       qty: dropped={f['dropped_q']} invented={f['invented_q']}")
            if f["dropped_m"] or f["invented_m"]:
                print(f"       units: dropped={f['dropped_m']} invented={f['invented_m']}")
            if f["dropped_d"] or f["invented_d"]:
                print(f"       dates: dropped={f['dropped_d']} invented={f['invented_d']}")
            if f["dropped_id"] or f["invented_id"]:
                print(f"       ids: dropped={f['dropped_id']} invented={f['invented_id']}")
            if f["warnings"]:
                print(f"       warnings: {f['warnings']}")
    else:
        print("\nFailures: none")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run Clara deterministic faithfulness benchmark.")
    ap.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    ap.add_argument("--json", action="store_true", dest="as_json")
    args = ap.parse_args(argv)
    res = run_benchmark(args.corpus)
    if args.as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        _print_report(res)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
