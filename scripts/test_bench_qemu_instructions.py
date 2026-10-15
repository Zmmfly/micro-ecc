#!/usr/bin/env python3
"""Regression tests for `scripts/bench_qemu_instructions.py`.

Standard-library ``unittest`` only; no QEMU, cross-compiler or network access is
needed.  The suite pins the behaviour the comparison depends on: the added
``Os-lib2`` profile and the unchanged command-line defaults; ``--curve-config
single`` really disabling the other curves and the recorded identity being
checked against the compiler's macro dump; a baseline-first revision list pairing
every other revision against the baseline (including raw SHAs and ``worktree``);
the gating rules still withholding ratios; and ``--report-only`` still
reproducing the frozen ``docs/instruction-comparison.md`` byte-for-byte (skipped
when that recorded artifact is absent).

Run from the repository root::

    python3 -m unittest scripts.test_bench_qemu_instructions -v
    python3 scripts/test_bench_qemu_instructions.py
"""

import contextlib
import copy
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TOOL_PATH = REPO_ROOT / "scripts" / "bench_qemu_instructions.py"
RUNNER_PATH = REPO_ROOT / "scripts" / "bench_qemu.py"
FROZEN_RESULTS = REPO_ROOT / "build" / "instruction-comparison" / "final-r2b" / "results.json"
PUBLISHED_DOC = REPO_ROOT / "docs" / "instruction-comparison.md"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


tool = load("bench_qemu_instructions_under_test", TOOL_PATH)
bench = load("bench_qemu_runner_under_test", RUNNER_PATH)

PERF_OPS = list(tool.PERF_OPS)
EDGE_OP = tool.EDGE_OP


# --------------------------------------------------------------------------- #
# Synthetic results (no QEMU, no compiler)
# --------------------------------------------------------------------------- #

def cell_config(curve_config, curve):
    supports = {name: ("1" if (curve_config == "all" or name == curve) else "0")
                for name in tool.ALL_CURVES}
    return {
        "macros": {
            "uECC_OPTIMIZATION_LEVEL": "2", "uECC_WORD_SIZE": "4",
            "uECC_MAX_WORDS": "8", "uECC_MAX_WORDS_IN_CURVE": "8",
            "uECC_SQUARE_FUNC": "0", "uECC_ENABLE_VLI_API": "0",
            "uECC_VLI_NATIVE_LITTLE_ENDIAN": "0",
            **{"uECC_SUPPORTS_%s" % name: value for name, value in supports.items()},
        },
        "curves_compiled_in": sorted(name for name, value in supports.items()
                                     if value != "0"),
        "undefined_macros": [],
        "curve_selection_mode": ("all_supported_curves_compiled"
                                 if curve_config == "all"
                                 else "only_selected_curves_compiled"),
    }


def make_results(*, curve_config="all", revisions=("original", "opt03"),
                 tokens=None, curves=("secp256r1",), profiles=("Os-lib2",),
                 boards=("microbit", "mps2-an386"), iterations=3, repeat=3,
                 with_config=True, legacy=False):
    """A complete-enough results dict for aggregate()/write_report().

    ``legacy`` drops every configuration marker and the capture, as a results
    file written before the option would look; ``with_config=False`` keeps the
    markers but omits the macro capture, which is the configuration error the
    gate rejects.
    """
    if tokens is None:
        tokens = {rev: "%040x" % (i + 1) for i, rev in enumerate(revisions)}
    cells = []
    for board in boards:
        for curve in curves:
            for profile in profiles:
                for index, rev in enumerate(revisions):
                    value = 10000 * (index + 1)
                    operations = {op: [value + offset] * iterations
                                  for offset, op in enumerate(tool.OP_NAMES)}
                    runs = []
                    for rep in range(repeat):
                        runs.append({
                            "repeat": rep + 1, "exit_code": 0, "problems": [],
                            "windows": copy.deepcopy(operations),
                            "ops": {op: {"ok": True, "samples": iterations}
                                    for op in tool.OP_NAMES},
                            "firmware": {"fixture_ok": True, "done": True,
                                         "done_status": "PASS",
                                         "done_samples_usable": True,
                                         "reported_exit_status": 0},
                        })
                    cell = {
                        "board": board, "curve": curve, "profile": profile,
                        "revision": rev, "commit": tokens[rev], "opt": "Os",
                        "library_opt": 2,
                        "elf": str(REPO_ROOT / "build" / "does-not-exist.elf"),
                        "elf_sha256": "0" * 64,
                        "wrapper_instructions": {op: [12, 2] for op in tool.OP_NAMES},
                        "markers": [], "runs": runs,
                    }
                    if not legacy:
                        cell["curve_config"] = curve_config
                        cell["variant"] = "Os-lib2-%s" % curve_config
                    if with_config and not legacy:
                        cell["config"] = cell_config(curve_config, curve)
                    cells.append(cell)
    matrix = {"boards": list(boards), "curves": list(curves),
              "profiles": list(profiles), "revisions": list(revisions),
              "iterations": iterations, "repeat": repeat}
    if not legacy:
        matrix["curve_config"] = curve_config
    return {
        "generated_by": "scripts/bench_qemu_instructions.py",
        "revisions": dict(tokens),
        "out_root": str(REPO_ROOT / "build" / "test-out"),
        "report_doc": None,
        "toolchain": {"cc": "test-cc"},
        "matrix": matrix,
        "cells": cells, "selftest": {}, "controls": {}, "selfchecks": {},
        "sources": {rev: {"commit": token, "files": {}}
                    for rev, token in tokens.items()},
        "plugin": {"path": str(REPO_ROOT / "build" / "test.so"), "sha256": "0" * 64,
                   "source_sha256": "0" * 64, "header_dir": str(REPO_ROOT),
                   "header_sha256": "0" * 64, "build_argv": []},
        "firmware": {"patch": {"needle": "x", "replacement": "y",
                               "declaration": "z", "occurrences_replaced": 1},
                     "original": {}, "copy": {}},
    }


def rows_for(summary, revision=None, op="compute_public"):
    return [r for r in summary if r["op"] == op
            and (revision is None or r["candidate_revision"] == revision)]


def section_after(text, heading):
    """Lines of one markdown section: from ``heading`` to the next heading."""
    lines = text.splitlines()
    start = lines.index(heading)
    for index in range(start + 1, len(lines)):
        if lines[index].startswith("#"):
            return "\n".join(lines[start:index])
    return "\n".join(lines[start:])


# --------------------------------------------------------------------------- #
# Profiles, defaults, revisions
# --------------------------------------------------------------------------- #

class TestProfilesAndDefaults(unittest.TestCase):
    def test_os_lib2_profile_is_added(self):
        self.assertEqual(tool.PROFILES["Os-lib2"], ("Os", 2))

    def test_legacy_profiles_are_unchanged(self):
        self.assertEqual(tool.PROFILES["O2-lib2"], ("O2", 2))
        self.assertEqual(tool.PROFILES["O3-lib2"], ("O3", 2))
        self.assertEqual(tool.PROFILES["O3-lib4"], ("O3", 4))

    def test_old_command_line_defaults_are_preserved(self):
        args = tool.build_parser().parse_args([])
        self.assertEqual(args.curves, "secp256r1")
        self.assertEqual(args.profiles, "O2-lib2,O3-lib4")
        self.assertEqual(args.revisions, "original,opt03")
        self.assertEqual(args.iterations, 3)
        self.assertEqual(args.repeat, 3)
        self.assertIsNone(args.write_doc)

    def test_curve_config_defaults_to_all_and_only_accepts_known_modes(self):
        args = tool.build_parser().parse_args([])
        self.assertEqual(args.curve_config, "all")
        self.assertEqual(args.curve_config, tool.CURVE_CONFIGS[0])
        self.assertEqual(tool.build_parser().parse_args(
            ["--curve-config", "single"]).curve_config, "single")
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                tool.build_parser().parse_args(["--curve-config", "some"])

    def test_curves_all_expands_to_the_frozen_order(self):
        self.assertEqual(tool.expand_curves("all"), list(tool.ALL_CURVES))
        self.assertEqual(tool.expand_curves("secp256r1"), ["secp256r1"])
        self.assertEqual(tool.expand_curves(" secp256k1 , secp256r1 "),
                         ["secp256k1", "secp256r1"])
        with self.assertRaises(SystemExit):
            tool.expand_curves("secp999r1")

    def test_curve_config_single_disables_every_other_curve(self):
        defines = tool.curve_config_defines("single", "secp256r1")
        self.assertEqual(len(defines), len(tool.ALL_CURVES))
        enabled = [d for d in defines if d.endswith("=1")]
        self.assertEqual(enabled, ["-DuECC_SUPPORTS_secp256r1=1"])
        for name in tool.ALL_CURVES:
            if name != "secp256r1":
                self.assertIn("-DuECC_SUPPORTS_%s=0" % name, defines)

    def test_curve_config_all_adds_no_defines(self):
        self.assertEqual(tool.curve_config_defines("all", "secp256r1"), [])

    def test_opt10_revision_is_pinned_and_worktree_is_kept(self):
        self.assertEqual(tool.REVISIONS["compat"],
                         "4d2f412db6aecf1dd23adfa45458e5f0b4432a56")
        # 93ff395 is the OPT10 revision; the alias must not claim another name.
        self.assertEqual(tool.REVISIONS["opt10"],
                         "93ff39534fc5dcf994439ef160781d86cc142293")
        self.assertNotIn("opt11", tool.REVISIONS)
        self.assertEqual(tool.REVISIONS["worktree"], "worktree")
        # The published revisions must not be renumbered by this change.
        self.assertEqual(tool.REVISIONS["original"],
                         "541b3a78026420a3e369c4c9281c396b5e531113")
        self.assertEqual(tool.REVISIONS["opt03"],
                         "674b800a29cd58c8b12301276f716e50346fb9c1")

    def test_pinned_names_do_not_call_the_runner_resolver(self):
        calls = []

        class Stub:
            @staticmethod
            def resolve_revision(name):
                calls.append(name)
                return ("commit", "0" * 40)

        tokens = tool.resolve_revision_tokens(["compat", "opt10", "worktree"], Stub)
        self.assertEqual(tokens["compat"], tool.REVISIONS["compat"])
        self.assertEqual(tokens["opt10"], tool.REVISIONS["opt10"])
        self.assertEqual(tokens["worktree"], "worktree")
        self.assertEqual(calls, [])

    def test_unknown_names_are_resolved_by_the_frozen_runner(self):
        class Stub:
            @staticmethod
            def resolve_revision(name):
                return ("worktree", None) if name == "worktree" else ("commit", "a" * 40)

        tokens = tool.resolve_revision_tokens(["deadbeef", "workspace"], Stub)
        self.assertEqual(tokens["deadbeef"], "a" * 40)
        self.assertEqual(tokens["workspace"], "a" * 40)
        # A raw SHA goes through the same resolver, so 93ff395 can be named
        # without any alias.
        self.assertEqual(tool.resolve_revision_tokens(["93ff395"], bench)["93ff395"],
                         tool.REVISIONS["opt10"])
        # The frozen runner's own alias table still maps worktree and current.
        self.assertEqual(bench.resolve_revision("worktree"), ("worktree", None))
        kind, rev = bench.resolve_revision("current")
        self.assertEqual(kind, "commit")
        self.assertEqual(rev, tool.REVISIONS["compat"])

    def test_revision_labels_keep_published_spellings(self):
        self.assertEqual(tool.revision_label(
            "original", tool.REVISIONS["original"]), "original 541b3a7")
        self.assertEqual(tool.revision_label(
            "opt03", tool.REVISIONS["opt03"]), "OPT03 674b800")
        self.assertEqual(tool.revision_label(
            "compat", tool.REVISIONS["compat"]), "compat 4d2f412")
        self.assertEqual(tool.revision_label(
            "opt10", tool.REVISIONS["opt10"]), "opt10 93ff395")
        self.assertEqual(tool.revision_label("worktree", "worktree"), "worktree")

    def test_single_revision_is_rejected_before_any_export(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:
                tool.main(["--revisions", "opt10"])
        self.assertIn("two revisions", str(raised.exception))


# --------------------------------------------------------------------------- #
# Aggregation: baseline vs every other revision
# --------------------------------------------------------------------------- #

class TestAggregate(unittest.TestCase):
    def test_legacy_pair_keeps_its_row_slots(self):
        results = make_results()
        summary = tool.aggregate(results)
        rows = rows_for(summary)
        self.assertEqual(len(rows), len(results["matrix"]["boards"]))
        row = rows[0]
        self.assertEqual(row["base_revision"], "original")
        self.assertEqual(row["candidate_revision"], "opt03")
        self.assertEqual(row["original_samples"], [10000] * 9)
        self.assertEqual(row["opt03_samples"], [20000] * 9)
        self.assertAlmostEqual(row["ratio"], 2.0)
        self.assertTrue(row["original_consistent"] and row["opt03_consistent"])

    def test_baseline_is_paired_with_every_other_revision(self):
        results = make_results(revisions=("compat", "opt10", "worktree"),
                               tokens={"compat": tool.REVISIONS["compat"],
                                       "opt10": tool.REVISIONS["opt10"],
                                       "worktree": "worktree"})
        summary = tool.aggregate(results)
        candidates = {r["candidate_revision"] for r in rows_for(summary)}
        self.assertEqual(candidates, {"opt10", "worktree"})
        for row in rows_for(summary):
            self.assertEqual(row["base_revision"], "compat")
            self.assertIsNotNone(row["ratio"])

    def test_correctness_only_row_never_gets_a_ratio(self):
        results = make_results()
        summary = tool.aggregate(results)
        edge = [r for r in summary if r["op"] == EDGE_OP]
        self.assertTrue(edge)
        for row in edge:
            self.assertIsNone(row["ratio"])
            self.assertIsNone(row["delta_pct"])
            self.assertTrue(row["correctness_only"])
            self.assertIn("correctness-only", "; ".join(row["gate_reasons"]))

    def test_inconsistent_repeat_withholds_the_ratio(self):
        results = make_results(repeat=2)
        cell = [c for c in results["cells"]
                if c["revision"] == "opt03" and c["board"] == "microbit"][0]
        cell["runs"][1]["windows"]["compute_public"] = [999999] * 3
        summary = tool.aggregate(results)
        row = [r for r in rows_for(summary)
               if r["board"] == "microbit"][0]
        self.assertIsNone(row["ratio"])
        self.assertFalse(row["opt03_consistent"])
        self.assertIn("not consistent", "; ".join(row["gate_reasons"]))

    def test_problem_run_invalidates_its_cell(self):
        results = make_results()
        cell = [c for c in results["cells"]
                if c["revision"] == "original" and c["board"] == "microbit"][0]
        cell["runs"][0]["problems"] = ["injected"]
        summary = tool.aggregate(results)
        row = [r for r in rows_for(summary) if r["board"] == "microbit"][0]
        self.assertIsNone(row["ratio"])
        self.assertIn("missing/invalid repeat", "; ".join(row["gate_reasons"]))

    def test_single_revision_matrix_has_no_ratio(self):
        results = make_results(revisions=("opt10",), tokens={"opt10": "b" * 40})
        summary = tool.aggregate(results)
        self.assertEqual(summary, [])

    def test_cli_rejects_empty_axes_and_duplicate_entries(self):
        cases = [(["--boards", ""], "--boards"),
                 (["--curves", ""], "--curves"),
                 (["--profiles", ""], "--profiles"),
                 (["--revisions", "compat,compat"], "--revisions"),
                 (["--boards", "microbit,microbit"], "--boards")]
        for argv, flag in cases:
            with self.subTest(argv=argv):
                with contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as raised:
                        tool.main(argv)
                self.assertIn(flag, str(raised.exception))


class TestCellSetGate(unittest.TestCase):
    """The matrix product must be fully present, unique and unsurprising."""

    REVISIONS = ("compat", "opt10", "worktree")
    TOKENS = {"compat": tool.REVISIONS["compat"],
              "opt10": tool.REVISIONS["opt10"], "worktree": "worktree"}

    def three_revision_results(self):
        return make_results(revisions=self.REVISIONS, tokens=self.TOKENS)

    def test_complete_matrix_has_no_cell_set_problems(self):
        results = self.three_revision_results()
        self.assertEqual(tool.cell_set_problems(results), [])
        gates = tool.evaluate_gates(results, tool.aggregate(results))
        self.assertEqual(gates["cell_set"], [])
        self.assertFalse(tool.gates_failed(gates))

    def test_missing_cell_fails_even_when_aggregate_skips_it(self):
        results = self.three_revision_results()
        results["cells"] = [c for c in results["cells"]
                            if not (c["board"] == "microbit"
                                    and c["revision"] == "worktree")]
        summary = tool.aggregate(results)
        # aggregate silently loses that comparison ...
        self.assertEqual({r["candidate_revision"] for r in summary
                          if r["board"] == "microbit"}, {"opt10"})
        # ... but the missing cell is reported and fails the run
        gates = tool.evaluate_gates(results, summary)
        self.assertTrue(gates["cell_set"])
        self.assertIn("cell is missing", gates["cell_set"][0])
        self.assertTrue(tool.gates_failed(gates))
        # and the rendered report states the gate instead of omitting the row
        results["summary"] = summary
        out = Path(tempfile.mkdtemp()) / "report.md"
        tool.write_report(out, results, summary, [])
        text = out.read_text()
        self.assertIn("- cell-set problems: 1", text)
        self.assertIn("any matrix cell is missing, duplicated or unexpected", text)

    def test_duplicated_cell_is_a_problem(self):
        results = self.three_revision_results()
        results["cells"].append(copy.deepcopy(results["cells"][0]))
        problems = tool.cell_set_problems(results)
        self.assertTrue(problems)
        self.assertIn("duplicated cell (2 entries)", problems[0])
        self.assertTrue(tool.gates_failed(
            tool.evaluate_gates(results, tool.aggregate(results))))

    def test_unexpected_cell_is_a_problem(self):
        results = self.three_revision_results()
        cell = copy.deepcopy(results["cells"][0])
        cell["revision"] = "not-in-the-matrix"
        results["cells"].append(cell)
        problems = tool.cell_set_problems(results)
        self.assertTrue(problems)
        self.assertIn("not part of the recorded matrix", problems[0])


# --------------------------------------------------------------------------- #
# Configuration identity
# --------------------------------------------------------------------------- #

class TestConfigIdentity(unittest.TestCase):
    def test_single_cell_that_compiled_all_curves_is_a_problem(self):
        results = make_results(curve_config="single")
        problems = tool.config_identity_problems(results)
        # The synthetic helper always records the honest set, so invert one cell
        # to prove the check rejects a single cell that really built all curves.
        self.assertEqual(problems, [])
        results["cells"][0]["config"]["curves_compiled_in"] = sorted(tool.ALL_CURVES)
        problems = tool.config_identity_problems(results)
        self.assertTrue(problems)
        self.assertIn("curve_config=single", problems[0])

    def test_all_cell_that_compiled_one_curve_is_a_problem(self):
        results = make_results(curve_config="all")
        self.assertEqual(tool.config_identity_problems(results), [])
        results["cells"][0]["config"]["curves_compiled_in"] = ["secp256r1"]
        problems = tool.config_identity_problems(results)
        self.assertTrue(problems)
        self.assertIn("curve_config=all", problems[0])

    def test_legacy_cells_without_any_marker_are_not_guessed(self):
        results = make_results(legacy=True)
        self.assertIsNone(tool.config_identity(results["cells"][0]))
        self.assertEqual(tool.config_identity_problems(results), [])
        # A legacy cell keeps its ratio: unknown is not an error.
        self.assertIsNotNone(rows_for(tool.aggregate(results))[0]["ratio"])

    def test_new_format_cell_without_a_capture_is_a_problem(self):
        # The matrix declares a curve_config but the cell has no macro capture:
        # silently treating that as unknown would publish an unverified identity.
        results = make_results(with_config=False)
        problems = tool.config_identity_problems(results)
        self.assertTrue(problems)
        self.assertIn("no recorded macro capture", problems[0])
        row = rows_for(tool.aggregate(results))[0]
        self.assertIsNone(row["ratio"])
        self.assertIn("configuration", "; ".join(row["gate_reasons"]))

    def test_cell_marker_alone_declares_the_configuration(self):
        results = make_results(with_config=False)
        results["matrix"].pop("curve_config")  # only the cell declares it
        self.assertTrue(tool.config_identity_problems(results))

    def test_configuration_mismatch_withholds_the_ratio(self):
        results = make_results(curve_config="single")
        broken = results["cells"][0]
        broken["config"]["curves_compiled_in"] = sorted(tool.ALL_CURVES)
        summary = tool.aggregate(results)
        affected = [r for r in summary if r["board"] == broken["board"]]
        self.assertTrue(affected)
        for row in affected:
            self.assertIsNone(row["ratio"])
            self.assertIn("configuration", " ".join(row["gate_reasons"]))
        # the other board's comparison uses untouched cells and keeps its ratio
        other = [r for r in summary if r["board"] != broken["board"]
                 and r["op"] in PERF_OPS]
        self.assertTrue(other)
        self.assertTrue(all(r["ratio"] is not None for r in other))

    def test_missing_capture_fails_the_run_gate(self):
        results = make_results(with_config=False)
        summary = tool.aggregate(results)
        gates = tool.evaluate_gates(results, summary)
        self.assertTrue(gates["config_identity"])
        self.assertTrue(tool.gates_failed(gates))

    def test_failed_capture_is_a_problem(self):
        results = make_results(curve_config="single")
        results["cells"][0]["config"] = {"error": "preprocess failed"}
        problems = tool.config_identity_problems(results)
        self.assertTrue(problems)
        self.assertIn("preprocess failed", problems[0])

    def test_gates_include_the_config_identity(self):
        results = make_results(curve_config="single")
        summary = tool.aggregate(results)
        gates = tool.evaluate_gates(results, summary)
        self.assertIn("config_identity", gates)
        self.assertEqual(gates["config_identity"], [])
        results["cells"][0]["config"]["curves_compiled_in"] = sorted(tool.ALL_CURVES)
        summary = tool.aggregate(results)
        gates = tool.evaluate_gates(results, summary)
        self.assertTrue(tool.gates_failed(gates))


# --------------------------------------------------------------------------- #
# Report rendering
# --------------------------------------------------------------------------- #

class TestReportRendering(unittest.TestCase):
    def render(self, results):
        summary = tool.aggregate(results)
        results["summary"] = summary
        out = Path(tempfile.mkdtemp()) / "report.md"
        tool.write_report(out, results, summary, [])
        return out.read_text(), summary

    def test_single_curve_run_is_never_described_as_all(self):
        results = make_results(curve_config="single", curves=("secp256r1",))
        text, _ = self.render(results)
        self.assertIn("--curves secp256r1", text)
        self.assertIn("--curve-config single", text)
        self.assertNotIn("--curves all", text)
        self.assertIn("curve_config=single", text)
        self.assertIn("no cell of this report is an all-curve build", text)

    def test_single_measured_curve_with_all_config_is_not_reported_as_all(self):
        # --curve-config all still means every curve is compiled in, but the
        # measured set is one curve and the written command must say so.
        results = make_results(curve_config="all", curves=("secp256r1",))
        text, _ = self.render(results)
        self.assertIn("--curves secp256r1", text)
        self.assertNotIn("--curves all", text)
        self.assertIn("| all | secp160r1,", text)

    def test_effective_macros_are_rendered_for_recorded_cells(self):
        results = make_results(curve_config="single", with_config=True)
        text, _ = self.render(results)
        self.assertIn("### Effective compile configuration (recorded macros)", text)
        self.assertIn("| single | secp256r1 |", text)
        self.assertIn("uECC_VLI_NATIVE_LITTLE_ENDIAN", text)
        self.assertIn("Every recorded cell matches its `curve_config`", text)

    def test_legacy_results_without_a_capture_add_no_config_section(self):
        results = make_results(legacy=True)
        text, _ = self.render(results)
        self.assertNotIn("Effective compile configuration", text)
        self.assertNotIn("Configuration identity", text)
        self.assertNotIn("curve_config=", text)

    def test_missing_capture_is_reported_and_ratios_are_gated(self):
        results = make_results(with_config=False)
        text, summary = self.render(results)
        self.assertIn("Configuration identity problems (this run fails):", text)
        self.assertIn("no recorded macro capture", text)
        self.assertIn("not reported", text)
        perf = [r for r in summary if r["op"] in PERF_OPS]
        self.assertTrue(perf)
        for row in perf:
            self.assertIsNone(row["ratio"])
            self.assertIn("configuration error", "; ".join(row["gate_reasons"]))

    def test_new_pair_is_labelled_from_the_matrix(self):
        results = make_results(revisions=("compat", "opt10"),
                               tokens={"compat": tool.REVISIONS["compat"],
                                       "opt10": tool.REVISIONS["opt10"]})
        text, _ = self.render(results)
        self.assertIn("# Guest-instruction comparison: compat 4d2f412 "
                      "vs opt10 93ff395", text)
        self.assertIn("| board | curve | op | compat | opt10 | ratio | delta | "
                      "consistent |", text)
        self.assertIn("`ratio = opt10 / compat`", text)
        self.assertIn("--revisions compat,opt10", text)
        self.assertNotIn("OPT03", text)
        self.assertNotIn("541b3a7", text)
        # A two-revision matrix has one candidate: no per-candidate sub-table.
        self.assertNotIn("#### candidate", text)

    def test_three_revision_report_separates_candidates(self):
        results = make_results(revisions=("compat", "opt10", "worktree"),
                               tokens={"compat": tool.REVISIONS["compat"],
                                       "opt10": tool.REVISIONS["opt10"],
                                       "worktree": "worktree"})
        text, _ = self.render(results)
        self.assertIn("#### candidate opt10 93ff395", text)
        self.assertIn("#### candidate worktree", text)
        self.assertIn("`ratio = <candidate> / compat`", text)
        opt10_block = section_after(text, "#### candidate opt10 93ff395")
        worktree_block = section_after(text, "#### candidate worktree")
        self.assertIn("| 20000 |", opt10_block)
        self.assertNotIn("30000", opt10_block)
        self.assertIn("| 30000 |", worktree_block)
        self.assertNotIn("20000", worktree_block)
        # the per-board range tables are separated the same way
        self.assertIn("### Ratio range per board (candidate opt10 93ff395)", text)
        self.assertIn("### Ratio range per board (candidate worktree)", text)

    def test_legacy_pair_keeps_published_labels(self):
        results = make_results(tokens={"original": tool.REVISIONS["original"],
                                      "opt03": tool.REVISIONS["opt03"]})
        text, _ = self.render(results)
        self.assertIn("# Guest-instruction comparison: original 541b3a7 "
                      "vs OPT03 674b800", text)
        self.assertIn("| board | curve | op | original | OPT03 | ratio | "
                      "delta | consistent |", text)
        self.assertIn("`ratio = OPT03 / original`", text)

    def test_full_curve_matrix_advertises_itself_as_all(self):
        results = make_results(curves=tool.ALL_CURVES)
        text, _ = self.render(results)
        self.assertIn("--curves all", text)
        self.assertNotIn("--curve-config", text)

    def test_gated_row_render_still_shows_the_reason(self):
        results = make_results()
        cell = [c for c in results["cells"]
                if c["revision"] == "opt03" and c["board"] == "microbit"][0]
        cell["runs"][0]["problems"] = ["injected"]
        text, _ = self.render(results)
        self.assertIn("not reported", text)
        self.assertIn("opt03 cell has a missing/invalid repeat", text)


# --------------------------------------------------------------------------- #
# Frozen-document compatibility (needs the recorded artifacts)
# --------------------------------------------------------------------------- #

@unittest.skipUnless(FROZEN_RESULTS.is_file() and PUBLISHED_DOC.is_file(),
                     "frozen instruction-comparison artifacts are not present")
class TestFrozenDocumentRegeneration(unittest.TestCase):
    def test_report_only_reproduces_the_published_document(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "regen.md"
            proc = subprocess.run(
                [sys.executable, str(TOOL_PATH),
                 "--report-only", str(FROZEN_RESULTS),
                 "--write-doc", str(out)],
                cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=600)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(out.read_text(), PUBLISHED_DOC.read_text())

    def test_report_only_keeps_the_frozen_row_semantics(self):
        data = json.loads(FROZEN_RESULTS.read_text())
        summary = tool.aggregate(data)
        rows = [r for r in summary if r["op"] == "compute_public"]
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(row["base_revision"], "original")
            self.assertEqual(row["candidate_revision"], "opt03")
            self.assertIsNotNone(row["ratio"])
        # The historical results file carries no macro capture, so the new
        # identity gate must not invent one.
        self.assertEqual(tool.config_identity_problems(data), [])
        self.assertEqual(data["matrix"].get("curve_config"), None)
        self.assertEqual(tool.revision_label("original", data["revisions"]["original"]),
                         "original 541b3a7")


if __name__ == "__main__":
    unittest.main(verbosity=2)
