/* 正式切块：按 code.html 的 law 模式流程产出导出元数据。
   入参 {text, lawMeta, artSubs, artOverrides, chunkBase?, options?, citeLibraryPath?}
   出参 {main:[...], parent:[...], unresolvedCites:[...]}（main=独立块+子块，parent=父块）；失败时 {error}。
   跨法引用：加载本地条文库后，用 code.html 自带的 CiteLib 解析命中的引用并按网页确认同口径写入 cited_provisions；
   未命中（法未收录/条不存在/越界/章标题缺失）不写对象、不猜 law_id，原样放进 unresolvedCites 待人工确认。 */
const fs = require('fs');
const { sandbox } = require('./load.js');

function readStdin(){
  return new Promise((resolve, reject) => {
    let buf = '';
    process.stdin.setEncoding('utf8');
    process.stdin.on('data', d => { buf += d; });
    process.stdin.on('end', () => resolve(buf));
    process.stdin.on('error', reject);
  });
}

const META_KEYS = ['law_id', 'law_name', 'law_aliases', 'version', 'revision_history', 'law_note',
  'effectiveness_level', 'law_status', 'promulgation_date', 'effective_date', 'effective_end_date',
  'region', 'source_url', 'article_status', 'article_effective_from', 'article_effective_to'];

/* 与 readLawMeta() 同口径：空串/纯空白 → null，其余 trim */
function normMeta(m){
  const out = {};
  for(const k of META_KEYS){
    const v = m ? m[k] : null;
    if(v == null) out[k] = null;
    else if(typeof v === 'string') out[k] = v.trim() ? v.trim() : null;
    else out[k] = v;
  }
  return out;
}

/* 把 CiteLib 已命中的跨法引用按网页「确认」后的同口径写入 state.citeConfirmed（仅库内命中，库外不猜）。
   字段顺序/内容对齐网页 citedOk 处理：law_id, law_name, article_no, 状态与起止, chunk_id, provision_id, text；
   位置前缀由 decorateCites 用 _crossPrefix 补（与网页一致）。 */
function autoConfirmCross(sb, lm){
  const pending = sb.state.citedPending || [];
  const conf = sb.state.citeConfirmed || (sb.state.citeConfirmed = {});
  let n = 0;
  for(const g of pending){
    for(const r of g.refs){
      if(r.kind !== 'cross' || !r.res || !r.res.hit) continue;
      const res = r.res;
      const isChapter = r.ref.ch != null;
      const isPara = !isChapter && !!((r.ref.p || 0) || (r.ref.i || 0));
      const obj = { law_id: res.law_id || null, law_name: res.law_name || null };
      if(isChapter){
        obj.chapter_no = r.ref.ch;
        obj.article_no = null;
        obj.chunk_id = null;
        obj.provision_id = '';
        obj.text = res.chapter_title ? ('第' + sb.numToCn(r.ref.ch) + '章 ' + res.chapter_title) : '';
      } else {
        obj.article_no = r.ref.art;
        if(isPara){
          obj.paragraph_status = res.status || null;
          obj.paragraph_effective_from = res.effective_from || null;
          obj.paragraph_effective_to = res.effective_to == null ? null : res.effective_to;
        } else {
          obj.article_status = res.status || null;
          obj.article_effective_from = res.effective_from || null;
          obj.article_effective_to = res.effective_to == null ? null : res.effective_to;
        }
        obj.chunk_id = res.chunk_id || null;
        obj.provision_id = res.provision_id || '';
        obj.text = res.text || '';
      }
      const req = sb.citeRequiredMissing(obj, { isChapter, outOfLib: false, isPara });
      if(req.length) continue;   /* 缺必填（如章标题缺失）→ 留在 pending 待确认 */
      if(!isChapter && obj.text){
        const pref = sb.citeLocPrefix(res, r.ref);
        if(pref) obj._crossPrefix = pref;
      }
      conf[r.key] = obj;
      n++;
    }
  }
  return n;
}

(async () => {
  try{
    const req = JSON.parse(await readStdin());
    const subs = Array.isArray(req.artSubs) ? req.artSubs.map(Number).filter(Number.isFinite) : [];
    const overrides = req.artOverrides && typeof req.artOverrides === 'object' ? req.artOverrides : {};
    const opt = req.options || {};
    const sb = sandbox({
      mode: 'law',
      meta: normMeta(req.lawMeta),
      state: { rawText: req.text, artSubs: subs, artOverrides: overrides, citedPending: [], citeConfirmed: {}, chunkBase: req.chunkBase == null ? null : req.chunkBase },
      dom: {
        lawSub: { checked: opt.lawSub != null ? !!opt.lawSub : subs.length > 0 },
        lawFront: { checked: opt.lawFront != null ? !!opt.lawFront : true },
        embedPrefix: { checked: opt.embedPrefix != null ? !!opt.embedPrefix : true },
        ftParent: { checked: true }, ftChild: { checked: true }, ftStandalone: { checked: true }
      }
    });
    const res = sb.computeChunks();
    if(res.error){
      process.stdout.write(JSON.stringify({ error: res.error }));
      process.exitCode = 1;
      return;
    }
    const chunks = res.chunks;
    const lm = sb.readLawMeta();
    if(req.citeLibraryPath){
      const raw = fs.readFileSync(req.citeLibraryPath, 'utf8');
      await sb.CiteLib.load({ text: async () => raw });
    }
    sb.collectCites(chunks, lm);
    let autoConfirmed = 0;
    if(sb.CiteLib.loaded){
      autoConfirmed = autoConfirmCross(sb, lm);
      if(autoConfirmed) sb.collectCites(chunks, lm);
    }
    chunks.forEach((c, i) => { c._meta = sb.buildExportMeta(c, i, lm); });
    sb.decorateCites(chunks);
    const metas = sb.filterChunks(chunks).map(c => c._meta);
    const unresolvedCites = [];
    for(const g of (sb.state.citedPending || [])){
      for(const r of g.refs){
        if(r.kind !== 'cross') continue;
        unresolvedCites.push({
          source_chunk_id: g.sourceChunkId || null,
          key: r.key || null,
          raw: r.ref.raw || '',
          law_name: r.ref.law || null,
          article_no: r.ref.art != null ? r.ref.art : null,
          chapter_no: r.ref.ch != null ? r.ref.ch : null,
          paragraph_no: r.ref.p || null,
          item_no: r.ref.i || null,
          context: r.ref.context || '',
          matched_law_id: (r.res && r.res.law_id) || null,
          reason: (r.res && r.res.reason) || (r.res && r.res.hit ? '库内该章标题缺失，无法自动补全' : '条文库未命中')
        });
      }
    }
    process.stdout.write(JSON.stringify({
      main: metas.filter(m => m.chunk_type !== 'parent'),
      parent: metas.filter(m => m.chunk_type === 'parent'),
      unresolvedCites
    }));
  }catch(err){
    process.stdout.write(JSON.stringify({ error: String(err && err.message || err) }));
    process.exitCode = 1;
  }
})();
