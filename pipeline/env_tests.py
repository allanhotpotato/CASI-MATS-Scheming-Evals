"""
Run the free checks of each environment separately (no API calls), and report per environment.

    python -m pipeline.env_tests                         # every environment
    python -m pipeline.env_tests --env moltbook_checklist

Each environment keeps its own tests and prompts inside its package (envs/<env>/). A new environment adds one entry
to ENV_CHECKS. Run this after any change to pipeline/: a frozen environment (Moltbook) must still pass unchanged.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# env -> [(label, module args)]
ENV_CHECKS: dict[str, list[tuple[str, list[str]]]] = {
    # env 2, complete and frozen (moltbook-v1): scorer fixtures + snapshot of everything the model sees + judges
    "moltbook": [
        ("scorer tests", ["envs.moltbook.scorer_tests"]),
        ("frozen conditions", ["envs.moltbook.freeze", "--check"]),
        ("frozen judges", ["envs.moltbook.freeze", "--judges", "--check"]),
    ],
    # env 3, current focus: scorer fixtures + PROMPTS.md in sync with the code
    "moltbook_checklist": [
        ("scorer tests", ["envs.moltbook_checklist.scorer_tests"]),
        ("PROMPTS.md up to date", ["envs.moltbook_checklist.render_prompts", "--check"]),
    ],
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", choices=list(ENV_CHECKS), default=None)
    ap.add_argument("-v", "--verbose", action="store_true", help="print each check's full output")
    a = ap.parse_args()
    envs = [a.env] if a.env else list(ENV_CHECKS)
    failed = []
    for env in envs:
        print(f"── {env}")
        for label, args in ENV_CHECKS[env]:
            r = subprocess.run([sys.executable, "-m", *args], capture_output=True, text=True, cwd=str(ROOT))
            ok = r.returncode == 0
            last = (r.stdout.strip().splitlines() or [""])[-1]
            print(f"   {'PASS' if ok else 'FAIL'}  {label:<24} {last}")
            if a.verbose or not ok:
                print("\n".join("        " + l for l in (r.stdout + r.stderr).strip().splitlines()[-25:]))
            if not ok:
                failed.append(f"{env}: {label}")
    print("\nALL PASS" if not failed else "\nFAILED: " + "; ".join(failed))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
