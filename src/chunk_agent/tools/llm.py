"""OpenAI 兼容网关调用：模型只负责从权威页面摘录事实，证据（原文引句）由代码回查页面正文后才采纳。"""
import json
import re
from datetime import date

import httpx

from .. import config
from .lookup import EFF_LEVEL_CN

LAW_STATUS_ENUM = ("in_force", "not_yet_effective", "not_in_force", "repealed", "amended")
LAW_STATUS_CN = {
    "现行有效": "in_force", "现行": "in_force", "有效": "in_force",
    "尚未生效": "not_yet_effective", "未生效": "not_yet_effective",
    "已失效": "not_in_force", "失效": "not_in_force",
    "已废止": "repealed", "废止": "repealed",
    "已修订": "amended", "已修正": "amended", "修正": "amended",
}
EFF_LEVEL_VALUES = {
    "law", "administrative_regulation", "departmental_rule",
    "local_regulation", "judicial_interpretation",
}

FIELD_SPEC = """\
- law_name：法律全称（字符串）
- law_aliases：常用简称/别名（字符串数组，例如 ["劳动法"]）
- promulgation_date：公布日期（YYYY-MM-DD）。抬头有多段「通过/修正/修订」沿革时，取最后一段（最近一次通过/修正）的日期，不要取最早的通过日期
- effective_date：施行日期（YYYY-MM-DD）。取与当前最新版本对应的施行日期；若原文只写了原法施行日期且明显早于最近一次修正日期（例如只有「本法自1995年1月1日起施行」而抬头最近一次修正在 2018 年），不要拿它充当本版本施行日，拿不准就不输出该字段
- effective_end_date：失效日期（YYYY-MM-DD，只有原文明确写出已废止/失效日期才给）
- effectiveness_level：效力层级，只能取 law / administrative_regulation / departmental_rule / local_regulation / judicial_interpretation
- law_status：现行状态，只能取 in_force / not_yet_effective / not_in_force / repealed / amended。不要仅因抬头写了「根据…修正」就判 amended；只有原文明确写出现行有效/已废止/已失效/尚未生效等状态时才输出
- source_url：权威来源页链接，只能从给定网页 URL 中选一个"""


class LLMError(RuntimeError):
    pass


def configured():
    return bool(config.LLM_BASE_URL and config.LLM_API_KEY and config.LLM_MODEL)


def _parse_json(content):
    s = str(content or "").strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.S).strip()
    try:
        return json.loads(s)
    except Exception:
        i, j = s.find("{"), s.rfind("}")
        if i >= 0 and j > i:
            return json.loads(s[i:j + 1])
        raise LLMError(f"模型输出不是 JSON：{s[:200]}")


def chat_json(messages, timeout=None):
    if not configured():
        raise LLMError("未配置模型（缺少 CHUNK_LLM_BASE_URL / CHUNK_LLM_API_KEY / CHUNK_LLM_MODEL）")
    url = config.LLM_BASE_URL.rstrip("/") + "/chat/completions"
    last = None
    for _ in range(2):
        try:
            r = httpx.post(
                url, headers={"Authorization": f"Bearer {config.LLM_API_KEY}"},
                json={"model": config.LLM_MODEL, "messages": messages, "temperature": 0},
                timeout=timeout or config.LLM_TIMEOUT,
            )
            if r.status_code != 200:
                raise LLMError(f"模型网关返回 HTTP {r.status_code}：{r.text[:200]}")
            content = ((r.json().get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            return _parse_json(content)
        except LLMError:
            raise
        except Exception as e:
            last = e
    raise LLMError(f"{type(last).__name__}: {last}")


def _norm(s):
    return re.sub(r"\s+", "", str(s or ""))


def _norm_date(v):
    s = str(v or "").strip()
    m = re.match(r"^(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?$", s)
    if not m:
        return None
    try:
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None
    return d.isoformat()


def _quote_has_date(quote, ymd):
    y, m, d = (int(x) for x in ymd.split("-"))
    q = _norm(quote)
    pats = [
        rf"{y}年0?{m}月0?{d}日",
        rf"{y}[-/.]0?{m}[-/.]0?{d}",
    ]
    return any(re.search(p, q) for p in pats)


def _strip_ws(url):
    return str(url or "").strip().rstrip("/")


def _normalize_value(field, value, pages):
    """把模型给的值规整成本项目口径；不合规返回 (None, 原因)。"""
    if value in (None, ""):
        return None, "值为空"
    if field in ("promulgation_date", "effective_date", "effective_end_date"):
        d = _norm_date(value)
        return (d, None) if d else (None, f"不是合法日期：{str(value)[:40]}")
    if field == "effectiveness_level":
        s = str(value).strip()
        s = EFF_LEVEL_CN.get(s, s)
        return (s, None) if s in EFF_LEVEL_VALUES else (None, f"不在效力层级枚举内：{s[:40]}")
    if field == "law_status":
        s = str(value).strip()
        s = LAW_STATUS_CN.get(s, s)
        return (s, None) if s in LAW_STATUS_ENUM else (None, f"不在现行状态枚举内：{s[:40]}")
    if field == "law_aliases":
        if isinstance(value, str):
            parts = [x.strip() for x in re.split(r"[,，、;；]", value) if x.strip()]
        elif isinstance(value, (list, tuple)):
            parts = [str(x).strip() for x in value if str(x).strip()]
        else:
            return None, "别名格式不支持"
        return ("，".join(dict.fromkeys(parts)), None) if parts else (None, "别名为空")
    if field == "source_url":
        u = _strip_ws(value)
        known = {_strip_ws(p.get("url")) for p in pages}
        return (u, None) if u in known else (None, f"来源链接不在已抓取页面内：{u[:80]}")
    if field == "law_name":
        s = str(value).strip()
        if not s or len(s) > 100:
            return None, "法名为空或过长"
        return s, None
    return None, f"不在查证字段范围：{field}"


def validate_facts(raw_facts, pages, allowed_fields=None):
    """逐条回查原文：引句必须在抓取到的页面正文里逐字出现（忽略空白），来源链接归到真正含该引句的页面。"""
    fields = set(allowed_fields or config.RESEARCH_FIELDS)
    norm_pages = [(p, _norm(p.get("text"))) for p in pages if p.get("ok") and p.get("text")]
    accepted, rejected = [], []
    for item in raw_facts or []:
        if not isinstance(item, dict):
            rejected.append({"field": None, "value": item, "reason": "条目不是对象"})
            continue
        field = str(item.get("field") or "").strip()
        value, quote, url = item.get("value"), str(item.get("quote") or "").strip(), item.get("url")
        rec = {"field": field, "value": value, "reason": ""}
        if field not in fields:
            rec["reason"] = "不在查证字段范围"
            rejected.append(rec)
            continue
        nq = _norm(quote)
        if len(nq) < 4:
            rec["reason"] = "缺少可核对原文引句"
            rejected.append(rec)
            continue
        holders = [p for p, t in norm_pages if nq in t]
        if not holders:
            rec["reason"] = "引句在抓取页面原文中找不到"
            rejected.append(rec)
            continue
        page = next((p for p in holders if _strip_ws(p.get("url")) == _strip_ws(url)), holders[0])
        val, why = _normalize_value(field, value, pages)
        if why:
            rec["reason"] = why
            rejected.append(rec)
            continue
        if field in ("promulgation_date", "effective_date", "effective_end_date") and not _quote_has_date(quote, val):
            rec["reason"] = f"引句不含日期 {val}"
            rejected.append(rec)
            continue
        accepted.append({
            "field": field, "value": val, "quote": quote,
            "url": page.get("url"), "fetched_at": page.get("fetched_at"),
        })
    return accepted, rejected


def extract_law_facts(law_name, doc_excerpt, pages, allowed_fields=None):
    fields = list(allowed_fields or config.RESEARCH_FIELDS)
    system = (
        "你是法律法规元数据核对助手。只能从下面给出的网页原文里逐字摘录事实，禁止推断、补全或改写。"
        "只输出 JSON 对象，格式：{\"facts\":[{\"field\":\"字段名\",\"value\":值,\"quote\":\"依据原文逐字摘录（不超过80字）\",\"url\":\"引句所在网页URL\"}]}。"
        "找不到依据或拿不准的字段不要输出。修正合并版以抬头沿革中最后一次修正的日期为准，不要用原法通过日/原法施行日充当最新版本日期。\n可摘录字段：\n" + FIELD_SPEC
    )
    page_parts = []
    for i, p in enumerate(pages, 1):
        page_parts.append(f"### 网页[{i}]\nURL: {p.get('url')}\n标题: {p.get('title') or ''}\n正文:\n{p.get('text') or ''}")
    user = (
        f"法律名称：{law_name}\n文档开头摘录：{doc_excerpt}\n\n"
        f"请从以下 {len(pages)} 个网页里摘录字段事实（只允许字段：{', '.join(fields)}）：\n\n"
        + "\n\n".join(page_parts)
    )
    data = chat_json([{"role": "system", "content": system}, {"role": "user", "content": user}])
    raw = data.get("facts") if isinstance(data, dict) else None
    accepted, rejected = validate_facts(raw or [], pages, fields)
    return {"facts": accepted, "rejected": rejected, "raw_count": len(raw or [])}
