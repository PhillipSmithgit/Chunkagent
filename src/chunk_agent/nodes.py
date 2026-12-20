import json
import re
import shutil
import tempfile
import time
from datetime import date
from pathlib import Path

from langgraph.types import interrupt

from . import config
from .config import META_KEYS, OUTPUT_DIR, REQUIRED_LAW_FIELDS, TMP_DIR
from .tools import clean, cut, llm, lookup, search, validate, versions

LAW_TO_ART = {
    "in_force": "in_force", "repealed": "repealed", "not_yet_effective": "not_yet_effective",
    "not_in_force": "not_in_force", "amended": "amended",
}


def _ymd(s):
    m = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$", str(s or "").strip())
    if not m:
        return None
    try:
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None
    return d.year * 10000 + d.month * 100 + d.day


def _derive_status(eff_from, eff_to):
    today = date.today()
    today_n = today.year * 10000 + today.month * 100 + today.day
    end, start = _ymd(eff_to), _ymd(eff_from)
    if end is not None and end < today_n:
        return "not_in_force"
    if start is not None and start > today_n:
        return "not_yet_effective"
    return "in_force"


def ingest(state):
    p = Path(state["input_path"])
    if not p.exists():
        return {"error": f"输入文件不存在：{p}"}
    suffix = p.suffix.lower()
    info = {"path": str(p), "suffix": suffix}
    if suffix in (".txt", ".md"):
        raw = p.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("gbk", errors="replace")
        text = text.replace("\r\n", "\n").replace("\r", "\n")
    elif suffix in (".pdf", ".docx"):
        try:
            r = clean.clean_file(p)
        except Exception as e:
            return {"error": f"文档清洗失败：{e}"}
        text = r["cleaned_text"]
        info.update(clean_changes=r["changes"], warnings=r["warnings"], stats=r["stats"])
    else:
        return {"error": f"不支持的文件类型：{suffix}（支持 txt / md / pdf / docx）"}
    if not text.strip():
        return {"error": "输入文本为空"}
    return {"raw_text": text, "input_info": info}


def inspect_node(state):
    if state.get("error"):
        return {}
    try:
        prof = cut.inspect_text(state["raw_text"])
    except Exception as e:
        return {"error": f"结构侦察失败：{e}"}
    return {"doc_profile": prof}


def lookup_node(state):
    if state.get("error"):
        return {}
    guess = (state.get("doc_profile") or {}).get("lawNameGuess")
    plan_meta = (state.get("plan") or {}).get("meta") or {}
    if plan_meta.get("law_name"):
        guess = plan_meta["law_name"]
    return {"lookup_result": lookup.find_lookup(guess or "")}


def derive_art_subs(overrides, article_status):
    """默认口径：只看款项状态，条下各款状态不一致才拆；日期不参与判据。"""
    prov = {}
    for k, v in (overrides or {}).items():
        m = re.search(r"_c\d+_s\d+_a(\d+)_p(\d+)_i(\d+)$", str(k))
        if not m or int(m.group(2)) < 1:
            continue
        st = (v or {}).get("status")
        if st:
            prov.setdefault(int(m.group(1)), set()).add(st)
    out = []
    for art, sts in sorted(prov.items()):
        if len(sts) >= 2 or sts != {article_status}:
            out.append(art)
    return out


def _normalize_law_note(v):
    """law_note 在下游必须是对象（版本策略靠它）；合法 JSON 文本解析回对象，解析不了原样保留。"""
    if isinstance(v, (dict, list)):
        return v
    if isinstance(v, str):
        s = v.strip()
        if s[:1] in "[{":
            try:
                parsed = json.loads(s)
                if isinstance(parsed, (dict, list)):
                    return parsed
            except Exception:
                pass
    return v


def _prefill_from_metadata_hit(h):
    rev = h.get("revision_history")
    if isinstance(rev, list):
        rev = "\n".join(
            f"{r.get('version', '')}\t{r.get('effective_from') or ''}\t{r.get('effective_to') or ''}"
            for r in rev if isinstance(r, dict)
        )
    aliases = h.get("law_aliases")
    if isinstance(aliases, list):
        aliases = "，".join(aliases)
    note = h.get("law_note")
    if isinstance(note, (dict, list)):
        note = json.dumps(note, ensure_ascii=False)
    return {
        "law_id": h.get("law_id"), "law_name": h.get("law_name"), "law_aliases": aliases,
        "version": h.get("version"), "revision_history": rev, "law_note": note,
        "effectiveness_level": h.get("effectiveness_level"), "law_status": h.get("law_status"),
        "promulgation_date": h.get("promulgation_date"), "effective_date": h.get("law_effective_date"),
        "effective_end_date": h.get("law_effective_end_date"), "region": h.get("region"),
        "source_url": h.get("source_url"),
    }


def _project_facts(lr, plan_meta=None):
    """本地只读登记（法律元数据 + 元数据词典）预填，外加文档自述法名候选。"""
    facts = {k: {"value": None, "source": None, "evidence": None} for k in META_KEYS}
    if lr.get("metadata_hits"):
        hits = lr["metadata_hits"]
        hit = None
        if (plan_meta or {}).get("version"):
            want = str(plan_meta["version"]).strip()
            hit = next((h for h in hits if str(h.get("version") or "").strip() == want), None)
        elif len(hits) == 1:
            hit = hits[0]
        if hit is None:
            # 多版本且未指定：取施行日期最新的一份作预填，确认页可改
            hit = max(hits, key=lambda h: _ymd(h.get("law_effective_date")) or 0)
        for k, v in _prefill_from_metadata_hit(hit).items():
            if v not in (None, ""):
                facts[k] = {"value": v, "source": "project", "evidence": hit.get("_source")}

    if lr.get("dictionary_hits"):
        d = lr["dictionary_hits"][0]
        dpre = {
            "law_id": d.get("law_id"), "law_name": d.get("law_name"), "law_aliases": d.get("law_aliases"),
            "version": d.get("version"), "revision_history": d.get("revision_history"),
            "effectiveness_level": d.get("effectiveness_level"), "promulgation_date": d.get("promulgation_date"),
            "effective_date": d.get("law_effective_date"), "effective_end_date": d.get("law_effective_end_date"),
            "region": d.get("region"), "source_url": d.get("source_url"),
            "article_effective_from": d.get("article_effective_from"),
            "article_effective_to": d.get("article_effective_to"),
        }
        for k, v in dpre.items():
            if v not in (None, "") and not facts[k]["value"]:
                facts[k] = {"value": v, "source": "project", "evidence": d.get("_source")}

    guess = lr.get("law_name_guess")
    if guess and not facts["law_name"]["value"]:
        facts["law_name"] = {"value": guess, "source": "doc", "evidence": "detectLawName(正文)"}
    return facts


def _apply_plan_facts(facts, plan_meta):
    for k in META_KEYS:
        if k in (plan_meta or {}):
            facts[k] = {"value": plan_meta[k], "source": "user", "evidence": "运行计划/确认页"}


_DATE_CN_RE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
_DATE_ISO_RE = re.compile(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)")


def _doc_self_date(state):
    """从文档前置块（抬头公布/修正沿革）抽最新日期 YYYY-MM-DD；无前置块或无日期返回 None。"""
    front = (state.get("doc_profile") or {}).get("front_text") or ""
    if not front:
        return None
    found = []
    for rx in (_DATE_CN_RE, _DATE_ISO_RE):
        for m in rx.finditer(front):
            try:
                found.append(date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
            except ValueError:
                continue
    return max(found).isoformat() if found else None


def _doc_conflict(state, facts, new_law):
    """文档抬头最新日期与本地选定版本（或 --plan）的公布/施行日期都不一致时，记为文档自述冲突。"""
    if new_law:
        return None
    doc_latest = _doc_self_date(state)
    local_dates = {str(facts.get(k, {}).get("value") or "").strip()[:10]
                   for k in ("promulgation_date", "effective_date")}
    local_dates.discard("")
    if not doc_latest or not local_dates or doc_latest in local_dates:
        return None
    return {
        "doc_latest_date": doc_latest,
        "local_promulgation_date": facts.get("promulgation_date", {}).get("value"),
        "local_effective_date": facts.get("effective_date", {}).get("value"),
        "local_version": facts.get("version", {}).get("value"),
        "front_excerpt": ((state.get("doc_profile") or {}).get("front_text") or "")[:200],
    }


def research_node(state):
    if state.get("error"):
        return {}
    lr = state.get("lookup_result") or {}
    plan_meta = (state.get("plan") or {}).get("meta") or {}
    facts = _project_facts(lr, plan_meta)
    _apply_plan_facts(facts, plan_meta)
    missing = [k for k in config.RESEARCH_TRIGGER_FIELDS if facts.get(k, {}).get("value") in (None, "")]
    new_law = not lr.get("metadata_hits") and not lr.get("dictionary_hits")
    doc_conflict = _doc_conflict(state, facts, new_law)
    if not new_law and not missing and not doc_conflict:
        return {"research": {"triggered": False,
                             "reason": "本地登记已覆盖全部查证字段，无需联网"}}
    law_name = (facts.get("law_name") or {}).get("value") or ""
    if not law_name:
        return {"research": {"triggered": False, "reason": "法名为空，无法构造搜索查询"}}
    reasons = []
    if new_law:
        reasons.append("新法，本地无登记")
    if missing:
        reasons.append(f"本地缺少字段：{', '.join(missing)}")
    if doc_conflict:
        reasons.append(f"文档抬头最新日期 {doc_conflict['doc_latest_date']} 与本地登记不一致")
    reason = "；".join(reasons)
    out = {
        "triggered": True, "reason": reason, "provider": config.SEARCH_PROVIDER,
        "query": law_name, "search": None, "fetched": [],
        "pages_used": 0, "facts": [], "rejected": [], "warnings": [],
        "doc_conflict": doc_conflict,
    }
    try:
        sr = search.web_search(out["query"])
        out["search"] = sr
        if sr.get("error"):
            out["warnings"].append(f"搜索失败，已降级为本地信息：{sr['error']}")
            return {"research": out}
        urls = [r["url"] for r in sr.get("results") or []]
        if not urls:
            out["warnings"].append("搜索无白名单权威结果，已降级为本地信息")
            return {"research": out}
        pages = []
        for u in urls[: config.FETCH_MAX_PAGES]:
            fp = search.web_fetch(u)
            out["fetched"].append({k: fp.get(k) for k in
                                   ("url", "ok", "status", "title", "chars", "fetched_at", "error")})
            if fp.get("ok"):
                pages.append(fp)
        out["pages_used"] = len(pages)
        if not pages:
            out["warnings"].append("权威页面均抓取失败或无正文，已降级为本地信息")
            return {"research": out}
        if not llm.configured():
            out["warnings"].append("未配置模型（CHUNK_LLM_*），跳过字段摘录，相关字段保持待确认")
            return {"research": out}
        res = llm.extract_law_facts(law_name, (state.get("raw_text") or "")[:300], pages)
        out["facts"] = res.get("facts") or []
        out["rejected"] = res.get("rejected") or []
    except Exception as e:
        out["warnings"].append(f"联网查证异常，已降级为本地信息：{type(e).__name__}: {e}")
    return {"research": out}


def _fmt_val(v):
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


WEB_CONFLICT_FIELDS = {"promulgation_date", "effective_date", "effective_end_date",
                       "effectiveness_level", "law_status", "law_aliases"}


def _alias_set(v):
    if isinstance(v, list):
        parts = [str(x) for x in v]
    else:
        parts = re.split(r"[,，、;；]", str(v or ""))
    return {re.sub(r"\s+", "", x) for x in parts if str(x).strip()}


def _web_same(k, a, b):
    if k == "law_aliases":
        return _alias_set(a) == _alias_set(b)
    return str(a).strip() == str(b).strip()


def _merge_web_facts(facts, research):
    """优先级：用户 > 本地项目 > 权威网页 > 文档自述；与本地登记在实质字段（日期/状态/层级/别名）上
    不一致时不覆盖、记为冲突；法名或来源链接不同不算冲突（本地优先，网页来源仍留在 research.facts）。"""
    conflicts = []
    for f in (research or {}).get("facts") or []:
        k, v = f.get("field"), f.get("value")
        if k not in META_KEYS or v in (None, ""):
            continue
        cur = facts.get(k) or {"value": None, "source": None, "evidence": None}
        ev = {"url": f.get("url"), "quote": f.get("quote"), "fetched_at": f.get("fetched_at")}
        cur_src = cur.get("source")
        if cur.get("value") in (None, "") or cur_src == "doc":
            facts[k] = {"value": v, "source": "web", "evidence": ev}
        elif cur_src == "project":
            if k not in WEB_CONFLICT_FIELDS:
                continue
            a = cur.get("value")
            if not _web_same(k, a, v):
                conflicts.append({"field": k, "local": a, "local_source": cur_src, "web": v, "evidence": ev})
    return conflicts


def reconcile(state):
    if state.get("error"):
        return {}
    plan = state.get("plan") or {}
    plan_meta = plan.get("meta") or {}
    lr = state.get("lookup_result") or {}
    research = state.get("research") or {}
    facts = _project_facts(lr, plan_meta)
    _apply_plan_facts(facts, plan_meta)
    conflicts = _merge_web_facts(facts, research)

    meta = {k: facts[k]["value"] for k in META_KEYS}
    meta["law_note"] = _normalize_law_note(meta.get("law_note"))
    facts["law_note"]["value"] = meta["law_note"]
    if not meta.get("law_status"):
        meta["law_status"] = _derive_status(meta.get("effective_date"), meta.get("effective_end_date"))
        facts["law_status"] = {"value": meta["law_status"], "source": "derived", "evidence": "按施行/失效日期判定"}
    if not meta.get("article_status"):
        if meta.get("article_effective_from") or meta.get("article_effective_to"):
            meta["article_status"] = _derive_status(meta.get("article_effective_from"), meta.get("article_effective_to"))
            facts["article_status"] = {"value": meta["article_status"], "source": "derived", "evidence": "按条文级日期判定"}
        else:
            meta["article_status"] = LAW_TO_ART.get(meta.get("law_status"), "in_force")
            facts["article_status"] = {"value": meta["article_status"], "source": "derived", "evidence": "跟随法律状态"}

    overrides = plan.get("artOverrides") or {}
    if "artSubs" in plan:
        subs = [int(x) for x in plan["artSubs"]]
        reason = "运行计划指定"
    else:
        subs = derive_art_subs(overrides, meta.get("article_status") or "in_force")
        reason = "款项状态不一致" if subs else "各款状态一致，不拆"

    questions = []
    qmap = {}

    def _add_q(field, required, reason, **extra):
        if field in qmap:
            qmap[field]["reason"] += "；" + reason
            return
        q = {"field": field, "required": required, "reason": reason}
        q.update(extra)
        qmap[field] = q
        questions.append(q)

    if not meta.get("law_id"):
        _add_q("law_id", True, "本地未查到该法的 law_id，必须填写后才能切块")
    for k in REQUIRED_LAW_FIELDS:
        if k != "law_id" and not meta.get(k):
            _add_q(k, False, f"必填字段 {k} 为空，预检会失败")
    for c in conflicts:
        ev = c.get("evidence") or {}
        _add_q(c["field"], False,
               f"联网结果与本地{c.get('local_source')}不一致：本地={_fmt_val(c.get('local'))}；"
               f"网页={_fmt_val(c.get('web'))}（{ev.get('url')}「{ev.get('quote')}」）",
               conflict=True, local_value=c.get("local"), local_source=c.get("local_source"),
               web_value=c.get("web"), web_evidence=ev)
    if research.get("triggered"):
        for k in config.RESEARCH_FIELDS:
            if facts.get(k, {}).get("value") in (None, ""):
                if k == "effective_end_date" and meta.get("law_status") == "in_force":
                    continue
                _add_q(k, False, "本地登记与联网查证均未获得可靠来源，保持待确认")

    dc = (research or {}).get("doc_conflict")
    if dc:
        local_bits = str(dc.get("local_version") or "本地登记")
        if dc.get("local_promulgation_date"):
            local_bits += f"，公布 {dc.get('local_promulgation_date')}"
        if dc.get("local_effective_date"):
            local_bits += f"，施行 {dc.get('local_effective_date')}"
        web_bits = [
            f"{f.get('field')}={f.get('value')}（{f.get('url')}「{f.get('quote')}」）"
            for f in research.get("facts") or []
            if f.get("field") in ("promulgation_date", "effective_date")
        ]
        if web_bits:
            tail = "；网页核实：" + "；".join(web_bits)
        elif research.get("warnings"):
            tail = "；联网未获得可靠结果，请人工确认"
        else:
            tail = ""
        _add_q("version", False,
               f"文档抬头自述最新日期 {dc.get('doc_latest_date')} 与本地登记（{local_bits}）不一致"
               f"，已触发联网核实{tail}",
               conflict=True, doc_latest_date=dc.get("doc_latest_date"),
               local_version=dc.get("local_version"),
               local_promulgation_date=dc.get("local_promulgation_date"),
               local_effective_date=dc.get("local_effective_date"))

    doc_articles = (state.get("doc_profile") or {}).get("articles") or []
    version_compare = {
        "older": versions.compare_older(doc_articles, meta),
        "newer": versions.preview_newer(doc_articles, meta),
    }

    return {
        "meta_facts": facts,
        "questions": questions,
        "split_plan": {"lawMeta": meta, "artSubs": subs, "artOverrides": overrides, "split_reason": reason},
        "version_compare": version_compare,
    }


def _research_summary(r):
    if not r:
        return None
    sr = r.get("search") or {}
    return {
        "triggered": r.get("triggered"),
        "reason": r.get("reason"),
        "provider": r.get("provider"),
        "query": r.get("query"),
        "doc_conflict": r.get("doc_conflict"),
        "warnings": r.get("warnings") or [],
        "search_error": sr.get("error"),
        "search_results": [{"title": x.get("title"), "url": x.get("url")} for x in (sr.get("results") or [])],
        "fetched": r.get("fetched") or [],
        "pages_used": r.get("pages_used", 0),
        "facts": [{"field": f.get("field"), "value": f.get("value"), "url": f.get("url"),
                   "quote": f.get("quote"), "fetched_at": f.get("fetched_at")}
                  for f in (r.get("facts") or [])],
        "rejected": r.get("rejected") or [],
    }


def build_confirm_payload(state):
    plan = state.get("split_plan") or {}
    mf = state.get("meta_facts") or {}
    prof = state.get("doc_profile") or {}
    v = state.get("validation")
    return {
        "law_name_guess": prof.get("lawNameGuess"),
        "article_count": prof.get("article_count"),
        "meta": plan.get("lawMeta") or {},
        "sources": {k: {"source": (mf.get(k) or {}).get("source"), "evidence": (mf.get(k) or {}).get("evidence")}
                    for k in META_KEYS},
        "split": {"artSubs": plan.get("artSubs"), "reason": plan.get("split_reason")},
        "questions": state.get("questions") or [],
        "research": _research_summary(state.get("research")),
        "version_compare": state.get("version_compare"),
        "validation": v if v and v.get("exit_code") else None,
    }


def confirm(state):
    if state.get("error"):
        return {}
    payload = build_confirm_payload(state)
    ans = interrupt(payload)
    if not isinstance(ans, dict) or not ans.get("confirm"):
        return {"error": "用户未确认，终止"}
    edits = ans.get("meta") or {}
    if edits or "artSubs" in ans:
        facts = dict(state.get("meta_facts") or {})
        for k, v in edits.items():
            if k in META_KEYS:
                facts[k] = {"value": v, "source": "user", "evidence": "确认页"}
        plan = dict(state.get("split_plan") or {})
        plan["lawMeta"] = {k: (facts[k]["value"] if k in facts else None) for k in META_KEYS}
        if "artSubs" in ans:
            plan["artSubs"] = [int(x) for x in ans["artSubs"]]
        return {
            "meta_facts": facts, "split_plan": plan,
            "questions": [q for q in (state.get("questions") or []) if q.get("field") not in edits],
        }
    return {"confirmed": True}


def cut_node(state):
    if state.get("error"):
        return {}
    plan = state.get("split_plan") or {}
    meta = plan.get("lawMeta") or {}
    if not meta.get("law_id"):
        return {"error": "法律模式需要填写 law_id（必填，同时用作 article_id / provision_id 前缀），已拒绝切块",
                "chunks_main": [], "chunks_parent": []}
    try:
        res = cut.cut_text(state["raw_text"], meta, plan.get("artSubs") or [], plan.get("artOverrides") or {})
    except Exception as e:
        return {"error": f"切块失败：{e}", "chunks_main": [], "chunks_parent": []}
    return {
        "chunks_main": res.get("main") or [],
        "chunks_parent": res.get("parent") or [],
        "cut_unresolved_cites": res.get("unresolvedCites") or [],
    }


def enrich_node(state):
    """切块后处理：旧/新版本对照自动补 superseded_by（带依据）、校验计划提供的依据、汇总未解析跨法引用。"""
    if state.get("error"):
        return {}
    plan = state.get("plan") or {}
    overrides = plan.get("artOverrides") or {}
    meta = (state.get("split_plan") or {}).get("lawMeta") or {}
    main = [dict(c) for c in (state.get("chunks_main") or [])]
    parent = [dict(c) for c in (state.get("chunks_parent") or [])]
    all_chunks = main + parent

    auto = versions.plan_supersede_patches(all_chunks, meta)
    auto_ids = set()
    for ch in all_chunks:
        cid = ch.get("chunk_id")
        fields = (auto.get("patches") or {}).get(cid)
        if not fields:
            continue
        ch.update(fields)
        auto_ids.add(cid)

    # 计划里给的 superseded 必须带 superseded_basis（依据），否则清空并记录
    basis_rejected = []
    for ch in all_chunks:
        cid = ch.get("chunk_id")
        if cid in auto_ids or not ch.get("superseded_by"):
            continue
        if ch.get("chunk_type") == "child":
            oid = re.sub(r"_p\d+_i\d+$", "_p0_i0", str(ch.get("provision_id") or ""))
        else:
            oid = str(ch.get("article_id") or "")
        basis = (overrides.get(oid) or {}).get("superseded_basis")
        if not basis:
            ch["superseded_by"] = None
            basis_rejected.append({
                "chunk_id": cid, "chunk_type": ch.get("chunk_type"),
                "article_no": ch.get("article_no"), "paragraph_no": ch.get("paragraph_no"),
                "item_no": ch.get("item_no"), "override_id": oid,
                "reason": "计划里该条覆盖缺少 superseded_basis（依据），superseded_by 未写入",
            })

    # 待填清单：块级状态显式偏离法律级（amended/失效类）但 superseded_by 为空（无依据）；父块由子块代表不列
    baseline = meta.get("article_status")
    unfilled = []
    for ch in all_chunks:
        if ch.get("chunk_type") == "parent" or ch.get("superseded_by"):
            continue
        st = ch.get("paragraph_status") if ch.get("chunk_type") == "child" else ch.get("article_status")
        if st in ("amended", "partially_invalid", "not_in_force", "repealed") and st != baseline:
            unfilled.append({
                "chunk_id": ch.get("chunk_id"), "chunk_type": ch.get("chunk_type"),
                "article_no": ch.get("article_no"), "paragraph_no": ch.get("paragraph_no"),
                "item_no": ch.get("item_no"), "status": st,
                "reason": f"状态为 {st} 但 superseded_by 为空（缺依据）",
            })

    enrich_result = {
        "superseded": {
            "newer_version": auto.get("newer"),
            "auto_filled": auto.get("filled") or [],
            "basis_rejected": basis_rejected,
            "unfilled": unfilled,
            "notes": auto.get("notes") or [],
        },
        "unresolved_cites": state.get("cut_unresolved_cites") or [],
    }
    return {"chunks_main": main, "chunks_parent": parent, "enrich_result": enrich_result}


def validate_node(state):
    if state.get("error"):
        return {}
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    d = Path(tempfile.mkdtemp(prefix="validate_", dir=str(TMP_DIR)))
    main_p, parent_p = d / "main.json", d / "parent.json"
    main_p.write_text(json.dumps(state.get("chunks_main") or [], ensure_ascii=False, indent=2), encoding="utf-8")
    parent_p.write_text(json.dumps(state.get("chunks_parent") or [], ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        v = validate.run_preflight(main_p, parent_p)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    return {"validation": v, "validation_attempts": int(state.get("validation_attempts") or 0) + 1}


def _sanitize(name):
    return re.sub(r'[\\/:*?"<>|\s]+', "-", str(name or "").strip()).strip("-.")[:60]


def finalize(state):
    if state.get("error"):
        return {}
    plan = state.get("split_plan") or {}
    meta = plan.get("lawMeta") or {}
    v = state.get("validation") or {}
    report = {
        "input": state.get("input_path"),
        "law_name": meta.get("law_name"),
        "meta_sources": {k: {"value": f.get("value"), "source": f.get("source"), "evidence": f.get("evidence")}
                         for k, f in (state.get("meta_facts") or {}).items()},
        "split_plan": {"artSubs": plan.get("artSubs"), "split_reason": plan.get("split_reason")},
        "research": _research_summary(state.get("research")),
        "version_compare": state.get("version_compare"),
        "enrich": state.get("enrich_result"),
        "validation": v,
        "output_files": [],
    }
    if v.get("exit_code") != 0:
        return {"run_report": report}
    ts = time.strftime("%m%d%H%M")
    folder = OUTPUT_DIR / _sanitize(meta.get("law_name") or "未命名")
    folder.mkdir(parents=True, exist_ok=True)
    base = "_".join(x for x in [_sanitize(meta.get("law_id")), _sanitize(meta.get("law_name")), _sanitize(meta.get("version"))] if x)
    files = []
    main_path = folder / f"{base}_{ts}.json"
    main_path.write_text(json.dumps(state.get("chunks_main") or [], ensure_ascii=False, indent=2), encoding="utf-8")
    files.append(str(main_path))
    if state.get("chunks_parent"):
        parent_path = folder / f"{base}_{ts}-parent.json"
        parent_path.write_text(json.dumps(state.get("chunks_parent") or [], ensure_ascii=False, indent=2), encoding="utf-8")
        files.append(str(parent_path))
    report_path = folder / f"{base}_{ts}_run_report.json"
    report["output_files"] = files
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    files.append(str(report_path))
    return {"output_files": files, "run_report": report}
