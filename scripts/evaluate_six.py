"""Run the checked-in Six evaluation fixtures against a live local Ollama app."""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import math
import os
from pathlib import Path
import statistics
import time
import urllib.error
import urllib.request
import uuid


FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "six" / "evaluation.json"
KINDS = {"grocery", "calendar", "chore", "question", "recipe", "document", "inventory", "maintenance"}
MISSING = object()


def load_fixtures(path=FIXTURES):
    fixtures = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(fixtures, list) or len(fixtures) < 100:
        raise ValueError("The Six evaluation fixture set must contain at least 100 cases.")
    identifiers = set()
    for fixture in fixtures:
        if (not isinstance(fixture, dict) or not isinstance(fixture.get("id"), str)
                or fixture["id"] in identifiers or fixture.get("kind") not in KINDS
                or not isinstance(fixture.get("text"), str) or not fixture["text"].strip()
                or not isinstance(fixture.get("expectedState"), str)
                or not isinstance(fixture.get("checks"), list) or not fixture["checks"]):
            raise ValueError("Each Six evaluation fixture needs a unique id, supported kind, prompt, state, and checks.")
        identifiers.add(fixture["id"])
    return fixtures


def path_value(value, path):
    for part in path.split("."):
        if isinstance(value, list) and part.isdecimal() and int(part) < len(value):
            value = value[int(part)]
        elif isinstance(value, dict) and part in value:
            value = value[part]
        else:
            return MISSING
    return value


def check_fixture(check, job):
    actual = path_value(job, check["path"])
    if actual is MISSING:
        return False
    if "equals" in check:
        expected = check["equals"]
        if isinstance(actual, str) and isinstance(expected, str):
            return actual.casefold() == expected.casefold()
        return actual == expected
    if "contains" in check:
        expected = check["contains"]
        if isinstance(actual, str) and isinstance(expected, str):
            return expected.casefold() in actual.casefold()
        return isinstance(actual, list) and expected in actual
    if "length" in check:
        try:
            return len(actual) == check["length"]
        except TypeError:
            return False
    if "minimumLength" in check:
        try:
            return len(actual) >= check["minimumLength"]
        except TypeError:
            return False
    return False


def evaluate_fixture(fixture, job):
    state_matches = job.get("state") == fixture["expectedState"]
    checks = [check_fixture(check, job) for check in fixture["checks"]]
    scored = {
        "id": fixture["id"], "group": fixture.get("group", fixture.get("kind", "unknown")),
        "kind": fixture.get("kind", "unknown"),
        "expectedState": fixture["expectedState"], "state": job.get("state"),
        "stateMatches": state_matches, "checksPassed": sum(checks), "checksTotal": len(checks),
        "passed": state_matches and all(checks),
    }
    result = job.get("result")
    if isinstance(result, dict) and result.get("processingMode"):
        scored["processingMode"] = result["processingMode"]
    return scored


def make_summary(results, fixtures, offset, status):
    grouped = {}
    processing_modes = {}
    mode_latencies = {}
    for result in results:
        group = grouped.setdefault(result["group"], {"passed": 0, "total": 0})
        group["total"] += 1
        group["passed"] += int(result["passed"])
        mode = result.get("processingMode", "unreported")
        processing_modes[mode] = processing_modes.get(mode, 0) + 1
        mode_latencies.setdefault(mode, []).append(result["latencySeconds"])
    latencies = sorted(result["latencySeconds"] for result in results)
    summary = {
        "status": status,
        "model": os.environ.get("AI_MODEL", "qwen3.5:0.8b"),
        "fixtureOffset": offset, "fixtureCount": len(fixtures), "requests": len(results),
        "passed": sum(result["passed"] for result in results),
        "accuracy": round(sum(result["passed"] for result in results) / len(results), 4) if results else None,
        "groups": grouped, "results": results, "mutationsConfirmed": 0,
        "processingModes": processing_modes,
    }
    if latencies:
        summary["medianLatencySeconds"] = round(statistics.median(latencies), 3)
        summary["p95LatencySeconds"] = latencies[max(0, math.ceil(len(latencies) * .95) - 1)]
    summary["latencyByProcessingMode"] = {}
    for mode, values in mode_latencies.items():
        ordered = sorted(values)
        summary["latencyByProcessingMode"][mode] = {
            "requests": len(ordered), "medianSeconds": round(statistics.median(ordered), 3),
            "p95Seconds": ordered[max(0, math.ceil(len(ordered) * .95) - 1)],
        }
    return summary


def save_summary(report_path, summary):
    destination = Path(report_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    temporary.replace(destination)


class Client:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookies))

    def request(self, path, method="GET", body=None):
        encoded = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json"} if body is not None else {}
        request = urllib.request.Request(self.base + path, data=encoded, headers=headers, method=method)
        try:
            response = self.opener.open(request, timeout=10)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else None


def run_live(fixtures, base, timeout, report_path, offset=0):
    client = Client(base)
    username = f"six-eval-{uuid.uuid4().hex[:16]}"
    password = f"Eval-{uuid.uuid4().hex}-Local-Only"
    status, auth = client.request("/api/setup", "POST", {
        "household": "Synthetic Six Evaluation", "displayName": "Evaluation Owner",
        "username": username, "password": password,
    })
    if status != 200:
        raise RuntimeError(f"Could not initialize the disposable evaluation household (HTTP {status}).")

    results = []
    for index, fixture in enumerate(fixtures, 1):
        started = time.monotonic()
        status, created = client.request("/api/six", "POST", {
            "csrf": auth["csrf"], "mutationId": str(uuid.uuid4()),
            "kind": fixture["kind"], "text": fixture["text"],
        })
        if status != 202:
            raise RuntimeError(f"Fixture {fixture['id']} was not queued (HTTP {status}).")
        deadline = started + timeout
        job = None
        while time.monotonic() < deadline:
            _, listing = client.request("/api/six")
            job = next((entry for entry in listing["jobs"] if entry["id"] == created["id"]), None)
            if job and job["state"] not in {"queued", "running"}:
                break
            time.sleep(.25)
        latency = round(time.monotonic() - started, 3)
        scored = evaluate_fixture(fixture, job or {"state": "timeout", "result": None})
        scored["latencySeconds"] = latency
        results.append(scored)
        save_summary(report_path, make_summary(results, fixtures, offset, "running"))
        print(f"{index:03d}/{len(fixtures):03d} {fixture['id']} {scored['state']} "
              f"{'PASS' if scored['passed'] else 'MISS'} {latency:.2f}s", flush=True)

    summary = make_summary(results, fixtures, offset, "complete")
    save_summary(report_path, summary)
    destination = Path(report_path)
    print(f"Live evaluation: {summary['passed']}/{summary['requests']} passed; "
          f"accuracy={summary['accuracy']:.1%}; median={summary['medianLatencySeconds']:.2f}s; "
          f"p95={summary['p95LatencySeconds']:.2f}s; report={destination}")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get("HOUSEHOLD_SIX_URL", "http://127.0.0.1:3000"))
    parser.add_argument("--timeout", type=int, default=120, help="Maximum seconds to wait for each fixture.")
    parser.add_argument("--limit", type=int, help="Run only the first N fixtures as a smoke check.")
    parser.add_argument("--offset", type=int, default=0, help="First fixture index for a fresh disposable app run.")
    parser.add_argument("--report", default=f"artifacts/ai-evaluation/six-{time.strftime('%Y%m%d-%H%M%S')}.json")
    args = parser.parse_args()
    fixtures = load_fixtures()
    if args.offset < 0:
        parser.error("--offset must be zero or greater.")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive.")
    end = args.offset + args.limit if args.limit is not None else None
    selected = fixtures[args.offset:end]
    if not selected:
        parser.error("The selected fixture range is empty.")
    if len(selected) > 50:
        parser.error("Run at most 50 fixtures per fresh household; the app retains up to 50 assistant jobs.")
    run_live(selected, args.url, args.timeout, args.report, args.offset)


if __name__ == "__main__":
    main()
