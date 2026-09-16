#!/usr/bin/env python3
"""Pair successful bench_qemu results against an explicit pre-optimization SHA.

Offline only: never rebuilds/runs firmware or uses ratio_vs_baseline (which has
historical semantics in bench_qemu). Writes exact paired JSON and Markdown.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess


OPS = ("compute_public", "shared_secret", "sign", "verify", "make_key")
KEY = ("board", "curve", "compiler_opt", "library_opt", "curve_config")


def identity(row):
    return tuple(str(row[k]) for k in KEY)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def change(before, after):
    delta = after - before
    percent = 100 * delta / before if before else 0
    return f"{before}→{after} ({delta:+d}, {percent:+.2f}%)"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", nargs="+", type=Path)
    parser.add_argument("--before", required=True)
    parser.add_argument("--after", default="worktree")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    paired, resources, provenance = [], [], []
    seen = set()
    for root in args.roots:
        result = root / "results"
        matrix = json.loads((result / "matrix.json").read_text())
        if (matrix["iterations"] != 3 or matrix["repeat"] != 3 or
                set(matrix["revisions"]) != {args.before, args.after}):
            raise ValueError("Expected exactly the requested revisions and 3×3 samples")
        with (result / "failures.csv").open() as stream:
            if list(csv.DictReader(stream)):
                raise ValueError(f"Runner reported failures: {root}")
        expected_configs = {
            (board, curve, matrix["compiler_opt"], str(matrix["library_opt"]), matrix["curve_config"])
            for board in matrix["boards"] for curve in matrix["curves"]}
        if not expected_configs:
            raise ValueError("Empty requested matrix")
        expected_runs = {(board, curve, rev) for board in matrix["boards"]
                         for curve in matrix["curves"] for rev in (args.before, args.after)}
        consistency = json.loads((result / "consistency.json").read_text())
        observed = set()
        for row in consistency:
            key = (row["board"], row["curve"], row["revision"])
            if key in observed or row["consistent"] is not True or row["runs"] != 3:
                raise ValueError(f"Invalid repeat consistency: {key}")
            observed.add(key)
            numeric = row["per_op_numeric"]
            if not set(OPS).issubset(numeric) or any(
                    value["exact_match"] is not True or value["runs_with_samples"] != 3
                    or value["max_deviation"] != 0 for value in numeric.values()):
                raise ValueError(f"Non-identical/missing repeat samples: {key}")
        if observed != expected_runs:
            raise ValueError("Incomplete repeat-consistency matrix")
        rows = json.loads((result / "summary.json").read_text())
        groups = {}
        for row in rows:
            if row["revision"] not in (args.before, args.after):
                continue
            if not (row["ok"] is True and row["n_samples"] == 9 and
                    all(row[k] == 3 for k in ("runs", "runs_eligible", "runs_observed", "runs_usable"))):
                raise ValueError(f"Unusable measurement: {row}")
            key = identity(row) + (row["op"],)
            group = groups.setdefault(key, {})
            if row["revision"] in group:
                raise ValueError(f"Duplicate measurement: {key}")
            group[row["revision"]] = row
        if set(groups) != {key + (op,) for key in expected_configs for op in OPS}:
            raise ValueError("Incomplete board/curve/configuration/operation matrix")
        for key, group in groups.items():
            if set(group) != {args.before, args.after} or key in seen:
                raise ValueError(f"Missing or repeated pair: {key}")
            seen.add(key)
            before, after = group[args.before], group[args.after]
            if before["stack_peak_units"] != "bytes_below_baseline_sp" or after["stack_peak_units"] != before["stack_peak_units"]:
                raise ValueError("Incompatible stack units")
            paired.append({"key": key, "before": before, "after": after,
                           "ticks_ratio": after["ticks_median"] / before["ticks_median"],
                           "stack_delta": after["stack_peak_max"] - before["stack_peak_max"]})
        size_groups = {}
        with (result / "sizes.csv").open() as stream:
            for row in csv.DictReader(stream):
                if row["revision"] not in (args.before, args.after):
                    continue
                build = root / "build" / row["board"] / row["curve"] / row["revision"] / row["variant"]
                elf = build / "bench.elf"
                sizes = subprocess.check_output(["arm-none-eabi-size", str(elf)], text=True).splitlines()[1].split()
                values = {k: int(row[k]) for k in ("uecc_text", "uecc_data", "uecc_bss", "elf_code_bytes", "elf_static_ram_bytes")}
                values.update(elf_text=int(sizes[0]), elf_data=int(sizes[1]), elf_bss=int(sizes[2]),
                              elf_file_bytes=elf.stat().st_size, elf_sha256=digest(elf))
                if (values["elf_text"] + values["elf_data"] != values["elf_code_bytes"] or
                        values["elf_data"] + values["elf_bss"] != values["elf_static_ram_bytes"]):
                    raise ValueError(f"ELF no longer matches size CSV: {elf}")
                group = size_groups.setdefault(identity(row), {})
                if row["revision"] in group:
                    raise ValueError("Duplicate resource measurement")
                group[row["revision"]] = values
        if set(size_groups) != expected_configs:
            raise ValueError("Incomplete resource matrix")
        for key, group in size_groups.items():
            if set(group) != {args.before, args.after}:
                raise ValueError(f"Unpaired size: {key}")
            if {p["key"][-1] for p in paired if p["key"][:-1] == key} != set(OPS):
                raise ValueError(f"Incomplete operation set: {key}")
            resources.append({"key": key, "before": group[args.before], "after": group[args.after]})
        provenance.append({"root": str(root), "before_uECC_sha256": digest(root / "src" / args.before / "uECC.c"),
                           "after_uECC_sha256": digest(root / "src" / args.after / "uECC.c"),
                           "firmware_manifest_sha256": digest(result / "firmware.json")})
    if len({p["before_uECC_sha256"] for p in provenance}) != 1 or len({p["after_uECC_sha256"] for p in provenance}) != 1:
        raise ValueError("Core source changed across profiles")
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "paired.json").write_text(json.dumps({"provenance": provenance, "measurements": paired, "resources": resources}, indent=2) + "\n")
    lines = ["## Object and complete ELF resources", "", "All values are bytes. Parentheses give absolute and percentage changes.", "",
             "| Configuration / board / curve | uECC.o text | ELF ROM load | ELF static RAM | ELF file (includes debug) |",
             "|---|---:|---:|---:|---:|"]
    for row in resources:
        board, curve, opt, lib, config = row["key"]
        b, a = row["before"], row["after"]
        cells = [change(b[k], a[k]) for k in ("uecc_text", "elf_code_bytes", "elf_static_ram_bytes", "elf_file_bytes")]
        lines.append(f"| {opt}/lib{lib}/{config} {board} {curve} | " + " | ".join(cells) + " |")
    lines += ["", "## Per-operation virtual ticks and written stack high-water", "",
              "Each median uses 3 independent QEMU processes × 3 iterations. Ratio = candidate / pre-optimization.", "",
              "| Configuration / board / curve | Operation | Median ticks before→after | Ratio | Stack bytes before→after (delta, %) |",
              "|---|---|---:|---:|---:|"]
    for row in paired:
        board, curve, opt, lib, config, op = row["key"]
        b, a = row["before"], row["after"]
        lines.append(f"| {opt}/lib{lib}/{config} {board} {curve} | {op} | {b['ticks_median']}→{a['ticks_median']} | {row['ticks_ratio']:.6f} | {change(b['stack_peak_max'], a['stack_peak_max'])} |")
    (args.out / "tables.md").write_text("\n".join(lines) + "\n")
    print(f"Paired {len(paired)} operations and {len(resources)} resource configurations.")
    print(f"Ticks ratios: {min(p['ticks_ratio'] for p in paired):.6f} .. {max(p['ticks_ratio'] for p in paired):.6f}")
    for key in ("uecc_text", "elf_code_bytes", "elf_static_ram_bytes"):
        print(key, "deltas:", sorted({r['after'][key] - r['before'][key] for r in resources}))


if __name__ == "__main__":
    main()
