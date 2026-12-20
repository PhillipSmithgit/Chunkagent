import re
import subprocess
import sys
import time
from pathlib import Path

import httpx

from ..config import CLEAN_TOOL_DIR


def clean_file(path):
    """起一个独立的清洗服务实例 → 从首页取会话 token → /api/parse → 停掉实例。"""
    path = Path(path)
    proc = subprocess.Popen(
        [sys.executable, "app.py", "--no-browser", "--port", "0"],
        cwd=str(CLEAN_TOOL_DIR), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    )
    try:
        url, t0 = None, time.time()
        while time.time() - t0 < 20:
            line = proc.stdout.readline()
            if not line:
                break
            m = re.search(r"http://127\.0\.0\.1:\d+", line)
            if m:
                url = m.group(0)
                break
        if not url:
            raise RuntimeError("清洗服务启动失败：未输出监听地址")
        html = httpx.get(url, timeout=10).text
        m = re.search(r'name="session-token"\s+content="([^"]+)"', html)
        if not m:
            raise RuntimeError("清洗服务首页未找到 session-token")
        with path.open("rb") as f:
            r = httpx.post(
                url + "/api/parse", files={"file": (path.name, f)},
                headers={"X-Doc-Token": m.group(1)}, timeout=180,
            )
        if r.status_code != 200:
            try:
                detail = r.json().get("detail")
            except Exception:
                detail = r.text[:200]
            raise RuntimeError(f"清洗失败：{detail}")
        d = r.json()
        return {
            "cleaned_text": d.get("cleaned_text") or "",
            "changes": d.get("changes") or [],
            "warnings": d.get("warnings") or [],
            "stats": d.get("stats") or {},
        }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
