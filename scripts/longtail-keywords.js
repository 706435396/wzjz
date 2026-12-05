/* ============================================================
 * scripts/longtail-keywords.js  ——  长尾问答词批量生成（提升百度问答流量）
 * ------------------------------------------------------------
 * 对应清单「一.2」：为每个工具、每篇资讯用智谱批量生成 10 个问答式长尾关键词，
 * 写入数据文件的 longtail 字段，前端自动注入页面 title / meta / 正文 FAQ / alt，
 * 提升百度「问答」类长尾流量。
 * 批量聚合调用（每批 30 个），省 API 次数；无 Key 时写占位长尾词（不阻塞）。
 * ============================================================ */
'use strict';

const fs = require('fs');
const path = require('path');
const { parseSites, readTools, readArticles } = require('./_sites');
const { callLLM, extractJSON } = require('./_llm');

const BATCH = 30;

async function genForSite(site) {
  const items = [];
  const t = readTools(site.abs);
  const a = readArticles(site.abs);
  if (t) t.tools.forEach((x, i) => items.push({ kind: 'tool', idx: i, store: t, name: x.name, text: x.desc || x.name }));
  if (a) a.articles.forEach((x, i) => items.push({ kind: 'article', idx: i, store: a, name: x.title, text: x.summary || x.title }));
  if (!items.length) return;

  // 增量模式：已有长尾词的条目跳过，不再重复烧 API。
  // 这样 98 站跑一半被取消时，下次重跑只处理剩余站点（断点续跑），而不是全量重来。
  const pending = items.filter((it) => {
    const row = it.kind === 'tool' ? it.store.tools[it.idx] : it.store.articles[it.idx];
    return !Array.isArray(row.longtail) || row.longtail.length === 0;
  });
  if (!pending.length) { console.log('·', site.domain, '长尾词已齐全，跳过'); return; }
  if (pending.length < items.length) console.log('·', site.domain, '增量：仅处理', pending.length, '/', items.length, '条');

  let changed = 0;
  for (let i = 0; i < pending.length; i += BATCH) {
    const chunk = pending.slice(i, i + BATCH);
    const numbered = chunk.map((it, k) => (i + k + 1) + '. ' + (it.name || '') + '：' + (it.text || '').slice(0, 40)).join('\n');
    const prompt =
      '你是深耕该领域的 SEO 长尾词专家，不是通用模板生成器。为下面 ' + chunk.length + ' 个工具/资讯各生成 10 个中文长尾关键词。\n' +
      '硬性要求：\n' +
      '1) 禁止套用"XX 是什么 / XX 怎么用 / XX 收费吗 / XX 好用吗 / XX 推荐 / XX 评测"这类万能模板词，一个都不许出现。\n' +
      '2) 每个词必须落到具体场景、具体任务或具体痛点，带出用户真实会搜的限定条件，例如"XX 批量处理 PDF 时中文乱码怎么办""没有信用卡能用 XX 吗""XX 和 YY 在 Mac 上的差异"。\n' +
      '3) 10 个词覆盖不同搜索意图：故障排查、操作怎么做、替代方案、对比选择、适用边界、价格/免费额度、平台兼容、上手门槛、进阶用法、具体行业场景，各一条。\n' +
      '4) 口语化、贴合中文搜索习惯，长度 6-20 字，不要书面语，不要英文。\n' +
      '5) 不得编造价格、版本、百分比等具体数字。\n' +
      '只输出一个 JSON 数组（顺序与编号一致），每个对象只含 longtail 数组：\n' +
      '[{"longtail":["词1","词2",...,"词10"]}]\n\n' + numbered;
    const r = await callLLM(prompt, { temperature: 0.6, maxTokens: 1200 });
    const arr = r.ok ? extractJSON(r.text) : null;

    chunk.forEach((it, k) => {
      // 注意：空数组 [] 在 JS 里是 truthy，写成 `x.longtail || 默认值` 会永远拿到 []，
      //       导致 AI 失败时长尾词全空（已踩坑）。必须显式判断长度。
      const fromAI = Array.isArray(arr) && arr[k] && Array.isArray(arr[k].longtail) ? arr[k].longtail : [];
      const lt = uniq(
        (fromAI.length ? fromAI : defaultLongtail(it.name))
          .map((s) => String(s || '').trim())
          .filter(Boolean)
      ).slice(0, 10);
      if (!lt.length) return;

      const key = it.kind === 'tool' ? 'tools' : 'articles';
      const row = it.store[key][it.idx];
      row.longtail = lt;
      // keywords 合并去重：原实现用字符串直接拼 ','，无 Key 时会产出 ","、
      // 且每次重跑都无限追加重复词（已踩坑）。改为集合合并后重建。
      row.keywords = uniq(
        String(row.keywords || '').split(',').concat(lt.slice(0, 3))
          .map((s) => s.trim()).filter(Boolean)
      ).join(',');
      changed++;
    });
  }

  // 幂等写入：内容无变化则不落盘，避免制造假 diff 触发多余部署
  let wrote = 0;
  if (t) wrote += writeIfChanged(path.join(site.abs, 'data', 'list.json'), t);
  if (a) wrote += writeIfChanged(path.join(site.abs, 'article', 'list.json'), a);
  console.log('✓', site.domain, '| 生成长尾词', changed, '条', wrote ? '' : '(内容无变化，未写盘)');
}

function uniq(list) { return Array.from(new Set(list)); }

function writeIfChanged(file, obj) {
  const next = JSON.stringify(obj, null, 2);
  const prev = fs.existsSync(file) ? fs.readFileSync(file, 'utf8') : '';
  if (prev.trim() === next.trim()) return 0;
  fs.writeFileSync(file, next);
  return 1;
}

function defaultLongtail(name) {
  const n = name || '该工具';
  // 兜底词也走场景化，避免无 Key/AI 失败时落回"是什么/收费吗"万能模板被搜索引擎判同质化。
  return [
    n + ' 批量处理怎么弄', n + ' 中文乱码解决', n + ' 免费版限制有哪些',
    n + ' 替代工具推荐', n + ' 新手上手要多久', n + ' Mac 上能用吗',
    n + ' 导出格式不支持怎么办', n + ' 和同类工具怎么选',
    n + ' 团队协作怎么用', n + ' 大型企业适用吗'
  ];
}

async function main() {
  const sites = parseSites();
  for (const s of sites) await genForSite(s).catch((e) => console.warn('跳过', s.domain, e.message));
  console.log('长尾词生成完成（前端自动注入 title/meta/FAQ/alt）');
  require('./build-sitemap'); // 重建 sitemap（幂等）
}

main().catch((e) => { console.error('长尾词异常:', e); process.exit(1); });
