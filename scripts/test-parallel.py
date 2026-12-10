"""Run unittest modules in separate processes for faster local feedback."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"
TEST_COUNT = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)


def discover_modules(pattern: str) -> list[Path]:
    modules = []
    for directory, children, filenames in os.walk(TESTS):
        folder = Path(directory)
        children[:] = [
            child for child in children if child.isidentifier() and (folder / child / "__init__.py").is_file()
        ]
        modules.extend(
            (folder / name).relative_to(TESTS)
            for name in filenames
            if name.endswith(".py") and Path(name).stem.isidentifier() and fnmatch(name, pattern)
        )
    return sorted(modules)


def run_module(module: Path) -> tuple[int, bool, str]:
    result = subprocess.run(
        [sys.executable, "-m", "unittest", "discover",
         "-s", str(TESTS / module.parent), "-t", str(TESTS), "-p", module.name],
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
    parser.add_argument("pattern", nargs="?", default="test*.py", help="test filename glob")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    modules = discover_modules(args.pattern)
    if not modules:
        parser.error(f"no test modules match {args.pattern!r}")

    tests = 0
    failed: list[str] = []
    with ThreadPoolExecutor(max_workers=min(args.jobs, len(modules))) as executor:
        futures = {executor.submit(run_module, module): module for module in modules}
        for finished, future in enumerate(as_completed(futures), start=1):
            module = futures[future].as_posix()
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
