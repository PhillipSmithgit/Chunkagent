# 切块 Agent

给定一份法律文本（txt / md，或经清洗工具处理的 pdf / docx），自动：结构侦察 → 本地查登记 → 联网查证（新法/缺字段时） → 确认元数据与拆分方案 → 调切块工具（`code.html` 规则）切块 → 补充引用与替代关系 → 下游元数据预检 → 输出切块 JSON。

## 运行

环境：Python 用现有 venv `C:\Users\Phillip\langgraph_env\Scripts\python.exe`（不新建 `.venv`）；Node 用 PATH 上的 `node`。
首次需装依赖：`python.exe -m pip install -r requirements.txt`（openpyxl / pytest / python-multipart / httpx）。

本项目独立的模型与搜索配置在本目录 `.env`（不入库，按下面变量填写）：
- `CHUNK_LLM_BASE_URL / CHUNK_LLM_API_KEY / CHUNK_LLM_MODEL / CHUNK_LLM_TIMEOUT`：OpenAI 兼容网关，research（联网查证）节点摘录网页事实用；不配则联网查证降级为「待确认」。
- `CHUNK_SEARCH_PROVIDER`：搜索源适配层名称，默认 `bing_html`（cn.bing 搜索结果 HTML）；换源在 `tools/search.py` 注册新的 provider 类即可，不改节点逻辑。
- `CHUNK_SEARCH_WHITELIST`：权威域名白名单（默认 `gov.cn,npc.gov.cn,court.gov.cn,spp.gov.cn`，子域名自动匹配）；白名单外的结果会被丢弃。
- `CHUNK_SEARCH_MAX_RESULTS / CHUNK_SEARCH_TIMEOUT / CHUNK_FETCH_MAX_PAGES / CHUNK_FETCH_MAX_CHARS`：搜索条数、超时、最多抓取页数、单页正文上限（超长保留首尾，公布信息在页首、施行日期常在末条）。

```bash
cd E:\Agent\LangGraph\LawAgent\切块Agent
set PYTHONPATH=src
C:\Users\Phillip\langgraph_env\Scripts\python.exe -m chunk_agent run <文件> [--plan 计划.json] [--yes]
```

- 不带 `--yes`：打印确认页（元数据字段及来源、拆分方案、缺失项），缺必填 `law_id` 时要求输入，确认后切块。
- 带 `--yes`：不交互，直接按预填/计划执行（确认页仍打印到屏幕）。
- `--plan 计划.json`：确认页值的人工预设，结构：

```json
{
  "meta": { "law_id": "1005", "law_name": "...", "version": "...", "law_status": "in_force",
            "article_status": "in_force", "article_effective_from": "1995-01-01",
            "effective_date": "2018-12-29", "...": "其余面板字段见 config.META_KEYS" },
  "artSubs": [15],
  "artOverrides": { "1005_c2_s0_a15_p2_i0": { "status": "in_force", "from": "2018-12-29", "to": null } }
}
```

`meta` 字段口径同 `code.html` 的 `readLawMeta()`：`law_id / law_name / law_aliases / version / revision_history / law_note / effectiveness_level / law_status / promulgation_date / effective_date / effective_end_date / region / source_url / article_status / article_effective_from / article_effective_to`。不传 `--plan` 时从 `E:\Agent\falvzhishiku\法律元数据` 与 `元数据词典.xlsx` 只读预填。

## 联网查证（M2）

- 触发条件：本地登记（`法律元数据` + `元数据词典.xlsx` + `--plan`）查不到该法，关键字段（公布日期、施行日期、效力层级、现行状态、来源链接）缺失，或**文档抬头自述最新日期与本地登记的公布/施行日期都不一致**（文档自述取自 code.html 切分出的前置块原文里的日期，取最新一个）；本地已覆盖且抬头日期一致时 research 节点直接跳过，不联网。文档自述冲突会生成一条 `version` 待确认问题（含本地值、文档值、网页核实结果），本地值保留不覆盖。
- 流程：`web_search`（默认 Bing 网页，按白名单筛权威域名）→ `web_fetch`（抓取前几页正文，记录抓取时间）→ 模型只负责从页面摘录事实与原文引句 → 代码回查引句必须在页面正文里逐字出现（忽略空白）、日期须在引句里、枚举/来源链接须合规，才把字段记为 `web` 来源并带 `{url, quote, fetched_at}` 证据；不合规的进 `rejected`，字段保持「待确认」。
- 归并优先级：用户（`--plan`/确认页）> 本地登记 > 权威网页 > 文档自述；网页与本地登记在**实质字段**（公布/施行/失效日期、效力层级、现行状态、别名）上不一致时不覆盖本地值，在确认页列出冲突（值 + 证据）；法名或来源链接不同不算冲突（本地优先，网页来源仍留在报告 `research.facts`）；查不到的字段列为待确认。
- 摘录提示词约束：修正合并版抬头有多段沿革时公布日取最后一段（最近一次修正）日期；施行日拿不准（原文只有原法施行条款且明显早于最新修正日）就不输出；不因「根据…修正」判 `law_status=amended`，只有原文明确写现行/废止/失效等状态才输出。
- 断网/搜索失败/页面抓取失败/未配模型：只记警告并降级为本地信息，流程照常走到确认页，不中断。
- 运行报告 `run_report.json` 的 `research` 段记录：触发原因、provider、查询词、搜索结果、抓取页明细（ok/状态码/字数/错误）、采纳事实（值+URL+引句+抓取时间）、驳回明细、警告。

## 引用、替代与旧版本（M3）

- **跨法引用**：切块桥接启用 `code.html` 自带的 `CiteLib` 条文库模块，条文库文件默认 `E:\Agent\falvzhishiku\法律元数据\merged_chunks_with_meta.json`（只读，`config.CITE_LIBRARY` 可改）。库内命中的跨法引用按网页「确认」同口径写入 `cited_provisions`（含 `【章条款项】` 前缀、状态/起止日期/chunk_id/provision_id/text）；未命中（法未收录、条不存在/越界、章标题缺失）不猜 `law_id`、不写入，列进运行报告 `enrich.unresolved_cites` 与命令行「待确认跨法引用」，由人工处理。
- **`superseded_by` 依据**：两条通道——
  1）`--plan` 的 `artOverrides<id>` 里显式写 `superseded`（目标条文对象，字段口径同导出：`law_id/law_name/version/article_id 或 provision_id/article_no/article_status 或 paragraph_status/text`），**必须同时带 `superseded_basis`**（依据：修改决定名、URL 或对照说明）；没带依据的 `superseded_by` 在切块后会被清空，并在 `enrich.superseded.basis_rejected` 记录。
  2）`plan` 选定的是旧版本、而本地条文库已有同法更晚版本时，自动按块对照文本：文本有差异的块标 `article_status/paragraph_status = amended`、失效日 = 较新版本施行日前一天、`superseded_by` 指向较新版本对应块；依据写入 `enrich.superseded.auto_filled[].basis`（「新旧对照：本地库较新版本块文本差异」）。确认页在切块前会预告哪些条文/款项将被这样标记。
  - 状态为修订/失效类（块级状态偏离法律级）但 `superseded_by` 仍为空的叶子块列进 `enrich.superseded.unfilled`（待填清单）；父块由子块代表不列。
- **旧版本块对照（只提示不改数据）**：确认页与报告中 `version_compare.older` 列出本地同法旧版本差异块与当前文档的逐条对照结果（文本有差异、旧版有而新版未找到、旧版块自带的替代目标版本）；不自动修改任何块的状态或日期。

### `--plan` 里 `superseded` 示例

```json
{
  "artOverrides": {
    "1005_c8_s0_a69_p0_i0": {
      "status": "in_force", "from": "2018-12-29", "to": null,
      "superseded": { "law_id": "1005", "law_name": "中华人民共和国劳动法", "version": "2018修正",
                      "article_id": "1005_c8_s0_a69_p0_i0", "article_no": 69,
                      "article_status": "in_force", "text": "第六十九条 …" },
      "superseded_basis": "《关于修改〈中华人民共和国劳动法〉等七部法律的决定》（2018-12-29）"
    }
  }
}
```

## 产物

只写本项目 `output/<法名>/`：

- `<law_id>_<法律全称>_<版本>_<MMDDHHMM>.json`（独立块 + 子块）
- `<law_id>_<法律全称>_<版本>_<MMDDHHMM>-parent.json`（有父块时，与主文件同时间戳）
- `<...>_run_report.json`（字段来源、联网查证、旧/新版本对照、引用与替代补充、预检结果、输出文件清单）

预检不通过不产出切块成品。运行期临时文件在 `.tmp/`。不写 `E:\Agent\falvzhishiku` 的法律元数据/索引等生产数据。

## 结构

```
src/chunk_agent/
  cli.py / graph.py / nodes.py / state.py / config.py
  tools/cut.py       调 cut_bridge（inspect / run）
  tools/clean.py     起独立清洗服务实例解析 PDF/DOCX
  tools/lookup.py    只读扫描 法律元数据 + 元数据词典.xlsx
  tools/search.py    搜索/抓取适配层（provider 可替换 + 权威域名白名单）
  tools/llm.py       OpenAI 兼容网关调用 + 事实原文回查校验
  tools/versions.py  旧/新版本块对照、superseded_by 自动补充
  tools/validate.py  调 切词/beforcut_checklist.py
  cut_bridge/
    load.js          从 code.html 按顶层函数锚点抽函数（含 CiteLib）+ 最小 DOM 桩
    inspect.js       结构侦察（含条文本，供旧版对照）
    run.js           切块 + 元数据导出 + 跨法引用（加载条文库，同网页工具口径）
```

拆分默认口径：只看款项状态，条下各款状态不一致才拆；状态一致不拆（整条 standalone）；日期不参与判据，拆开后各款起止日期按各自状态填。

`law_note` 导出：合法 JSON 文本（如 `{"version_policy":[...]}`）会解析回对象，下游 `version_policy` 才能识别；解析不了的字符串原样保留。

## 已知限制

- 默认预填只取法律级字段，不从已有块回填 `artOverrides`；块级覆盖（如劳动法前置块/第69/94条的 2018-12-29）需用 `--plan` 传入。
- 确认页交互只强制补填 `law_id`，其余缺失字段只提示；完整编辑靠 `--plan`。
- 清洗服务的折行合并已修（`clean.py`：只有「第X条」后紧跟空白/行尾才算条头）；真实劳动法 PDF 可跑通，但与黄金正文仍有文本层差异（清洗保留部分行内换行、已删页码标记），不影响切块与预检。
- 搜索源是 Bing 网页 HTML 抓取（无官方 API）：长查询/加 `site:` 过滤时 Bing 可能返回无关结果，所以查询只用法律全称；Bing 改版会改 HTML 结构，需更新 `BingHtmlProvider` 的正则并重跑桥接冒烟用例。
- 抓页只支持 HTML/文本（PDF 结果直接跳过记错误）；部分政府站有反爬校验页（正文过短会被识别并跳过）。
- 模型摘录只看抓取页首尾截断后的文本（默认 8000 字），极长法律的特殊条款可能不在视野内；`law_status` 等需推断的字段仍要求页面引句，拿不到就保持待确认。
- 联网查证一次约需数十秒（主要耗在模型调用）。
- M3 跨法引用只写条文库（`merged_chunks_with_meta.json`）里能命中且字段齐全的条目；库外法的人工确认内容（正文摘录、状态）不会自动生成，只列待确认。
- 黄金样例里旧版本引用带的 chunk_id 是历史导出的旧基址，本工具写入的是条文库当前 chunk_id（与本地 `法律元数据` 文件一致），按字段比对时 `chunk_id` 除外。
- 旧/新版本对照只看本地 `法律元数据` 中各版本文件头部的 `law_effective_date` 排序，缺日期不判定；自动 `superseded_by` 只取最近一个更晚版本，且较新版本该条拆分方式不同（有子块而本文无对应子块）时不自动判定。
