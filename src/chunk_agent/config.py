import os
from pathlib import Path

FALV_ROOT = Path(r"E:/Agent/falvzhishiku")
CODE_HTML = FALV_ROOT / "切块/切块工具/code.html"
CLEAN_TOOL_DIR = FALV_ROOT / "切块/切块工具/数据解析清洗"
METADATA_DIR = FALV_ROOT / "法律元数据"
CITE_LIBRARY = METADATA_DIR / "merged_chunks_with_meta.json"
DICT_XLSX = FALV_ROOT / "切块/元数据词典.xlsx"
PREFLIGHT = FALV_ROOT / "切词/beforcut_checklist.py"

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_DIR.parents[1]
BRIDGE_DIR = PACKAGE_DIR / "cut_bridge"
OUTPUT_DIR = PROJECT_ROOT / "output"
TMP_DIR = PROJECT_ROOT / ".tmp"
ENV_FILE = PROJECT_ROOT / ".env"


def _load_env(path=ENV_FILE):
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        os.environ.setdefault(k, v)


_load_env()

# 模型接入（OpenAI 兼容网关，配置只属于本项目）
LLM_BASE_URL = os.environ.get("CHUNK_LLM_BASE_URL", "").strip()
LLM_API_KEY = os.environ.get("CHUNK_LLM_API_KEY", "").strip()
LLM_MODEL = os.environ.get("CHUNK_LLM_MODEL", "").strip()
LLM_TIMEOUT = float(os.environ.get("CHUNK_LLM_TIMEOUT", "60"))

# 搜索/抓取（provider 可替换，默认 cn.bing HTML + 权威域名白名单）
SEARCH_PROVIDER = os.environ.get("CHUNK_SEARCH_PROVIDER", "bing_html").strip() or "bing_html"
SEARCH_WHITELIST = tuple(
    x.strip().lower() for x in os.environ.get(
        "CHUNK_SEARCH_WHITELIST", "gov.cn,npc.gov.cn,court.gov.cn,spp.gov.cn"
    ).split(",") if x.strip()
)
SEARCH_MAX_RESULTS = int(os.environ.get("CHUNK_SEARCH_MAX_RESULTS", "5"))
SEARCH_TIMEOUT = float(os.environ.get("CHUNK_SEARCH_TIMEOUT", "12"))
FETCH_MAX_PAGES = int(os.environ.get("CHUNK_FETCH_MAX_PAGES", "3"))
FETCH_MAX_CHARS = int(os.environ.get("CHUNK_FETCH_MAX_CHARS", "8000"))

# 联网查证范围（M2）：触发判据只看关键字段；摘录时多要别名与失效日期
RESEARCH_TRIGGER_FIELDS = [
    "promulgation_date", "effective_date", "effectiveness_level", "law_status", "source_url",
]
RESEARCH_FIELDS = RESEARCH_TRIGGER_FIELDS + ["effective_end_date", "law_aliases", "law_name"]

NODE = "node"

# 网页工具 readLawMeta() 的字段口径（导出前的面板字段）
META_KEYS = [
    "law_id", "law_name", "law_aliases", "version", "revision_history", "law_note",
    "effectiveness_level", "law_status", "promulgation_date", "effective_date",
    "effective_end_date", "region", "source_url",
    "article_status", "article_effective_from", "article_effective_to",
]

# 下游预检对法律级必填的要求
REQUIRED_LAW_FIELDS = [
    "law_id", "law_name", "version", "effectiveness_level", "law_status",
    "promulgation_date", "effective_date", "region", "source_url",
]
