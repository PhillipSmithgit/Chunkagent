import json
import re

from ..config import DICT_XLSX, METADATA_DIR

LAW_FIELDS = [
    "law_id", "law_name", "law_aliases", "version", "revision_history", "law_note",
    "effectiveness_level", "law_status", "promulgation_date", "law_effective_date",
    "law_effective_end_date", "region", "source_url",
]
DICT_LABELS = {
    "唯一ID": "law_id", "法律名称": "law_name", "法律别名": "law_aliases", "版本": "version",
    "版本历史": "revision_history", "公布日期": "promulgation_date", "施行日期": "law_effective_date",
    "失效日期": "law_effective_end_date", "适用地域": "region", "来源链接": "source_url",
    "效力层级": "effectiveness_level", "条文级施行日期": "article_effective_from",
    "条文级失效日期": "article_effective_to",
}
EFF_LEVEL_CN = {
    "法律": "law", "行政法规": "administrative_regulation", "部门规章": "departmental_rule",
    "地方性法规": "local_regulation", "地方方法规": "local_regulation", "司法解释": "judicial_interpretation",
}


def norm_name(s):
    return re.sub(r"[\s《》]", "", str(s or "")).removeprefix("中华人民共和国")


def _clean_date(v):
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    return s.split(" ")[0]


def scan_chunk_files():
    out = []
    if not METADATA_DIR.exists():
        return out
    for d in sorted(METADATA_DIR.iterdir()):
        if not d.is_dir() or d.name[:1] in ("_", "."):
            continue
        for p in sorted(d.glob("*.json")):
            name = p.name
            if "_tokens" in name or name.endswith("-parent.json") or name.endswith("—parent.json"):
                continue
            if not re.match(r"^\d{4}_.+\.json$", name):
                continue
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(data, list) or not data or not isinstance(data[0], dict):
                continue
            head = {k: data[0].get(k) for k in LAW_FIELDS}
            if head.get("law_name"):
                head["_source"] = str(p)
                out.append(head)
    return out


def load_dictionary_laws():
    try:
        from openpyxl import load_workbook
    except ImportError:
        return []
    if not DICT_XLSX.exists():
        return []
    wb = load_workbook(DICT_XLSX, data_only=True)
    if "法律元数据" not in wb.sheetnames:
        return []
    ws = wb["法律元数据"]
    entries, cur = [], None
    for c in range(1, ws.max_column + 1, 2):
        for r in range(1, ws.max_row + 1):
            label = ws.cell(r, c).value
            if label is None:
                continue
            lab = str(label).strip()
            val = ws.cell(r, c + 1).value if c + 1 <= ws.max_column else None
            if lab in DICT_LABELS:
                if cur is None:
                    cur = {}
                if val is not None and str(val).strip():
                    cur[DICT_LABELS[lab]] = str(val).strip()
            else:
                if cur:
                    entries.append(cur)
                cur = {"_title": lab}
        if cur:
            entries.append(cur)
            cur = None
    out = []
    for e in entries:
        if not e.get("law_name"):
            continue
        item = {
            "law_id": e.get("law_id"),
            "law_name": e.get("law_name"),
            "law_aliases": e.get("law_aliases"),
            "version": e.get("version"),
            "revision_history": e.get("revision_history"),
            "effectiveness_level": EFF_LEVEL_CN.get(e.get("effectiveness_level"), e.get("effectiveness_level")),
            "promulgation_date": _clean_date(e.get("promulgation_date")),
            "law_effective_date": _clean_date(e.get("law_effective_date")),
            "law_effective_end_date": _clean_date(e.get("law_effective_end_date")),
            "region": e.get("region"),
            "source_url": e.get("source_url"),
            "article_effective_from": _clean_date(e.get("article_effective_from")),
            "article_effective_to": _clean_date(e.get("article_effective_to")),
            "_source": str(DICT_XLSX),
        }
        out.append(item)
    return out


def _matches(x, target):
    if not target:
        return False
    names = [x.get("law_name")]
    aliases = x.get("law_aliases")
    if isinstance(aliases, list):
        names += aliases
    elif isinstance(aliases, str):
        names += re.split(r"[,，、;；]", aliases)
    return any(norm_name(n) == target for n in names if n)


def find_lookup(name_guess):
    target = norm_name(name_guess)
    files = scan_chunk_files()
    dicts = load_dictionary_laws()
    return {
        "law_name_guess": name_guess,
        "metadata_hits": [x for x in files if _matches(x, target)],
        "dictionary_hits": [x for x in dicts if _matches(x, target)],
        "known_laws": sorted({x.get("law_name") for x in files if x.get("law_name")}),
    }
