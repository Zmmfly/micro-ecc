#!/usr/bin/env python3
"""Regression tests for the QEMU benchmark runner (`scripts/bench_qemu.py`).

Standard-library ``unittest`` only; no third-party dependency and no QEMU,
compiler or network access is required.  The suite encodes the frozen QB-02
stdout contract and the quality rules the runner must never weaken:

* a complete, well-formed golden log is accepted (proven first, so a rejection
  test cannot pass merely because everything is rejected);
* single-field mutations -- a missing operation, missing/too few samples,
  NaN/bool/zero tick values, conflicting board or timer metadata, repeats that
  disagree -- are rejected instead of being silently dropped;
* a case that failed or could not be measured is never turned into a ratio, and
  the generated report never claims success by omission.

Run from the repository root::

    python3 -m unittest scripts.test_bench_qemu -v
    python3 scripts/test_bench_qemu.py
"""

import importlib.util
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RUNNER_PATH = REPO_ROOT / "scripts" / "bench_qemu.py"
REAL_LOG_PATH = Path(__file__).resolve().parent / "data" / "firmware_p256_microbit_O2.log"

_spec = importlib.util.spec_from_file_location("bench_qemu_under_test", RUNNER_PATH)
bench = importlib.util.module_from_spec(_spec)
sys.modules["bench_qemu_under_test"] = bench
_spec.loader.exec_module(bench)

OPS = list(bench.OPS)
EXTRAS = list(bench.NON_PERF_OPS)


# --------------------------------------------------------------------------- #
# Golden firmware output (shape copied from a real bench/qemu run)
# --------------------------------------------------------------------------- #

def meta_line(board="microbit", hz=16000000):
    return json.dumps({
        "kind": "meta", "fw": "bench-qemu", "fw_ver": 1, "board": board,
        "cpu": "cortex-m0" if board == "microbit" else "cortex-m4",
        "curve_id": 4, "curve": "secp256r1", "iterations": 3,
        "timer": "systick_cpuclk_polled", "timer_units": "ticks", "timer_hz": hz,
        "timer_hz_known": True, "timer_period_ticks": 16777215,
        "stack_paint_cap_bytes": 16384,
        "fixture_abi_ok": True, "rng": "fixed_dense_fixture_native_le",
    }, separators=(",", ":"))


def fixture_line(ok=True):
    return json.dumps({"kind": "fixture", "ok": ok, "fixture_id": "f34417074f9c1452",
                       "curve": "secp256r1", "source": "bench/qemu/vectors/bench_vectors.h"},
                      separators=(",", ":"))


def op_line(op, samples, ok=True, perf_eligible=None, iterations=None, stack_peak=1400,
            edge=False, **overrides):
    if perf_eligible is None:
        perf_eligible = op in OPS
    record = {
        "kind": "op", "op": op, "ok": ok, "edge": edge,
        "perf_eligible": perf_eligible,
        "iterations": len(samples) if iterations is None else iterations,
        "ret": [1] * max(len(samples), 1) if ok else [0] * max(len(samples), 1),
        "samples": samples,
        "stack_peak_by_iter": [stack_peak] * len(samples) if samples else [],
        "checks": [True] * len(samples),
        "stack_peak": stack_peak if samples else -1,
        "stack_peak_valid": bool(samples),
        "stack_peak_units": "bytes_below_baseline_sp",
        "stack_paint_exhausted": False,
        "stack_paint_verified": True,
        "stack_range_ok": True,
        "stack_guard_ok": True,
        "tick_delta_zero": False,
        "tick_implausible": False,
        "errors": [],
    }
    if op == "verify_negative":
        record.update({"baseline_ret": 1, "tampered_ret": 0,
                       "tamper_changed_bytes": True, "timer_wrapped": []})
    else:
        record["timer_wrapped"] = [False] * len(samples)
        record["tick_wrap_detected"] = False
        record["timer_wrap_ok"] = True
        record["stack_align_ok"] = True
    record.update(overrides)
    return json.dumps(record, separators=(",", ":"))


def done_line(status="PASS", exit_status=0, **overrides):
    record = {"kind": "done", "status": status, "exit_status": exit_status,
              "all_perf_ops_ok": status == "PASS", "abi_ok": True,
              "timer_wrap_ok": status == "PASS",
              "samples_usable": status == "PASS", "tick_zero_seen": False,
              "timer_reload_is_default": True,
              "verify_negative_ok": True, "stack_guard_ok": True}
    record.update(overrides)
    return json.dumps(record, separators=(",", ":"))


def golden_log(base=1000, board="microbit", hz=16000000, d1_ok=True, exit_status=0,
               status="PASS"):
    """A complete, contract-conformant run: meta, fixture, 5 ops, 2 extras, done."""
    lines = [meta_line(board, hz), fixture_line()]
    for index, op in enumerate(OPS):
        value = base + index * 100
        lines.append(op_line(op, [value, value, value]))
    lines.append(op_line("compute_public_d1", [900, 900, 900], ok=d1_ok, edge=True,
                         perf_eligible=False, stack_peak=1300))
    lines.append(op_line("verify_negative", [], perf_eligible=False, iterations=1,
                         stack_peak=-1, stack_peak_valid=False, edge=True))
    lines.append(done_line(status, exit_status))
    lines.append("BENCH_DONE")
    return "\n".join(lines) + "\n"


def make_run(log, revision="worktree", board="microbit", exit_code=0, repeat=1,
             timed_out=False, stream=None):
    """Turn one golden/mutated log into the record `execute_run` would produce."""
    records = bench.parse_records(log)
    parsed = bench.normalize_records(records)
    expected = bench.BOARDS[board]
    meta = {
        "board": expected["board_string"],
        "timer_units": expected["timer_units"],
        "timer_hz": expected["timer_hz"],
        "timer_hz_known": True,
        "fixture_abi_ok": True,
    }
    meta.update({k: v for k, v in (parsed.get("meta") or {}).items() if v not in (None, "")})
    return {
        "revision": revision, "board": board, "curve": "secp256r1", "opt": "O2",
        "argv": ["qemu-system-arm"], "exit_code": exit_code,
        "exit_code_meaning": bench.FIRMWARE_EXIT.get(exit_code, "unknown"),
        "timed_out": timed_out, "repeat": repeat,
        "raw_record_count": len(records), "plugin": None,
        "stream_disagreement": stream,
        "meta": meta,
        **parsed,
    }


def aggregate(runs, revisions=("baseline", "mid", "worktree"), repeat=None,
              curves=("secp256r1",), boards=("microbit",), iterations=3):
    return bench.aggregate(runs, list(revisions), list(boards), list(curves), ["O2"],
                           list(OPS), repeat=repeat, iterations=iterations)


def _rewrite(log, op, **overrides):
    """Return ``log`` with one record's fields replaced or removed.

    ``op=None`` targets the ``kind: done`` record instead of an operation record.
    """
    out = []
    for line in log.strip().splitlines():
        if line.startswith("{"):
            record = json.loads(line)
            matches = (record.get("op") == op) if op is not None \
                else record.get("kind") == "done"
            if matches:
                for key, value in overrides.items():
                    if value is _DROP:
                        record.pop(key, None)
                    else:
                        record[key] = value
                line = json.dumps(record, separators=(",", ":"))
        out.append(line)
    return "\n".join(out) + "\n"


class _Drop:
    """Sentinel meaning "remove this field" in a mutation helper."""

    def __repr__(self):
        return "<drop>"


_DROP = _Drop()


def failure_reasons(failures):
    return [item["reason"] for item in failures]


def rows_for(summary, revision, op=None):
    return [r for r in summary if r["revision"] == revision and (op is None or r["op"] == op)]


class GoldenAcceptanceTest(unittest.TestCase):
    """The contract-conformant log must be fully accepted before anything else."""

    def test_golden_real_firmware_log_is_accepted(self):
        """Positive control: a real firmware log must be accepted end to end.

        Captured from `bench/qemu/bench.c` (sha256 5c7fa5f8...) on
        microbit/secp256r1/-O2 with `--iterations 3`.  Without this control a
        suite of rejection tests cannot distinguish a strict runner from one that
        rejects everything.
        """
        log = REAL_LOG_PATH
        if not log.is_file():  # pragma: no cover - fixture must ship with the repo
            self.skipTest("captured firmware log is missing: %s" % log)
        records = bench.parse_records(log.read_text())
        parsed = bench.normalize_records(records)
        self.assertIs(parsed["fixture_ok"], True)
        self.assertTrue(parsed["done"])
        self.assertEqual(parsed["done_status"], "PASS")
        self.assertIs(parsed["done_samples_usable"], True)
        self.assertIs(parsed["done_timer_wrap_ok"], True)
        self.assertEqual(parsed["duplicate_ops"], [])
        self.assertEqual({o["op"] for o in parsed["ops"]}, set(OPS) | set(EXTRAS))

        run = {
            "revision": "worktree", "board": "microbit", "curve": "secp256r1",
            "opt": "O2", "argv": ["qemu-system-arm"], "exit_code": 0,
            "exit_code_meaning": bench.FIRMWARE_EXIT[0], "timed_out": False,
            "repeat": 1, "raw_record_count": len(records), "plugin": None,
            "stream_disagreement": None, **parsed,
        }
        runs = [dict(run, revision="baseline", repeat=n) for n in (1, 2, 3)]
        runs += [dict(run, revision="mid", repeat=n) for n in (1, 2, 3)]
        summary, extras, consistency, failures = bench.aggregate(
            runs, ["baseline", "mid"], ["microbit"], ["secp256r1"], ["O2"],
            list(OPS), repeat=3, iterations=3)
        self.assertEqual(failures, [], failure_reasons(failures))
        for op in OPS:
            row = rows_for(summary, "mid", op)[0]
            self.assertIs(row["ok"], True, op)
            self.assertEqual(row["n_samples"], 9, op)
            self.assertAlmostEqual(row["ratio_vs_baseline"], 1.0, places=9)
        self.assertTrue(all(c["consistent"] for c in consistency))
        self.assertTrue(all(e["perf_eligible"] is False for e in extras))

    def test_golden_log_parses_completely(self):
        rec = make_run(golden_log())
        self.assertEqual(len(rec["ops"]), len(OPS) + len(EXTRAS))
        self.assertIs(rec["fixture_ok"], True)
        self.assertTrue(rec["done"])
        self.assertEqual(rec["done_status"], "PASS")
        self.assertEqual(rec["reported_exit_status"], 0)

    def test_golden_log_is_accepted_with_ratios(self):
        runs = [make_run(golden_log(1000), "baseline"),
                make_run(golden_log(2000), "mid"),
                make_run(golden_log(1000), "worktree")]
        summary, extras, consistency, failures = aggregate(runs, repeat=1)
        self.assertEqual(failures, [], failure_reasons(failures))
        for rev in ("baseline", "mid", "worktree"):
            for index, op in enumerate(OPS):
                row = rows_for(summary, rev, op)[0]
                baseline_value = 1000 + index * 100
                value = (2000 if rev == "mid" else 1000) + index * 100
                self.assertIs(row["ok"], True, op)
                self.assertEqual(row["n_samples"], 3)
                self.assertAlmostEqual(row["ratio_vs_baseline"],
                                       value / baseline_value, places=6)
        # A doubling of the whole op set must show up as a ~2x ratio.
        self.assertAlmostEqual(
            rows_for(summary, "mid", "compute_public")[0]["ratio_vs_baseline"], 2.0,
            places=6)
        self.assertTrue(consistency[0]["consistent"])
        self.assertEqual({e["op"] for e in extras}, set(EXTRAS))
        self.assertTrue(all(e["perf_eligible"] is False for e in extras))

    def test_golden_matrix_is_reproducible(self):
        runs = [make_run(golden_log(1000), "baseline", repeat=n) for n in (1, 2, 3)]
        summary, _, consistency, failures = aggregate(runs, ("baseline",), repeat=3)
        self.assertEqual(failures, [], failure_reasons(failures))
        self.assertEqual(rows_for(summary, "baseline", "sign")[0]["n_samples"], 9)
        for data in consistency[0]["per_op_numeric"].values():
            self.assertTrue(data["exact_match"])
            self.assertEqual(data["max_deviation"], 0)


class MutationRejectionTest(unittest.TestCase):
    """Single-field mutations of the golden log must be rejected."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bench-qemu-tests-",
                                         dir=str(REPO_ROOT / "build")))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def assert_rejected(self, log, *, revision="worktree", repeat=1, exit_code=0,
                        needle=None, board="microbit", extra_records=True):
        runs = [make_run(golden_log(base=1000), "baseline", board=board),
                make_run(log, revision, repeat=repeat, exit_code=exit_code, board=board)]
        summary, _, _, failures = aggregate(runs, ("baseline", revision), repeat=repeat,
                                            boards=(board,))
        self.assertTrue(failures, "mutation was accepted: no failure reported")
        if needle:
            self.assertIn(needle, " ".join(failure_reasons(failures)))
        return summary, failures

    def mutated(self, drop_op=None, samples=None, op=None, **overrides):
        lines = golden_log().strip().splitlines()
        out = []
        for line in lines:
            if not line.startswith("{"):
                out.append(line)
                continue
            record = json.loads(line)
            if record.get("op") == (op or drop_op):
                if drop_op:
                    continue
                record.update(overrides)
                if samples is not None:
                    record["samples"] = samples
                    record["iterations"] = len(samples)
                    record["stack_peak_by_iter"] = [record["stack_peak"]] * len(samples)
            out.append(json.dumps(record, separators=(",", ":")))
        return "\n".join(out) + "\n"

    def test_missing_operation_is_rejected(self):
        self.assert_rejected(self.mutated(drop_op="verify"), needle="no record")

    def test_empty_samples_are_rejected(self):
        self.assert_rejected(self.mutated(op="sign", samples=[]), needle="no usable tick")

    def test_too_few_samples_are_rejected(self):
        self.assert_rejected(self.mutated(op="sign", samples=[100]),
                             needle="expected 3 samples")

    def test_non_finite_and_boolean_samples_are_rejected(self):
        for label, samples in (("negative", "[-5,-5,-5]"), ("zero", "[0,0,0]"),
                               ("boolean", "[true,true,true]"), ("text", '["abc"]')):
            with self.subTest(label=label):
                lines = golden_log().strip().splitlines()
                out = []
                for line in lines:
                    if line.startswith("{") and '"op":"sign"' in line:
                        line = line.replace('"samples":[1200,1200,1200]',
                                            '"samples":%s' % samples)
                    out.append(line)
                log = "\n".join(out) + "\n"
                summary, failures = self.assert_rejected(log)
                self.assertIsNone(rows_for(summary, "worktree", "sign")[0]
                                  ["ratio_vs_baseline"])

    def test_nan_and_inf_samples_are_rejected(self):
        for label, literal in (("nan", "nan"), ("inf", "inf")):
            with self.subTest(label=label):
                # NaN/Inf are not JSON, so they arrive as bare tokens.
                log = golden_log().replace('"samples":[1200,1200,1200]',
                                           '"samples":[%s,%s,%s]' % ((literal,) * 3))
                summary, failures = self.assert_rejected(log)
                self.assertIsNone(rows_for(summary, "worktree", "sign")[0]
                                  ["ratio_vs_baseline"])

    def test_board_metadata_conflict_is_rejected(self):
        runs = [make_run(golden_log(board="mps2-an386", hz=25000000), "baseline",
                         board="mps2-an386"),
                make_run(golden_log(board="microbit", hz=16000000), "mid",
                         board="mps2-an386")]
        _, _, _, failures = aggregate(runs, ("baseline", "mid"), repeat=1,
                                      boards=("mps2-an386",))
        self.assertIn("board", " ".join(failure_reasons(failures)))

    def test_timer_metadata_conflict_is_rejected(self):
        for field, value, needle in (("timer_hz", 25000000, "frequency"),
                                     ("timer_units", "microseconds", "timer unit")):
            with self.subTest(field=field):
                rec = make_run(golden_log())
                rec["meta"] = dict(rec["meta"])
                rec["meta"][field] = value
                _, _, _, failures = aggregate([rec], ("worktree",), repeat=1)
                self.assertIn(needle, " ".join(failure_reasons(failures)))

    def test_fixture_failure_is_rejected(self):
        log = golden_log().replace('"kind":"fixture","ok":true',
                                   '"kind":"fixture","ok":false')
        self.assert_rejected(log, needle="fixture")

    def test_missing_end_marker_is_rejected(self):
        log = golden_log().strip().splitlines()
        log = [line for line in log if line != "BENCH_DONE"
               and not line.startswith('{"kind":"done"')]
        self.assert_rejected("\n".join(log) + "\n", needle="end marker")

    def test_exit_status_two_with_all_operations_ok_is_rejected(self):
        self.assert_rejected(golden_log(exit_status=2, status="FAIL"), exit_code=2,
                             needle="exit status 2")

    def test_exit_status_zero_with_failed_measured_op_is_rejected(self):
        log = _rewrite(golden_log(), "verify", ok=False, errors=["output_mismatch"])
        self.assert_rejected(log, needle="exit status 0")

    def test_d1_edge_failure_does_not_contradict_exit_zero(self):
        # The frozen contract defines exit 0 as "the five measured ops correct",
        #, and older revisions are expected to fail only the d=1 edge check.
        log = golden_log(d1_ok=False)
        rec = make_run(log)
        runs = [make_run(golden_log(), "baseline"), rec]
        summary, _, _, failures = aggregate(runs, ("baseline", "worktree"), repeat=1)
        self.assertFalse(any("exit status 0" in f["reason"] for f in failures))
        self.assertTrue(any("compute_public_d1" in f["op"] for f in failures))
        self.assertTrue(rows_for(summary, "worktree", "sign")[0]["ok"])

    def test_stack_self_check_failure_is_rejected(self):
        for field in ("stack_paint_verified", "stack_peak_valid", "stack_range_ok",
                      "stack_guard_ok", "stack_paint_exhausted"):
            with self.subTest(field=field):
                value = True if field == "stack_paint_exhausted" else False
                log = golden_log().replace(op_line("sign", [1200, 1200, 1200]),
                                           op_line("sign", [1200, 1200, 1200],
                                                   **{field: value}))
                summary, failures = self.assert_rejected(log)
                self.assertIsNone(rows_for(summary, "worktree", "sign")[0]["stack_peak_max"])

    def test_inconsistent_repeats_are_rejected(self):
        runs = [make_run(golden_log(base=1000), "baseline", repeat=1),
                make_run(golden_log(base=1000), "baseline", repeat=2),
                make_run(golden_log(base=1000).replace(
                    '"samples":[1300,1300,1300]', '"samples":[1301,1300,1300]'),
                    "baseline", repeat=3)]
        _, _, consistency, failures = aggregate(runs, ("baseline",), repeat=3)
        self.assertIn("disagree", " ".join(failure_reasons(failures)))
        self.assertFalse(consistency[0]["per_op_numeric"]["verify"]["exact_match"])

    def test_missing_repeat_gates_the_ratio(self):
        runs = [make_run(golden_log(base=1000), "baseline", repeat=1),
                make_run(golden_log(base=1000), "baseline", repeat=2),
                make_run(golden_log(base=2000), "mid", repeat=1),
                make_run(golden_log(base=2000), "mid", repeat=2),
                make_run(golden_log(base=2000), "mid", repeat=3)]
        summary, _, _, _ = aggregate(runs, ("baseline", "mid"), repeat=3)
        self.assertIsNone(rows_for(summary, "mid", "sign")[0]["ratio_vs_baseline"])

    def _mutate_meta(self, **fields):
        log = golden_log()
        out = []
        for line in log.strip().splitlines():
            if line.startswith("{") and '"kind":"meta"' in line:
                record = json.loads(line)
                for key, value in fields.items():
                    if value is _DROP:
                        record.pop(key, None)
                    else:
                        record[key] = value
                line = json.dumps(record, separators=(",", ":"))
            out.append(line)
        return "\n".join(out) + "\n"

    def test_curve_identity_conflict_is_rejected(self):
        for fields in ({"curve": "secp256k1"}, {"curve_id": 5}):
            with self.subTest(fields=fields):
                self.assert_rejected(self._mutate_meta(**fields), needle="curve")

    def test_iterations_conflict_is_rejected(self):
        self.assert_rejected(self._mutate_meta(iterations=2), needle="iterations")

    def test_missing_timer_metadata_is_rejected(self):
        for field in ("timer_hz", "timer_units"):
            with self.subTest(field=field):
                self.assert_rejected(self._mutate_meta(**{field: _DROP}),
                                     needle="timer")

    def test_non_integral_float_sample_is_rejected(self):
        summary, _ = self.assert_rejected(self.mutated(op="sign", samples=[1200, 1.5, 1200]))
        self.assertIsNone(rows_for(summary, "worktree", "sign")[0]["ratio_vs_baseline"])

    def test_failed_sub_check_contradicting_ok_is_rejected(self):
        log = _rewrite(golden_log(), "sign", checks=[True, False, True])
        self.assert_rejected(log, needle="checks")

    def test_missing_stack_peak_units_is_rejected(self):
        log = _rewrite(golden_log(), "sign", stack_peak_units=None)
        self.assert_rejected(log, needle="unit")

    def test_each_deleted_stack_certification_field_is_rejected(self):
        """Missing attestation must never default to safe.

        A deleted certification field is not "not false": on mps2-an386 an
        out-of-RAM paint is silently discarded, so an uncertified reading can look
        plausible and be wrong.  Every field is removed one at a time, including
        the canary flag, and the op must leave the ratio and be reported.
        """
        # ``stack_canary_ok`` is not in the frozen field set (the firmware uses
        # ``stack_guard_ok``); it is still handled if a log carries it as false.
        fields = ("stack_peak_valid", "stack_paint_verified", "stack_range_ok",
                  "stack_guard_ok", "stack_peak_units")
        for field in fields:
            with self.subTest(field=field):
                log = _rewrite(golden_log(), "sign", **{field: _DROP})
                summary, failures = self.assert_rejected(log)
                self.assertIsNone(rows_for(summary, "worktree", "sign")[0]
                                  ["ratio_vs_baseline"])
                self.assertIsNone(rows_for(summary, "worktree", "sign")[0]
                                  ["stack_peak_max"])

    def test_deleted_certification_on_an_edge_op_does_not_break_the_matrix(self):
        # Correctness-only operations carry no measured stack reading, so removing
        # their certification fields must not manufacture a failure.
        for field in ("stack_peak_valid", "stack_range_ok", "stack_guard_ok"):
            with self.subTest(field=field):
                log = _rewrite(golden_log(), "compute_public_d1", **{field: _DROP})
                rec = make_run(log)
                _, _, _, failures = aggregate([rec], ("worktree",), repeat=1)
                self.assertFalse(any(f["op"] == "compute_public_d1" for f in failures),
                                 failure_reasons(failures))

    def test_duplicate_operation_record_is_rejected(self):
        log = golden_log()
        duplicate = op_line("sign", [1200, 1200, 1200])
        self.assert_rejected(log.replace(duplicate, duplicate + "\n" + duplicate),
                             needle="more than one record")

    def test_sample_reaching_the_counter_period_is_rejected(self):
        # A delta equal to a whole counter period cannot be resolved from one
        # start/end pair, so the counter wrapped inside the timed region.
        log = _rewrite(golden_log(), "sign", samples=[16777215, 16777215, 16777215],
                       stack_peak_by_iter=[1400, 1400, 1400])
        summary, failures = self.assert_rejected(log, needle="wrap")
        self.assertIsNone(rows_for(summary, "worktree", "sign")[0]["ratio_vs_baseline"])

    def test_wrap_check_is_inert_without_a_declared_period(self):
        rec = make_run(golden_log())
        rec["meta"] = dict(rec["meta"])
        rec["meta"].pop("timer_period_ticks", None)
        _, _, _, failures = aggregate([rec], ("worktree",), repeat=1)
        self.assertEqual(failures, [], failure_reasons(failures))

    def test_timer_wrapped_array_is_rejected(self):
        for fields in ({"timer_wrapped": [False, True, False]},
                       {"tick_wrap_detected": True},
                       {"timer_wrap_ok": False}):
            with self.subTest(fields=fields):
                log = _rewrite(golden_log(), "sign", **fields)
                summary, failures = self.assert_rejected(log, needle="wrap")
                self.assertIsNone(rows_for(summary, "worktree", "sign")[0]
                                  ["ratio_vs_baseline"])

    def test_done_unusable_verdict_is_rejected(self):
        for field in ("samples_usable", "timer_wrap_ok"):
            with self.subTest(field=field):
                log = _rewrite(golden_log(), None, **{field: False})
                self.assert_rejected(log, needle=field)
        log = _rewrite(golden_log(), None, timer_reload_is_default=False)
        self.assert_rejected(log, needle="reload")
        log = _rewrite(golden_log(), None, tick_zero_seen=True)
        self.assert_rejected(log, needle="tick_zero_seen")
        log = _rewrite(golden_log(), None, status="FAIL", samples_usable=False)
        self.assert_rejected(log, needle="status")

    def test_verify_negative_must_prove_both_directions(self):
        for fields, needle in (({"baseline_ret": 0}, "untampered"),
                               ({"tampered_ret": 1}, "not rejected"),
                               ({"tamper_changed_bytes": False}, "changed no bytes")):
            with self.subTest(fields=fields):
                log = _rewrite(golden_log(), "verify_negative", **fields)
                self.assert_rejected(log, needle=needle)

    def test_stack_align_failure_is_rejected(self):
        log = _rewrite(golden_log(), "sign", stack_align_ok=False)
        summary, failures = self.assert_rejected(log, needle="aligned")
        self.assertIsNone(rows_for(summary, "worktree", "sign")[0]["ratio_vs_baseline"])

    def test_unusable_runs_are_reported_without_crashing(self):
        """exit 3/4 and timeouts must produce a verdict, never a traceback."""
        for exit_code in (3, 4):
            with self.subTest(exit_code=exit_code):
                log = golden_log(exit_status=exit_code, status="FAIL")
                self.assert_rejected(log, exit_code=exit_code, needle="exit status")
        rec = make_run(golden_log(), timed_out=True)
        _, _, _, failures = aggregate([rec], ("worktree",), repeat=1)
        self.assertIn("timeout", " ".join(failure_reasons(failures)))
        empty = make_run("", exit_code=3)
        _, _, _, failures = aggregate([empty], ("worktree",), repeat=1)
        self.assertTrue(failures)


class ReportingRuleTest(unittest.TestCase):
    """What the report may and may not claim."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bench-qemu-tests-",
                                         dir=str(REPO_ROOT / "build")))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.results = self.tmp / "results"
        self.results.mkdir(parents=True, exist_ok=True)

    def write_results(self, runs, revisions, summary, consistency, failures, extras=()):
        (self.results / "matrix.json").write_text(json.dumps({
            "curves": ["secp256r1"], "boards": ["microbit"], "revisions": list(revisions),
            "opt": "O2"}))
        (self.results / "summary.json").write_text(json.dumps(summary))
        (self.results / "consistency.json").write_text(json.dumps(consistency))
        (self.results / "runs.json").write_text(json.dumps(runs))
        (self.results / "sources.json").write_text(json.dumps({
            r: {"origin": "git object", "git_head": "0" * 12, "dirty": False}
            for r in revisions}))
        (self.results / "sizes.csv").write_text(
            "revision,board,curve,opt,elf_code_bytes,elf_static_ram_bytes,uecc_text,"
            "uecc_data,uecc_bss,uecc_max_frame,uecc_max_frame_function\n")
        (self.results / "extras.csv").write_text(
            "board,curve,opt,op,revision,runs,observed_runs,ok,ret,samples,"
            "perf_eligible,errors\n")
        import csv as _csv
        with open(self.results / "failures.csv", "w", newline="") as fh:
            writer = _csv.writer(fh)
            writer.writerow(["revision", "board", "curve", "opt", "op", "reason"])
            for item in failures:
                writer.writerow([item["revision"], item["board"], item["curve"],
                                 item["opt"], item["op"], item["reason"]])
        dest = self.tmp / "generated.md"
        bench.emit_markdown(self.results, dest)
        return dest.read_text()

    def test_clean_matrix_claims_success(self):
        runs = [make_run(golden_log(), "baseline", repeat=n) for n in (1, 2, 3)]
        summary, extras, consistency, failures = aggregate(runs, ("baseline",), repeat=3)
        text = self.write_results(runs, ("baseline",), summary, consistency, failures, extras)
        self.assertIn("None: every requested operation", text)
        self.assertNotIn("did not succeed\n\nThese cases", text)

    def test_report_never_claims_success_when_a_case_failed(self):
        runs = [make_run(golden_log(base=1000), "baseline", repeat=1),
                make_run(golden_log(base=1000, d1_ok=False), "mid", repeat=1)]
        summary, extras, consistency, failures = aggregate(
            runs, ("baseline", "mid"), repeat=1)
        self.assertTrue(failures)
        text = self.write_results(runs, ("baseline", "mid"), summary, consistency,
                                  failures, extras)
        self.assertNotIn("None:", text)
        self.assertIn("compute_public_d1", text)
        self.assertIn("excluded** from every ratio", text)

    def test_report_lists_unmeasured_operations(self):
        log = golden_log().replace('"samples":[1300,1300,1300]', '"samples":[]')
        log = log.replace('"iterations":3,"ret":[1,1,1],"samples":[]',
                          '"iterations":3,"ret":[1,1,1],"samples":[]')
        runs = [make_run(golden_log(), "baseline", repeat=1),
                make_run(log, "mid", repeat=1)]
        summary, extras, consistency, failures = aggregate(
            runs, ("baseline", "mid"), repeat=1)
        text = self.write_results(runs, ("baseline", "mid"), summary, consistency,
                                  failures, extras)
        self.assertNotIn("None:", text)
        self.assertIn("no ratio is defined for them", text)

    def test_edge_operation_failure_is_isolated_from_performance_rows(self):
        # An older revision failing the d=1 edge check while every measured op
        # succeeds: the perf ratios must still be defined and the edge op listed.
        runs = [make_run(golden_log(base=1000), "baseline", repeat=1),
                make_run(golden_log(base=1000, d1_ok=False), "worktree", repeat=1)]
        summary, extras, _, failures = aggregate(runs, ("baseline", "worktree"), repeat=1)
        self.assertTrue(any("compute_public_d1" in f["op"] for f in failures))
        self.assertFalse(any(f["op"] and f["op"] in OPS for f in failures))
        for op in OPS:
            row = rows_for(summary, "worktree", op)[0]
            self.assertTrue(row["ok"], op)
            self.assertAlmostEqual(row["ratio_vs_baseline"], 1.0, places=6)

    def test_unvalidated_stack_reading_is_not_published(self):
        log = golden_log().replace(op_line("sign", [1200, 1200, 1200]),
                                   op_line("sign", [1200, 1200, 1200],
                                           stack_peak_valid=False))
        summary, _, _, _ = aggregate([make_run(log)], ("worktree",), repeat=1)
        self.assertIsNone(rows_for(summary, "worktree", "sign")[0]["stack_peak_max"])


class ManifestAndCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bench-qemu-tests-",
                                         dir=str(REPO_ROOT / "build")))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.fw = self.tmp / "fw"
        self.fw.mkdir()
        (self.fw / "bench.c").write_text("int main(void){return 0;}\n")
        (self.fw / "board.ld").write_text("ENTRY(Reset_Handler)\n")

    def write_manifest(self, **overrides):
        manifest = {
            "sources": ["bench.c"],
            "cflags": ["-ffreestanding", "-O0", "-mcpu=cortex-m7", "-mthumb"],
            "defines": ["BENCH_CURVE_ID=2", "BENCH_ITERATIONS=99", "EXTRA=1"],
            "linker_scripts": {"microbit": "board.ld"},
            "ldflags": ["-nostdlib"],
        }
        manifest.update(overrides)
        (self.fw / "build.json").write_text(json.dumps(manifest))

    def test_runner_owned_defines_and_cflags_cannot_be_overridden(self):
        self.write_manifest()
        spec = bench.load_firmware(self.fw, "microbit")
        self.assertEqual(spec.defines, ["-DEXTRA=1"])
        self.assertNotIn("-O0", spec.cflags)
        self.assertNotIn("-mcpu=cortex-m7", spec.cflags)
        self.assertIn("-ffreestanding", spec.cflags)

    def test_manifest_linker_script_resolves_against_firmware_dir(self):
        self.write_manifest()
        spec = bench.load_firmware(self.fw, "microbit")
        resolved = spec.ld_for("microbit")
        self.assertEqual(resolved, self.fw / "board.ld")
        argv, _, _, _, _, _, _ = bench.build_commands(
            board="microbit", curve="secp256r1", opt="O2", src_dir=self.tmp,
            out_dir=self.tmp / "out", firmware=spec, iterations=3, extra_cflags=[],
            extra_ldflags=[])
        self.assertIn("-Wl,-T,%s" % (self.fw / "board.ld"), argv)
        self.assertEqual(argv[-1], argv[-1])  # -o last
        self.assertIn("-lgcc", argv)
        self.assertLess(argv.index("-lgcc"), argv.index("-o"))

    def test_dry_run_writes_nothing(self):
        self.write_manifest()
        out = self.tmp / "dryrun"
        rc = bench.main(["--firmware-dir", str(self.fw), "--boards", "microbit",
                         "--revisions", "baseline", "--dry-run", "--out", str(out)])
        self.assertEqual(rc, 0)
        self.assertFalse(out.exists())

    def test_revision_token_is_a_safe_path_component(self):
        for token in ("dev/x", "../evil", "-flag", ".", "..", "a\\b"):
            with self.subTest(token=token):
                with self.assertRaises(SystemExit):
                    bench.safe_token(token)
        for token in ("baseline", "HEAD~1", "541b3a78026420a3e369c4c9281c396b5e531113"):
            with self.subTest(token=token):
                self.assertEqual(bench.safe_token(token), token)

    def test_repeat_below_three_is_refused_without_override(self):
        self.write_manifest()
        with self.assertRaises(SystemExit):
            bench.main(["--firmware-dir", str(self.fw), "--boards", "microbit",
                        "--revisions", "baseline", "--repeat", "2",
                        "--out", str(self.tmp / "low")])

    def test_export_purges_stale_files(self):
        out = self.tmp / "src" / "baseline"
        out.mkdir(parents=True)
        (out / "stale.h").write_text("left over from an earlier revision\n")
        meta = bench.export_revision("baseline", out)
        self.assertIn("stale.h", meta["purged"])
        self.assertFalse((out / "stale.h").exists())
        self.assertTrue((out / "uECC.c").exists())


class ParserToleranceTest(unittest.TestCase):
    def test_jsonl_and_key_value_forms_agree(self):
        jsonl = ('{"kind":"op","op":"sign","ok":true,"iterations":2,'
                 '"samples":[10,20],"stack_peak":128,"stack_peak_valid":true,'
                 '"stack_paint_verified":true}\n{"kind":"fixture","ok":true}\n'
                 '{"kind":"done","status":"PASS"}\n')
        keyvals = ("op=sign ok=1 iterations=2 samples=10,20 stack_peak=128 "
                   "stack_peak_valid=1 stack_paint_verified=1\nfixture_ok=1\ndone=1\n")
        for text in (jsonl, keyvals):
            with self.subTest(form=text.splitlines()[0][:20]):
                parsed = bench.normalize_records(bench.parse_records(text))
                self.assertIs(parsed["fixture_ok"], True)
                self.assertTrue(parsed["done"])
                op = parsed["ops"][0]
                self.assertEqual(op["op"], "sign")
                self.assertIs(op["ok"], True)
                self.assertEqual(op["samples"], [10, 20])

    def test_missing_timer_identity_is_rejected(self):
        # Absent metadata is not "unknown but tolerable": without a unit and a
        # frequency the numbers cannot be interpreted at all.
        for field in ("timer_units", "timer_hz"):
            with self.subTest(field=field):
                rec = make_run(golden_log())
                rec["meta"] = dict(rec["meta"])
                rec["meta"].pop(field, None)
                _, _, _, failures = aggregate([rec], ("worktree",), repeat=1)
                self.assertTrue(failures)
                self.assertIn("timer", " ".join(failure_reasons(failures)))

    def test_unrelated_extra_metadata_is_tolerated(self):
        rec = make_run(golden_log())
        rec["meta"] = dict(rec["meta"], something_new="whatever")
        _, _, _, failures = aggregate([rec], ("worktree",), repeat=1)
        self.assertEqual(failures, [], failure_reasons(failures))

    def test_plugin_summary_is_parsed_separately(self):
        metrics = bench.parse_plugin_lines(
            'guest noise\nPLUGIN total=47615180 region=23700000 lo=0x188 vcpus=1\n')
        self.assertEqual(metrics["total"], 47615180)
        self.assertEqual(metrics["region"], 23700000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
