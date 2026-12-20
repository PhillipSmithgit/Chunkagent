import argparse
import json
import sys
import uuid
from pathlib import Path

from langgraph.types import Command

from .config import META_KEYS
from .graph import build_graph


def _print_payload(p):
    print("== 确认信息 ==")
    print(f"法名识别：{p.get('law_name_guess')}（共 {p.get('article_count')} 条）")
    print("-- 元数据 --")
    sources = p.get("sources") or {}
    for k in META_KEYS:
        v = (p.get("meta") or {}).get(k)
        src = (sources.get(k) or {}).get("source") or ""
        print(f"  {k}: {v if v is not None else 'null'}  [{src}]")
        ev = (sources.get(k) or {}).get("evidence")
        if isinstance(ev, dict) and ev.get("url"):
            print(f"      ← {ev.get('url')}「{ev.get('quote') or ''}」")
    r = p.get("research") or {}
    if r.get("triggered"):
        print(f"-- 联网查证：{r.get('provider')} 查询「{r.get('query')}」"
              f" 抓取页 {r.get('pages_used', 0)} 采纳事实 {len(r.get('facts') or [])}"
              f" 驳回 {len(r.get('rejected') or [])} --")
        for w in r.get("warnings") or []:
            print(f"  警告：{w}")
    vc = p.get("version_compare") or {}
    older = vc.get("older") or {}
    if older.get("compared_versions"):
        print("-- 旧版本块对照（只提示，不改数据）--")
        for v in older["compared_versions"]:
            print(f"  旧版 {v.get('version')}（施行 {v.get('effective_date')}）：块 {v.get('blocks')}"
                  f"，文本有差异 {v.get('changed')}，旧版有新版无 {v.get('missing_in_new')}"
                  f"，未变 {v.get('unchanged')}")
        for it in (older.get("changed") or [])[:20]:
            loc = "前置块" if it.get("article_no") == 0 else f"第{it['article_no']}条"
            if it.get("paragraph_no"):
                loc += f"第{it['paragraph_no']}款"
            if it.get("item_no"):
                loc += f"第{it['item_no']}项"
            hint = ""
            st = it.get("superseded_to")
            if isinstance(st, dict) and st.get("version"):
                tgt = "前置块" if st.get("article_no") == 0 else f"第{st.get('article_no')}条"
                hint = f"；旧版该块记录的替代目标：{st.get('version')} {tgt}"
            print(f"    · {loc}：与旧版文本有差异{hint}")
        for it in (older.get("missing_in_new") or [])[:20]:
            print(f"    · 第{it['article_no']}条：旧版有，本文档未找到（可能已删除）")
        for nt in older.get("notes") or []:
            print(f"  说明：{nt}")
    newer = vc.get("newer") or {}
    if newer.get("newer"):
        nv = newer["newer"]
        print(f"-- 较新版本对照：本地库已有更晚版本 {nv.get('version')}（施行 {nv.get('effective_date')}）--")
        if newer.get("predicted"):
            locs = []
            for it in newer["predicted"]:
                loc = "前置块" if it.get("article_no") == 0 else f"第{it['article_no']}条"
                if it.get("paragraph_no"):
                    loc += f"第{it['paragraph_no']}款"
                if it.get("item_no"):
                    loc += f"第{it['item_no']}项"
                locs.append(loc)
            print("  预计以下条文与新版本块文本不同，确认切块后将标为 amended"
                  f"（失效日 {nv.get('effective_to')}）并自动填 superseded_by（依据=本地库较新版本块对照）："
                  + "、".join(dict.fromkeys(locs)))
        for nt in newer.get("notes") or []:
            print(f"  说明：{nt}")
    split = p.get("split") or {}
    print(f"-- 拆分方案：artSubs={split.get('artSubs')}（{split.get('reason')}）")
    if p.get("questions"):
        print("-- 待确认/缺失 --")
        for q in p["questions"]:
            print(f"  {q['field']}: {q['reason']}")
    if p.get("validation"):
        print("-- 上次预检未通过 --")
        print(p["validation"].get("output") or "")


def _print_enrich(er):
    if not er:
        return
    sup = er.get("superseded") or {}
    af = sup.get("auto_filled") or []
    if af:
        print(f"-- 替代关系：按新旧版本对照自动填 superseded_by {len(af)} 块（依据=本地库较新版本块文本差异）--")
        for it in af[:20]:
            loc = "前置块" if it.get("article_no") == 0 else f"第{it['article_no']}条"
            if it.get("paragraph_no"):
                loc += f"第{it['paragraph_no']}款"
            if it.get("item_no"):
                loc += f"第{it['item_no']}项"
            print(f"    · {loc}（chunk_id {it['chunk_id']}）→ {it.get('newer_version')} {it.get('superseded_target')}")
    for it in sup.get("basis_rejected") or []:
        loc = f"第{it.get('article_no')}条" if it.get("article_no") is not None else "块"
        if it.get("paragraph_no"):
            loc += f"第{it['paragraph_no']}款"
        print(f"  待确认：{loc}（chunk_id {it.get('chunk_id')}）的 superseded_by 因缺依据已清空：{it.get('reason')}")
    unf = sup.get("unfilled") or []
    if unf:
        print(f"-- 待填 superseded_by {len(unf)} 块（状态为修订/失效但无依据）--")
        for it in unf[:20]:
            loc = f"第{it['article_no']}条" if it.get("article_no") is not None else "块"
            if it.get("paragraph_no"):
                loc += f"第{it['paragraph_no']}款"
            print(f"    · {loc}（chunk_id {it['chunk_id']}）：{it['reason']}")
    for nt in sup.get("notes") or []:
        print(f"  说明：{nt}")
    uc = er.get("unresolved_cites") or []
    if uc:
        print(f"-- 待确认跨法引用 {len(uc)} 条（未匹配/不猜 law_id）--")
        for it in uc[:20]:
            if it.get("article_no") is not None:
                loc = f"第{it['article_no']}条"
            elif it.get("chapter_no") is not None:
                loc = f"第{it['chapter_no']}章"
            else:
                loc = "-"
            print(f"    · {it.get('law_name') or '?'} {loc}（原文「{it.get('raw')}」，所在块 {it.get('source_chunk_id')}）：{it.get('reason')}")


def run(args):
    graph = build_graph()
    cfg = {"configurable": {"thread_id": uuid.uuid4().hex}}
    init = {"input_path": str(Path(args.file).resolve())}
    if args.plan:
        init["plan"] = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    out = graph.invoke(init, cfg)
    while out.get("__interrupt__"):
        intr = out["__interrupt__"][0]
        payload = getattr(intr, "value", intr)
        _print_payload(payload)
        if args.yes:
            resume = {"confirm": True}
        else:
            edits = {}
            meta = payload.get("meta") or {}
            for q in payload.get("questions") or []:
                if q.get("required") and not meta.get(q["field"]):
                    v = input(f"请填写 {q['field']}（必填）：").strip()
                    if v:
                        edits[q["field"]] = v
            ans = input("确认并切块？[y/N] ").strip().lower()
            if ans not in ("y", "yes"):
                print("已取消")
                return 2
            resume = {"confirm": True}
            if edits:
                resume["meta"] = edits
        out = graph.invoke(Command(resume=resume), cfg)

    if out.get("error"):
        print("失败：" + out["error"], file=sys.stderr)
        return 1
    _print_enrich(out.get("enrich_result"))
    v = out.get("validation") or {}
    if v.get("exit_code") != 0:
        print("预检未通过，未产出切块成品：", file=sys.stderr)
        print(v.get("output") or "", file=sys.stderr)
        return 1
    print("输出文件：")
    for f in out.get("output_files") or []:
        print(" ", f)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="chunk_agent", description="切块 Agent（M1 离线闭环 + M2 联网查证）")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run", help="给一份法律文本/PDF/Word，切块并输出 JSON")
    p.add_argument("file", help="输入文件路径（txt / md / pdf / docx）")
    p.add_argument("--plan", help="运行计划 JSON（meta / artSubs / artOverrides）")
    p.add_argument("--yes", action="store_true", help="跳过交互确认，直接按预填/计划执行")
    args = parser.parse_args(argv)
    if args.cmd == "run":
        return run(args)
    return 2
