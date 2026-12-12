#!/usr/bin/env python3
"""Benchmark the Observatory Protocol schedulers (simulation).

Runs every scheduler x every scenario x >= 5 seeds through
``observatory.core.simulate`` and writes mean metrics to
``bench/results.json``.

Honesty rules (see CONTRACT.md / SPEC.md section 12):
- If the simulation core is absent, refuse with exit code 2 and write
  nothing. Results are never fabricated or hand-written.
- Exit codes: 0 success, 2 refusal/usage, 1 runtime error.

Python 3.10+ stdlib only.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = REPO_ROOT / "bench" / "results.json"
DEFAULT_SEEDS = (1, 7, 13, 42, 99, 123)  # >= 5 seeds, per contract
DEFAULT_NIGHTS = 10
DEFAULT_BLOCKS_PER_NIGHT = 40

# Numeric simulate() metrics averaged across seeds. Identifiers
# (scheduler/scenario/seed) are dimensions, not metrics.
MEAN_METRICS = (
    "total_blocks",
    "observed_blocks",
    "weather_lost_blocks",
    "idle_blocks",
    "proposals",
    "completed",
    "completion_rate",
    "science_yield",
    "too_total",
    "too_completed",
    "fairness_jain",
    "excellent_seeing_wasted_blocks",
)
# May be None for a run (no ToO started); averaged over non-None runs only.
NULLABLE_METRICS = ("too_mean_latency_blocks",)


class CoreAbsentError(RuntimeError):
    """Raised when observatory.core cannot be imported."""


def load_core():
    """Import observatory.core from the repo root, or raise CoreAbsentError."""
    root = str(REPO_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    try:
        from observatory import core
    except ImportError as exc:
        raise CoreAbsentError(
            "observatory.core is not available; refusing to benchmark "
            "without the real simulation core (no results written)"
        ) from exc
    return core


def _means(runs: list[dict]) -> dict:
    means = {}
    for metric in MEAN_METRICS:
        means[metric] = statistics.fmean(float(run[metric]) for run in runs)
    for metric in NULLABLE_METRICS:
        values = [float(run[metric]) for run in runs if run.get(metric) is not None]
        means[metric] = statistics.fmean(values) if values else None
        means[f"{metric}_runs"] = len(values)
    return means


def run_bench(seeds=DEFAULT_SEEDS, nights=DEFAULT_NIGHTS,
              blocks_per_night=DEFAULT_BLOCKS_PER_NIGHT, core=None) -> dict:
    """Run the full matrix and return the results payload (writes nothing)."""
    if core is None:
        core = load_core()
    seeds = tuple(seeds)
    if len(seeds) < 1:
        raise ValueError("at least one seed is required")
    results: dict = {}
    for scenario in core.SCENARIOS:
        results[scenario] = {}
        for scheduler in core.SCHEDULERS:
            runs = [
                core.simulate(
                    scheduler,
                    seed=seed,
                    nights=nights,
                    blocks_per_night=blocks_per_night,
                    scenario=scenario,
                )
                for seed in seeds
            ]
            results[scenario][scheduler] = {
                "runs": len(runs),
                "means": _means(runs),
            }
    return {
        "simulation": True,
        "generated_by": "bench/bench.py via observatory.core.simulate",
        "seeds": list(seeds),
        "nights": nights,
        "blocks_per_night": blocks_per_night,
        "schedulers": list(core.SCHEDULERS),
        "scenarios": list(core.SCENARIOS),
        "results": results,
    }


def format_table(payload: dict) -> str:
    lines = [
        "Observatory Protocol benchmark (simulation, means over "
        f"{len(payload['seeds'])} seeds {payload['seeds']}, "
        f"{payload['nights']} nights x {payload['blocks_per_night']} blocks)",
        f"{'scenario':<12} {'scheduler':<14} {'yield':>9} {'compl.':>7} "
        f"{'weather':>8} {'idle':>6} {'jain':>6} {'too_lat':>8} {'exc_waste':>9}",
    ]
    for scenario in payload["scenarios"]:
        for scheduler in payload["schedulers"]:
            m = payload["results"][scenario][scheduler]["means"]
            latency = m["too_mean_latency_blocks"]
            latency_s = f"{latency:8.2f}" if latency is not None else "     n/a"
            lines.append(
                f"{scenario:<12} {scheduler:<14} {m['science_yield']:9.2f} "
                f"{m['completion_rate']:7.3f} {m['weather_lost_blocks']:8.1f} "
                f"{m['idle_blocks']:6.1f} {m['fairness_jain']:6.3f} "
                f"{latency_s} {m['excellent_seeing_wasted_blocks']:9.1f}"
            )
    return "\n".join(lines)


def _parse_seeds(text: str) -> tuple[int, ...]:
    try:
        seeds = tuple(int(part) for part in text.split(",") if part.strip())
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"seeds must be comma-separated integers, got {text!r}"
        ) from None
    if not seeds:
        raise argparse.ArgumentTypeError("at least one seed is required")
    return seeds


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="bench.py",
        description="Benchmark all schedulers x scenarios x seeds "
                    "(simulation). Refuses (exit 2, writes nothing) if "
                    "observatory.core is absent.",
    )
    parser.add_argument("--seeds", type=_parse_seeds, default=DEFAULT_SEEDS,
                        help="comma-separated seeds (default: %(default)s)")
    parser.add_argument("--nights", type=int, default=DEFAULT_NIGHTS)
    parser.add_argument("--blocks-per-night", type=int,
                        default=DEFAULT_BLOCKS_PER_NIGHT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT,
                        help="where to write results JSON "
                             "(default: bench/results.json)")
    args = parser.parse_args(argv)  # argparse usage errors exit 2

    try:
        core = load_core()
    except CoreAbsentError as exc:
        print(f"refusing: {exc}", file=sys.stderr)
        return 2

    try:
        payload = run_bench(seeds=args.seeds, nights=args.nights,
                            blocks_per_night=args.blocks_per_night, core=core)
    except Exception as exc:  # simulation/runtime error, not a refusal
        print(f"error: benchmark failed: {exc}", file=sys.stderr)
        return 1

    try:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, indent=2) + "\n",
                               encoding="utf-8")
    except OSError as exc:
        print(f"error: could not write {args.output}: {exc}", file=sys.stderr)
        return 1

    print(format_table(payload))
    print(f"\nwrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
