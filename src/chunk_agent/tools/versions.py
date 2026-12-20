"""旧/新版本块对照（只读本地 法律元数据）：
- compare_older：切块前，当前文档与本地已有旧版本块对照，仅产出提示（不改数据）；
- preview_newer / plan_supersede_patches：本地已有更晚版本时，对照文本差异，为异动块生成
  amended / 失效日 / superseded_by 覆盖（依据 = 本地库较新版本块 + 文本差异）。"""
import json
import re
from datetime import date, timedelta

from .. import config

_DATE_RE = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})")


def _to_date(v):
    m = _DATE_RE.match(str(v or "").strip())
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def day_before(d):
    return (d - timedelta(days=1)).isoformat() if d else None


def _norm_name(s):
    return re.sub(r"[\s《》]", "", str(s or "")).removeprefix("中华人民共和国")


def _aliases(meta):
    a = (meta or {}).get("law_aliases")
    if isinstance(a, list):
        return [str(x) for x in a]
    return [x.strip() for x in re.split(r"[,，、;；]", str(a or "")) if x.strip()]


def _norm_text(s):
    t = re.sub(r"^\s*【[^】]*】", "", str(s or ""))
    return re.sub(r"\s+", "", t)


def scan_law_versions(law_meta):
    """扫描本地 法律元数据/<法名>/*.json，返回同 law_id（或同名/别名）的各版本文件与块。"""
    out = []
    meta_dir = config.METADATA_DIR
    if not meta_dir.exists():
        return out
    lid = str((law_meta or {}).get("law_id") or "").strip()
    names = {_norm_name(x) for x in [_norm_name((law_meta or {}).get("law_name"))] + _aliases(law_meta)}
    names.discard("")
    for d in sorted(meta_dir.iterdir()):
        if not d.is_dir() or d.name[:1] in ("_", "."):
            continue
        for p in sorted(d.glob("*.json")):
            n = p.name
            if ("_tokens" in n or n.endswith("-parent.json") or n.endswith("—parent.json")
                    or not re.match(r"^\d{4}_.+\.json$", n)):
                continue
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(data, list) or not data or not isinstance(data[0], dict):
                continue
            h = data[0]
            if lid:
                hit = str(h.get("law_id") or "") == lid
            else:
                hit = _norm_name(h.get("law_name")) in names
            if not hit:
                continue
            out.append({
                "path": str(p), "version": h.get("version"),
                "law_id": h.get("law_id"), "law_name": h.get("law_name"),
                "effective_date": h.get("law_effective_date"),
                "effective_end_date": h.get("law_effective_end_date"),
                "chunks": data,
            })
    return out


def _sup_hint(block):
    sb = block.get("superseded_by")
    if not isinstance(sb, dict):
        return None
    return {
        "version": sb.get("version"),
        "article_no": sb.get("article_no"),
        "target": sb.get("provision_id") or sb.get("article_id"),
        "text": sb.get("text"),
    }


def _doc_articles_map(doc_articles):
    out = {}
    for a in doc_articles or []:
        no = a.get("no")
        if no is None:
            continue
        out[int(no)] = _norm_text(a.get("text") or "")
    return out


def compare_older(doc_articles, law_meta, current_version=None, current_effective=None):
    """当前文档 vs 本地同法旧版本块（只提示，不改数据）。"""
    res = {"compared_versions": [], "changed": [], "missing_in_new": [],
           "unchanged_count": 0, "notes": []}
    cur_d = _to_date(current_effective if current_effective is not None
                     else (law_meta or {}).get("effective_date"))
    if not doc_articles:
        res["notes"].append("无文档条文文本，未做旧版本对照")
        return res
    if cur_d is None:
        res["notes"].append("缺少本版施行日期，无法判定旧版本先后，未做旧版本对照")
        return res
    arts = _doc_articles_map(doc_articles)
    cur_ver = current_version if current_version is not None else (law_meta or {}).get("version")
    for v in scan_law_versions(law_meta):
        vd = _to_date(v.get("effective_date"))
        if vd is None or vd >= cur_d:
            continue
        if cur_ver and str(v.get("version") or "").strip() == str(cur_ver).strip():
            continue
        blocks = [b for b in v["chunks"] if b.get("text") and b.get("article_no") is not None]
        child_arts = {int(b["article_no"]) for b in blocks if b.get("chunk_type") == "child"}
        changed = missing = unchanged = 0
        for b in blocks:
            no = int(b["article_no"])
            is_child = b.get("chunk_type") == "child"
            if b.get("chunk_type") == "parent" and no in child_arts:
                continue  # 子块已覆盖该条，父块不重复报
            old_norm = _norm_text(b.get("text"))
            if no == 0:
                res["changed"].append({
                    "article_no": 0, "kind": "front", "old_version": v.get("version"),
                    "source": v["path"], "old_text_excerpt": str(b.get("text") or "")[:120],
                    "superseded_to": _sup_hint(b),
                })
                changed += 1
                continue
            if no not in arts:
                res["missing_in_new"].append({
                    "article_no": no, "paragraph_no": b.get("paragraph_no") if is_child else None,
                    "item_no": b.get("item_no") if is_child else None,
                    "old_version": v.get("version"), "source": v["path"],
                    "old_text_excerpt": str(b.get("text") or "")[:120],
                })
                missing += 1
                continue
            new_norm = arts[no]
            # 款项级旧块：整段文本仍在本文该条内即视为未变；条级旧块要求整条一致
            same = (old_norm in new_norm) if is_child else (old_norm == new_norm)
            if same:
                unchanged += 1
                continue
            res["changed"].append({
                "article_no": no,
                "paragraph_no": b.get("paragraph_no") if is_child else None,
                "item_no": b.get("item_no") if is_child else None,
                "kind": "child" if is_child else "article",
                "old_version": v.get("version"), "source": v["path"],
                "old_text_excerpt": str(b.get("text") or "")[:120],
                "superseded_to": _sup_hint(b),
            })
            changed += 1
        res["compared_versions"].append({
            "version": v.get("version"), "effective_date": v.get("effective_date"),
            "source": v["path"], "blocks": len(blocks),
            "changed": changed, "missing_in_new": missing, "unchanged": unchanged,
        })
        res["unchanged_count"] += unchanged
    return res


def find_newer_version(law_meta):
    """本地同法比当前版本更晚的最近一个版本（按施行日期）；返回 (version_dict, note)。"""
    cur_d = _to_date((law_meta or {}).get("effective_date"))
    if cur_d is None:
        return None, "缺少本版施行日期，无法判定新旧版本先后"
    cur_ver = str((law_meta or {}).get("version") or "").strip()
    newer = []
    for v in scan_law_versions(law_meta):
        if cur_ver and str(v.get("version") or "").strip() == cur_ver:
            continue
        vd = _to_date(v.get("effective_date"))
        if vd is None or vd <= cur_d:
            continue
        newer.append((vd, v))
    if not newer:
        return None, None
    newer.sort(key=lambda x: x[0])
    return newer[0][1], None


def _group_by_article(chunks):
    out = {}
    for b in chunks:
        no = b.get("article_no")
        if no is None:
            continue
        out.setdefault(int(no), []).append(b)
    return out


def _sup_object(target, newer_version):
    sb = {
        "law_id": target.get("law_id"), "law_name": target.get("law_name"),
        "version": newer_version,
    }
    if target.get("chunk_type") == "child":
        sb["provision_id"] = target.get("provision_id")
        sb["article_no"] = target.get("article_no")
        sb["paragraph_status"] = target.get("paragraph_status")
    else:
        sb["article_id"] = target.get("article_id")
        sb["article_no"] = target.get("article_no")
        sb["article_status"] = target.get("article_status")
    sb["text"] = target.get("text") or ""
    return sb


def preview_newer(doc_articles, law_meta):
    """切块前预览：当前文档 vs 本地库较新版本块，预计哪些条文会被 enrich 标为 amended/填 superseded_by。"""
    out = {"newer": None, "predicted": [], "notes": []}
    newer, note = find_newer_version(law_meta)
    if note:
        out["notes"].append(note)
    if not newer:
        return out
    new_eff = _to_date(newer.get("effective_date"))
    eff_to = day_before(new_eff)
    out["newer"] = {"version": newer.get("version"), "effective_date": newer.get("effective_date"),
                    "effective_to": eff_to, "source": newer.get("path")}
    arts = _doc_articles_map(doc_articles)
    by_art = _group_by_article(newer["chunks"])
    seen = set()
    for no, blocks in sorted(by_art.items()):
        doc_norm = arts.get(no)
        if doc_norm is None:
            continue
        for b in blocks:
            if b.get("chunk_type") == "parent":
                continue
            is_child = b.get("chunk_type") == "child"
            tgt_norm = _norm_text(b.get("text"))
            if not tgt_norm:
                continue
            if is_child:
                same = tgt_norm in doc_norm
            else:
                same = tgt_norm == doc_norm
            if same:
                continue
            key = (no, b.get("paragraph_no") if is_child else None,
                   b.get("item_no") if is_child else None)
            if key in seen:
                continue
            seen.add(key)
            out["predicted"].append({
                "article_no": no,
                "paragraph_no": key[1], "item_no": key[2],
                "kind": "child" if is_child else ("front" if no == 0 else "article"),
                "newer_version": newer.get("version"),
            })
    return out


def plan_supersede_patches(chunks, law_meta):
    """切块后对照较新版本：为文本有差异的块生成 amended / 失效日 / superseded_by 补丁。
    chunks 为导出块（main+parent，dict 列表）；返回 {newer, patches:{chunk_id:{字段}}, filled:[...], notes:[...]}。"""
    out = {"newer": None, "patches": {}, "filled": [], "notes": []}
    newer, note = find_newer_version(law_meta)
    if note:
        out["notes"].append(note)
    if not newer:
        return out
    new_eff = _to_date(newer.get("effective_date"))
    eff_to = day_before(new_eff)
    if not eff_to:
        out["notes"].append(f"较新版本 {newer.get('version')} 缺少有效施行日期，未自动填 superseded_by")
        return out
    out["newer"] = {"version": newer.get("version"), "effective_date": newer.get("effective_date"),
                    "effective_to": eff_to, "source": newer.get("path")}
    by_art = _group_by_article(newer["chunks"])
    patches = out["patches"]
    changed_articles = set()

    def _mark(ch, fields, info):
        patches.setdefault(ch["chunk_id"], {}).update(fields)
        out["filled"].append(info)

    for ch in chunks:
        if ch.get("chunk_type") == "parent":
            continue
        no = ch.get("article_no")
        if no is None:
            continue
        no = int(no)
        blocks = by_art.get(no) or []
        if not blocks:
            continue
        is_child = ch.get("chunk_type") == "child"
        cur_norm = _norm_text(ch.get("text"))
        target = None
        unchanged = False
        if is_child:
            p_no, i_no = ch.get("paragraph_no"), ch.get("item_no")
            exact = [b for b in blocks if b.get("chunk_type") == "child"
                     and b.get("paragraph_no") == p_no and b.get("item_no") == i_no]
            if exact:
                target = exact[0]
                unchanged = cur_norm == _norm_text(target.get("text"))
            else:
                art_level = [b for b in blocks if b.get("chunk_type") != "child" and b.get("text")]
                if not art_level:
                    continue
                target = art_level[0]
                unchanged = cur_norm in _norm_text(target.get("text"))
        else:
            same_level = [b for b in blocks if b.get("chunk_type") != "child" and b.get("text")]
            if not same_level:
                continue  # 较新版本该条拆分方式不同，未自动判定
            target = same_level[0]
            unchanged = cur_norm == _norm_text(target.get("text"))
        if unchanged or not target:
            continue
        sup = _sup_object(target, newer.get("version"))
        if is_child:
            fields = {
                "article_status": "amended", "article_effective_to": eff_to,
                "paragraph_status": "amended", "paragraph_effective_to": eff_to,
                "superseded_by": sup,
            }
        else:
            fields = {"article_status": "amended", "article_effective_to": eff_to, "superseded_by": sup}
        _mark(ch, fields, {
            "chunk_id": ch.get("chunk_id"), "chunk_type": ch.get("chunk_type"), "article_no": no,
            "paragraph_no": ch.get("paragraph_no"), "item_no": ch.get("item_no"),
            "newer_version": newer.get("version"), "effective_to": eff_to,
            "superseded_target": sup.get("provision_id") or sup.get("article_id"),
            "basis": f"新旧对照：本地库较新版本「{newer.get('version')}」对应块文本不同（{newer.get('path')}）",
        })
        changed_articles.add(no)

    # 父块与同条其余子块：条文状态冗余跟随 amended（与导出覆盖链口径一致）
    for ch in chunks:
        cid = ch.get("chunk_id")
        if cid in patches:
            continue
        no = ch.get("article_no")
        if no is None or int(no) not in changed_articles:
            continue
        if ch.get("chunk_type") == "parent":
            patches[cid] = {"article_status": "amended", "article_effective_to": eff_to}
        elif ch.get("chunk_type") == "child":
            patches[cid] = {"article_status": "amended", "article_effective_to": eff_to}
    return out
