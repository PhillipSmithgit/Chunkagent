/* 结构侦察：入参 {text}，出参法名猜测 + 章/节/条清单（用 code.html 自己的切块函数）。 */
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

(async () => {
  try{
    const { text } = JSON.parse(await readStdin());
    const sb = sandbox({
      mode: 'law',
      meta: { law_id: '0000', law_name: null },
      state: { rawText: text, artSubs: [], artOverrides: {} },
      dom: { lawSub: { checked: false }, lawFront: { checked: true } }
    });
    const r = sb.splitLaw(text);
    if(r.error) throw new Error(r.error);
    const chapters = [], sections = [], articles = [];
    let front = false, frontText = null;
    for(const c of r.chunks || []){
      if(c.isFront){ front = true; frontText = c.raw || null; continue; }
      const b = c.base || {};
      if(b.ch != null && !chapters.some(x => x.no === b.ch)) chapters.push({ no: b.ch, title: b.chT != null ? b.chT : null });
      if(b.sec != null && !sections.some(x => x.no === b.sec)) sections.push({ no: b.sec, title: b.secT != null ? b.secT : null });
      if(b.art != null){
        const subs = sb.splitArticleSub(c.raw || '');
        articles.push({
          no: b.art, article_id: c.articleId || null,
          chapter_no: b.ch != null ? b.ch : null, chapter_title: b.chT != null ? b.chT : null,
          section_no: b.sec != null ? b.sec : null, section_title: b.secT != null ? b.secT : null,
          sub_blocks: subs && subs.length ? subs.length : 1,
          text: c.raw || ''
        });
      }
    }
    process.stdout.write(JSON.stringify({
      lawNameGuess: sb.detectLawName(text) || null,
      front, front_text: frontText, chapters, sections, articles, article_count: articles.length
    }));
  }catch(err){
    process.stdout.write(JSON.stringify({ error: String(err && err.message || err) }));
    process.exitCode = 1;
  }
})();
