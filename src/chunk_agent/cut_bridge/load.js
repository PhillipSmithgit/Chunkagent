/* 从 code.html 抽取顶层函数 + 注入最小桩，形成可调用沙箱。
   调用约定对齐 _取证/20261106_切块回归/loader.js（锚点抽函数，不按行号）。 */
const fs = require('fs');
const path = require('path');

const FILE = process.env.CHUNK_HTML || 'E:/Agent/falvzhishiku/切块/切块工具/code.html';
const TOP_RE = /^(?:async\s+)?function\s+([\w$]+)\s*\(|^(?:const|let|var)\s+([\w$]+)\b/;

function parse(srcText){
  const lines = srcText.split(/\r?\n/);
  const decls = [];
  lines.forEach((l, i) => {
    const m = TOP_RE.exec(l);
    if(m) decls.push({ name: m[1] || m[2], i });
  });
  return { lines, decls };
}
function rangeOf(parsed, name){
  const k = parsed.decls.findIndex(d => d.name === name);
  if(k < 0) throw new Error('沙箱取不到函数：' + name + '（code.html 里找不到该顶层声明）');
  const start = parsed.decls[k].i;
  const end = k + 1 < parsed.decls.length ? parsed.decls[k + 1].i : parsed.lines.length;
  /* 跨 </script><script> 的声明（如 CiteLib 位于独立 script 块）剥掉 HTML 标签行 */
  return parsed.lines.slice(start, end).filter(l => !/^\s*<\/?script\b/i.test(l)).join('\n');
}

const FN = ['cleanText', 'cnToNum', 'numToCn', 'parseCnHead', 'parseArticleNo', 'parseCnMark', 'mkArticleId',
  'CN_NUM', 'RE_CHAPTER', 'RE_SECTION', 'RE_ARTICLE', 'RE_CHAPTER_LINE', 'RE_SECTION_LINE', 'RE_ARTICLE_LINE', 'RE_CN_NUM_LINE', 'RE_OWN_HEAD',
  'ymdOf', 'deriveLawStatus', 'deriveArticleStatus', 'fileTs', 'exportName',
  'getChunkBase', 'cnDate', 'isoDate', 'splitAliases', 'parseRevisionHistory', 'LAW_STATUS_CN', 'LAW_TO_ART', 'META_ORDER', 'ovFor', 'supersededFor', 'mkEmbedPrefix', 'buildExportMeta', 'buildMetaRows', 'blockFromTo',
  'detectLawName', 'splitArticleSub', 'findCatalog', 'splitCnNumberedLaw', 'splitLaw',
  'RE_CITE_REF', 'LAW_NAME_SUFFIXES', 'RE_LAW_NAME_TAIL', 'RE_LAW_NAME_AFTER_BOOK', 'RE_GENERIC_LAW_NAME',
  'splitParagraphGroups', 'buildArticleIndex', 'buildChapterIndex', 'articleHeads', 'buildLawNameDict', 'parseCiteRefs', 'normLawName', 'isSelfLawName',
  'citeObjShell', 'resolveSelfCite', 'citeKey', 'citeBlockLabel', 'citeRefTitle', 'citeLocPrefix', 'citeFieldHint', 'citeRequiredMissing', 'citeNullStatus', 'citeBackfillExempt', 'decorateCites', 'collectCites', 'updateCiteBadge', 'CiteLib',
  'itemToText', 'jsonToText', 'asText',
  'pdfItemsToText', 'mergePdfLines',
  'computeChunks', 'filterChunks'];

let cached = null;
/* cfg: { mode, meta, state, dom }；meta 形状 = readLawMeta() 返回值；dom 是 $(id) 的桩 */
function sandbox(cfg){
  if(!cached){
    const parsed = parse(fs.readFileSync(FILE, 'utf8'));
    cached = FN.map(n => rangeOf(parsed, n)).join('\n');
  }
  const stub = `
    const __cfg = arguments[0];
    const state = __cfg.state || {};
    const els = { mode: { value: __cfg.mode || 'law' } };
    const __dom = __cfg.dom || {};
    function $(id){ return __dom[id] || null; }
    function getInt(id, def){ const el = __dom[id]; if(!el) return def; const v = parseInt(el.value, 10); return Number.isFinite(v) && v > 0 ? v : def; }
    function getChk(id, def){ const el = __dom[id]; return el ? !!el.checked : def; }
    function readLawMeta(){ return __cfg.meta === undefined ? { law_id: '1001', law_name: '中华人民共和国劳动合同法' } : __cfg.meta; }
    function splitByWordHeadings(){ return { chunks: null, error: 'SANDBOX_SKIP_WORD' }; }
  `;
  const exports = FN.filter(n => n !== 'CN_NUM' && !n.startsWith('RE_'));
  return new Function(stub + '\n' + cached + '\nreturn {state,readLawMeta,' +
    exports.join(',') + ',RE_CHAPTER,RE_SECTION,RE_ARTICLE,RE_CHAPTER_LINE,RE_SECTION_LINE,RE_ARTICLE_LINE,RE_CN_NUM_LINE,CN_NUM};')(cfg);
}

module.exports = { sandbox, rangeOf, parse, FILE };
