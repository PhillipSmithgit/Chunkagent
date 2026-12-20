import re
import subprocess
import sys
from pathlib import Path

from ..config import PREFLIGHT


def run_preflight(index_path, parent_path):
    p = subprocess.run(
        [sys.executable, str(PREFLIGHT), "--index", str(index_path), "--parent", str(parent_path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(PREFLIGHT.parent),
    )
    out = (p.stdout or "") + (("\n" + p.stderr) if p.stderr else "")
    return {"exit_code": p.returncode, "output": out.strip()}
