"""Combine completed batches from the checked-in live Six evaluation set."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from scripts.evaluate_six import load_fixtures, make_summary, save_summary


def merge_reports(reports, fixtures=None):
    fixtures = load_fixtures() if fixtures is None else fixtures
    batches = sorted(reports, key=lambda report: report.get("fixtureOffset", -1))
    results = []
    expected_offset = 0
    model = None
    for batch in batches:
        offset = batch.get("fixtureOffset")
        count = batch.get("fixtureCount")
        rows = batch.get("results")
        if (batch.get("status") != "complete" or offset != expected_offset
                or type(count) is not int or count < 1 or not isinstance(rows, list)
                or len(rows) != count or batch.get("requests") != count
                or batch.get("mutationsConfirmed") != 0):
            raise ValueError("Evaluation batches must be complete, contiguous, and mutation-free.")
        if model is None:
            model = batch.get("model")
        elif batch.get("model") != model:
            raise ValueError("Evaluation batches must use the same local model.")
        for local_index, row in enumerate(rows):
            absolute_index = offset + local_index
            if absolute_index >= len(fixtures) or row.get("id") != fixtures[absolute_index]["id"]:
                raise ValueError("A batch does not match the checked-in fixture order.")
        results.extend(rows)
        expected_offset += count
    if expected_offset != len(fixtures):
        raise ValueError("Batches must cover every checked-in evaluation fixture exactly once.")
    summary = make_summary(results, fixtures, 0, "complete")
    summary["model"] = model
    summary["batches"] = len(batches)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", nargs="+", type=Path, help="Completed batch JSON reports, in any order.")
    parser.add_argument("--output", type=Path, default=Path("artifacts/ai-evaluation/homefront-20261201.json"))
    args = parser.parse_args()
    reports = [json.loads(path.read_text(encoding="utf-8")) for path in args.reports]
    summary = merge_reports(reports)
    save_summary(args.output, summary)
    print(f"Merged {summary['requests']} live fixtures: {summary['passed']} passed; "
          f"accuracy={summary['accuracy']:.1%}; median={summary['medianLatencySeconds']:.2f}s; "
          f"p95={summary['p95LatencySeconds']:.2f}s; report={args.output}")


if __name__ == "__main__":
    main()
