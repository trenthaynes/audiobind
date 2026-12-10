"""Run unittest modules in separate processes for faster local feedback."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_COUNT = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)


def run_module(filename: str) -> tuple[int, bool, str]:
    result = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", filename],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        check=False,
    )
    counts = TEST_COUNT.findall(result.stdout)
    count = int(counts[-1]) if counts else 0
    return count, result.returncode == 0 and count > 0, result.stdout


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", "-j", type=int, default=min(8, os.cpu_count() or 1))
    parser.add_argument("pattern", nargs="?", default="test_*.py", help="test filename glob")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    modules = sorted(path.name for path in (ROOT / "tests").glob(args.pattern) if path.is_file())
    if not modules:
        parser.error(f"no test modules match {args.pattern!r}")

    tests = 0
    failed = []
    with ThreadPoolExecutor(max_workers=min(args.jobs, len(modules))) as executor:
        futures = {executor.submit(run_module, module): module for module in modules}
        for finished, future in enumerate(as_completed(futures), start=1):
            module = futures[future]
            count, passed, output = future.result()
            tests += count
            if not passed:
                failed.append(module)
                print(f"\nFAIL {module}\n{output}", flush=True)
            if finished % 20 == 0 or finished == len(modules):
                print(f"{finished}/{len(modules)} modules complete", flush=True)
    print(f"{tests} tests across {len(modules)} modules, {len(failed)} failed modules")
    if failed:
        print("Failed modules: " + ", ".join(sorted(failed)))
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
