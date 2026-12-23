// 판매글 화면 확인 (12-22) — 실제 서버의 장부로 처음부터 완성까지 눌러 본다. 대표사진 생성(유료)만 가짜로 막는다.
// 물건 JSON 과 사진이 저장되므로 임시 저장소를 쓰는 서버를 따로 띄운다. SELL_READ 는 반드시 false (켜면 유료):
//
//   cd backend && STORAGE_DIR=/tmp/x/storage DB_PATH=/tmp/x/app.db SELL_READ=false WARMUP_MODELS=false uvicorn main:app --port 8011
//   cd scripts/ui_check && CARRET_URL=http://localhost:8011 CHROME=<chrome> node sell.js [출력 폴더]
const puppeteer = require('puppeteer-core');
const fs = require('fs');
const path = require('path');
const IMG = path.join(__dirname, '../../backend/eval/data/images/');
const OUT = path.resolve(process.argv[2] || path.join(__dirname, 'out'));
const BASE = process.env.CARRET_URL || 'http://localhost:8011';
const PHOTOS = [1, 2, 5, 6].map(n => `${IMG}none_iphone1_p0${n}.webp`);
const problems = [];

(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const browser = await puppeteer.launch({ executablePath: process.env.CHROME, args: ['--no-sandbox'] });
  const p = await browser.newPage();
  await p.setViewport({ width: 1200, height: 1000 });
  p.on('pageerror', e => problems.push('pageerror: ' + e.message));
  p.on('dialog', d => d.accept());
  let sent = null;
  await p.setRequestInterception(true);
  p.on('request', r => {
    const u = new URL(r.url());
    if (r.method() === 'POST' && (r.postData() || '').includes('"do":"cover"')) {      // 유료 — 서버까지 보내지 않는다
      sent = u.pathname;
      return r.respond({ status: 500, contentType: 'application/json', body: JSON.stringify({ detail: '화면 확인용 가짜 실패' }) });
    }
    r.continue();
  });
  // 서버가 답해 버튼이 다시 살아날 때까지
  const idle = () => p.waitForFunction(() => { const b = [...document.querySelectorAll('#controls button')]; return !b.length ? document.querySelector('.cover.done') : b.some(x => !x.disabled); }, { timeout: 8000 });
  const click = async t => {
    const h = await p.waitForFunction(t => [...document.querySelectorAll('#controls button')].find(b => !b.disabled && b.textContent.includes(t)), { timeout: 8000 }, t);
    await h.click();
    await new Promise(ok => setTimeout(ok, 120));
    await idle();
  };
  const shot = n => p.screenshot({ path: path.join(OUT, `sell-${n}.png`), fullPage: true });
  const text = s => p.$eval(s, e => e.textContent);
  const answer = async v => { await p.type('#controls input', v); await click('보내기'); };

  await p.goto(`${BASE}/sell.html`, { waitUntil: 'networkidle0' });
  if ((await p.$$('#controls button')).length !== 12) problems.push('물건 버튼이 12개가 아니다');
  await shot('0-start');
  await click('스마트폰');
  await shot('1-ask');
  for (let i = 0; i < PHOTOS.length; i++) {
    const input = await p.$('#controls input[type=file]');
    if (!input) { problems.push(`사진 ${i + 1} 을 올릴 칸이 없다`); break; }
    await input.uploadFile(PHOTOS[i]);
    await p.waitForFunction(() => [...document.querySelectorAll('#controls button')].some(b => b.textContent === '이 사진 맞아요'), { timeout: 8000 });
    if (i === 0) await shot('2-check');
    await click('이 사진 맞아요');
  }
  await p.reload({ waitUntil: 'networkidle0' });       // 하다가 그만둬도 이어진다
  if (!(await text('#progress')).startsWith('필수 4 ')) problems.push('새로고침 뒤 진행률: ' + await text('#progress'));
  await answer('아이폰 11');
  await click('128GB');
  await click('정상 작동');
  await answer('76');
  await click('없음');
  // 사용감은 사진 없이 넘어가고, 눈에 띄는 하자는 실제 사진을 달라고 한다 (12-23)
  await p.type('#controls input', '옆면');
  await p.type('#controls input:nth-of-type(2)', '잔흠집');
  await shot('3-defect-ask');
  await click('하자 추가');
  if (await p.$('#controls input[type=file]')) problems.push('사용감인데 사진을 달라고 한다');
  if (await p.$eval('#badge', e => !e.hidden)) problems.push('사용감인데 하자 표시가 떴다');
  await p.type('#controls input', '모서리');
  await p.type('#controls input:nth-of-type(2)', '깨짐');
  await p.click('#controls input[type=checkbox]');
  await click('하자 추가');
  if (!(await p.$('#controls input[type=file]'))) problems.push('눈에 띄는 하자인데 사진을 달라고 하지 않는다');
  await shot('3-defect');
  await p.click('.reuse summary');
  await (await p.$$('.reuse button'))[3].click();       // 이미 올린 사진을 근접 사진으로
  await new Promise(ok => setTimeout(ok, 300));
  await click('더 없어요');
  await p.waitForSelector('.cover.done', { timeout: 8000 });
  await shot('4-done');
  if (!(await text('#badge')).includes('하자 있음 · 모서리 깨짐')) problems.push('하자 표시: ' + await text('#badge'));
  if (!(await p.$('#cover-img .defect-badge'))) problems.push('대표사진 위 하자 배지가 없다');
  if (sent || await p.$('#cover-img button')) problems.push('눈에 띄는 하자가 있는데 대표사진 생성 버튼이 있다');
  if (!(await text('#slots')).includes('고치기')) problems.push('고치기 버튼이 없다');
  if ((await p.$$('#lines li')).length !== 7) problems.push('판매글 문장이 7개가 아니다: ' + await text('#lines'));
  await p.setViewport({ width: 390, height: 900 });
  const wide = await p.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  if (wide > 0) problems.push(`휴대폰 폭에서 가로로 ${wide}px 넘친다`);
  await shot('5-mobile');
  await browser.close();
  console.log(problems.length ? '문제:\n' + problems.join('\n') : `통과 — ${OUT}`);
  process.exit(problems.length ? 1 : 0);
})().catch(e => { console.error(e, problems); process.exit(1); });
