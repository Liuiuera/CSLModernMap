"""Run Dual Bay without the interactive Windows desktop and keep the package log."""
from pathlib import Path
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    output = ROOT / "artifacts"
    output.mkdir(exist_ok=True)
    report = output / "tests.txt"
    with report.open("w", encoding="utf-8") as stream:
        with subprocess.Popen(
            [sys.executable, "-B", "-u", "tools/dualbay/driver.py", "ci"],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8",
            env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
        ) as result:
            for line in result.stdout:
                print(line, end="", flush=True)
                stream.write(line)
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
