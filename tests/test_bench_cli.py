"""Tests for bench/bench.py and bin/observatory (Slice B).

The core (observatory.core, Slice A) may or may not be present on the
branch under test, so:
- Refusal paths are tested against a scratch copy of bin/ + bench/ with
  no observatory package beside them -- core is guaranteed absent there
  regardless of merge state. Refusal must be exit 2 and write nothing.
- Core-dependent behaviour is skipped when the core is absent.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI = REPO_ROOT / "bin" / "observatory"
BENCH = REPO_ROOT / "bench" / "bench.py"


def core_present() -> bool:
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    try:
        return importlib.util.find_spec("observatory.core") is not None
    except (ImportError, ValueError):
        return False


def run(args, cwd=None):
    return subprocess.run(
        [sys.executable, *args],
        cwd=cwd or REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )


class ScratchWithoutCore:
    """Copy bin/ + bench/ into a temp tree with no observatory package."""

    def __enter__(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        (root / "bin").mkdir()
        (root / "bench").mkdir()
        shutil.copy(CLI, root / "bin" / "observatory")
        shutil.copy(BENCH, root / "bench" / "bench.py")
        self.root = root
        return root

    def __exit__(self, *exc):
        self._tmp.cleanup()


class RefusalWithoutCoreTest(unittest.TestCase):
    def test_bench_refuses_and_writes_nothing(self):
        with ScratchWithoutCore() as root:
            proc = run([str(root / "bench" / "bench.py")], cwd=root)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("refusing", proc.stderr.lower())
            self.assertFalse((root / "bench" / "results.json").exists())

    def test_cli_commands_refuse_without_core(self):
        with ScratchWithoutCore() as root:
            for command in ("demo", "sim", "bench"):
                with self.subTest(command=command):
                    proc = run([str(root / "bin" / "observatory"), command],
                               cwd=root)
                    self.assertEqual(proc.returncode, 2, proc.stderr)
                    self.assertIn("refusing", proc.stderr.lower())
                    # No fabricated numbers on stdout.
                    self.assertNotIn("science_yield", proc.stdout)
                    self.assertNotIn("yield", proc.stdout.lower())
            self.assertFalse((root / "bench" / "results.json").exists())


class CliUsageTest(unittest.TestCase):
    def test_no_args_is_usage_exit_2(self):
        proc = run([str(CLI)])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("usage", proc.stderr.lower())

    def test_unknown_command_is_usage_exit_2(self):
        proc = run([str(CLI), "frobnicate"])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("unknown command", proc.stderr.lower())

    def test_unknown_option_is_usage_exit_2(self):
        proc = run([str(CLI), "sim", "--frobnicate"])
        self.assertEqual(proc.returncode, 2)

    def test_non_integer_option_is_usage_exit_2(self):
        proc = run([str(CLI), "sim", "--seed", "banana"])
        self.assertEqual(proc.returncode, 2)

    def test_help_exit_0_lists_commands(self):
        proc = run([str(CLI), "--help"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for command in ("demo", "bench", "sim"):
            self.assertIn(command, proc.stdout)

    def test_cli_is_executable(self):
        self.assertTrue(os.access(CLI, os.X_OK), "bin/observatory not +x")
        first = CLI.read_text(encoding="utf-8").splitlines()[0]
        self.assertTrue(first.startswith("#!"), "bin/observatory lacks shebang")


class BenchModuleTest(unittest.TestCase):
    def _load_bench(self):
        spec = importlib.util.spec_from_file_location("bench_under_test", BENCH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)  # must import safely without core
        return module

    def test_default_seeds_at_least_five(self):
        bench = self._load_bench()
        self.assertGreaterEqual(len(bench.DEFAULT_SEEDS), 5)

    def test_spec_exists_and_is_not_ietf(self):
        spec = (REPO_ROOT / "SPEC.md").read_text(encoding="utf-8")
        self.assertIn("not an IETF", spec)
        for topic in ("classical", "FIFO", "priority", "observatory",
                      "seeing", "target-of-opportunity", "Jain",
                      "Priority inflation", "Seeing-requirement gaming",
                      "ToO spam", "Honest limits"):
            self.assertIn(topic, spec)


@unittest.skipUnless(core_present(), "observatory.core absent (Slice A)")
class WithCoreTest(unittest.TestCase):
    def test_sim_prints_result_json(self):
        proc = run([str(CLI), "sim", "--scheduler", "fifo",
                    "--scenario", "clear", "--seed", "3", "--nights", "2"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["scheduler"], "fifo")
        self.assertEqual(
            result["observed_blocks"] + result["weather_lost_blocks"]
            + result["idle_blocks"],
            result["total_blocks"],
        )

    def test_demo_prints_all_schedulers(self):
        proc = run([str(CLI), "demo", "--nights", "2", "--seed", "3"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for scheduler in ("classical", "fifo", "priority", "observatory"):
            self.assertIn(scheduler, proc.stdout)

    def test_unknown_scheduler_is_error_exit_1(self):
        proc = run([str(CLI), "sim", "--scheduler", "banana"])
        self.assertEqual(proc.returncode, 1, proc.stderr)

    def test_bench_writes_means_to_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "results.json"
            proc = run([str(BENCH), "--seeds", "1,2", "--nights", "2",
                        "--output", str(output)])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertTrue(payload["simulation"])
            self.assertEqual(payload["seeds"], [1, 2])
            for scenario in payload["scenarios"]:
                for scheduler in payload["schedulers"]:
                    entry = payload["results"][scenario][scheduler]
                    self.assertEqual(entry["runs"], 2)
                    self.assertIn("science_yield", entry["means"])
                    self.assertIn("too_mean_latency_blocks", entry["means"])


if __name__ == "__main__":
    unittest.main()
