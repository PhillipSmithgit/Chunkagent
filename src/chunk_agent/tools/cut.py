import json
import os
import subprocess
from pathlib import Path

from .. import config
from ..config import BRIDGE_DIR, CODE_HTML, NODE


def _run(script, payload):
    env = dict(os.environ)
    env["CHUNK_HTML"] = str(CODE_HTML)
    p = subprocess.run(
        [NODE, str(BRIDGE_DIR / script)],
        input=json.dumps(payload, ensure_ascii=False),
        capture_output=True, text=True, encoding="utf-8", env=env,
    )
    try:
        data = json.loads(p.stdout)
    except Exception:
        raise RuntimeError(f"桥接脚本 {script} 输出不是 JSON：{p.stdout[:300]} {p.stderr[:300]}")
    if data.get("error"):
        raise RuntimeError(data["error"])
    return data


def inspect_text(text):
    return _run("inspect.js", {"text": text})


def cut_text(text, law_meta, art_subs=None, art_overrides=None, options=None, chunk_base=None,
             cite_library=None):
    payload = {
        "text": text,
        "lawMeta": law_meta,
        "artSubs": art_subs or [],
        "artOverrides": art_overrides or {},
    }
    if options is not None:
        payload["options"] = options
    if chunk_base is not None:
        payload["chunkBase"] = chunk_base
    lib = config.CITE_LIBRARY if cite_library is None else cite_library
    if lib and Path(lib).exists():
        payload["citeLibraryPath"] = str(lib)
    return _run("run.js", payload)
