// 판매글 채팅 화면 (12-22) — 장부 API(/api/sell)만 본다. 다음에 물을 것 · 끝났나는 서버의 장부가 정한다.
const $ = id => document.getElementById(id);
const log = $('log'), controls = $('controls');
let st = null;         // 서버가 준 장부 상태
let askedKey = null;   // 마지막으로 대화에 띄운 요청 — 같은 요청을 두 번 쓰지 않게
const KEY = 'carret_sell_id';

async function call(url, opt = {}) {
  const res = await fetch(url, opt);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof body.detail === 'string' ? body.detail : `요청 실패 (${res.status})`);
  return body;
}
const post = (path, data) => call(`/api/sell/${st.id}/${path}`, {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) });

function say(who, text, extra) {
  const d = document.createElement('div');
  d.className = `msg ${who}`;
  d.textContent = text;
  if (extra) d.append(extra);
  log.append(d);
  log.scrollTop = log.scrollHeight;
}

function button(text, onclick, cls = 'btn-ghost') {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = `btn ${cls}`;
  b.textContent = text;
  b.onclick = onclick;
  return b;
}

// 내 말을 대화에 남기고 서버에 보낸다. 실패하면 이유를 보여 주고 같은 요청을 다시 띄운다
async function send(myText, fn) {
  if (myText) say('me', myText);
  controls.querySelectorAll('button, input').forEach(x => x.disabled = true);
  try {
    show(await fn());
  } catch (e) {
    say('err', e.message);
    askedKey = null;
    show(st);
  }
}

function show(s) {
  st = s;
  localStorage.setItem(KEY, s.id);
  const step = s.step;
  const sig = step ? `${step.key}|${step.do}|${step.ask}` : 'done';
  if (sig !== askedKey) {
    askedKey = sig;
    if (step) {
      const w = document.createElement('span');
      w.className = 'why';
      w.textContent = step.why || '';
      say('ai', step.ask, step.why ? w : null);
    } else {
      say('ai', '필요한 건 다 받았어요. 오른쪽 판매글을 확인해 주세요.');
    }
  }
  drawControls(step);
  drawPost(s);
}

function drawControls(step) {
  controls.replaceChildren();
  if (!step) return;
  const { key } = step;
  if (step.do === 'photo_check') {
    const fid = step.file_id;
    controls.append(button('이 사진 맞아요', () => send('이 사진 맞아요', () => post('act', { do: 'photo_check', file_id: fid, yes: true })), 'btn-primary'),
                    button('다시 찍을게요', () => send('다시 찍을게요', () => post('act', { do: 'photo_check', file_id: fid, yes: false, reason: '다시 찍기로 했어요' }))));
  } else if (step.do === 'confirm') {
    controls.append(button('맞아요', () => send('맞아요', () => post('act', { do: 'confirm', key, yes: true })), 'btn-primary'),
                    button('아니에요', () => send('아니에요', () => post('act', { do: 'confirm', key, yes: false }))));
  } else if (step.do === 'choose') {
    for (const v of step.options) controls.append(button(String(v), () => send(String(v), () => post('act', { do: 'choose', key, value: v }))));
  } else if (step.do === 'photo') {
    const inp = document.createElement('input');
    inp.type = 'file'; inp.accept = 'image/jpeg,image/png,image/webp'; inp.hidden = true;
    inp.onchange = () => {
      const f = inp.files[0];
      if (!f) return;
      const img = document.createElement('img');
      img.src = URL.createObjectURL(f);
      img.onload = () => URL.revokeObjectURL(img.src);
      img.alt = step.label;
      say('me', '', img);
      const fd = new FormData();
      fd.append('key', key);
      fd.append('file', f);
      send('', () => call(`/api/sell/${st.id}/photo`, { method: 'POST', body: fd }));
    };
    controls.append(inp, button(`📷 ${step.label} 사진 올리기`, () => inp.click(), 'btn-primary'));
    if (step.help) {
      const p = document.createElement('p');
      p.className = 'help';
      p.textContent = '잘 안 되면: 밝은 곳에서, 물건 전체가 화면에 들어오게, 흔들리지 않게 두 손으로 찍어 보세요.';
      controls.append(p);
    }
  } else if (key === 'defects') {
    const where = Object.assign(document.createElement('input'), { type: 'text', placeholder: '어디에 (예: 오른쪽 모서리)' });
    const what = Object.assign(document.createElement('input'), { type: 'text', placeholder: '무엇이 (예: 찍힘)' });
    const major = Object.assign(document.createElement('input'), { type: 'checkbox' });
    const lab = document.createElement('label');
    lab.className = 'check';
    lab.append(major, '큰 하자 (화면 깨짐 등)');
    controls.append(where, what, lab,
      button('하자 추가', () => send(`${where.value} ${what.value}${major.checked ? ' (큰 하자)' : ''}`,
        () => post('act', { do: 'defect', where: where.value, what: what.value, major: major.checked }))),
      button('더 없어요', () => send('더 없어요', () => post('act', { do: 'defects_done' })), 'btn-primary'));
  } else {
    for (const v of step.options) {
      const value = v === '몰라요' ? 'unknown' : v;
      controls.append(button(v, () => send(v, () => post('act', { do: 'answer', key, value }))));
    }
    if (!step.options.length || key === 'battery') {
      const inp = Object.assign(document.createElement('input'), {
        type: key === 'battery' ? 'number' : 'text', placeholder: key === 'battery' ? '예: 87' : '직접 입력' });
      if (key === 'battery') { inp.min = 1; inp.max = 100; }
      const go = () => inp.value.trim() && send(inp.value, () => post('act', { do: 'answer', key, value: inp.value }));
      inp.onkeydown = e => { if (e.key === 'Enter' && !e.isComposing) go(); };
      controls.prepend(inp);
      controls.append(button('보내기', go, 'btn-primary'));
      inp.focus();
    }
  }
}

function evidenceTag(ev, photoNo) {
  const parts = ev.map(x => x.by === 'photo' ? `사진 ${photoNo[x.file_id] ?? '?'}` : '판매자 확인');
  return parts.length ? `[${[...new Set(parts)].join(' · ')}]` : '';
}

function drawPost(s) {
  const [done, total] = s.progress;
  $('progress').textContent = `필수 ${done} / ${total}`;
  $('bar-fill').style.width = `${total ? (100 * done / total) : 0}%`;

  const cover = $('cover');
  cover.className = 'cover' + (s.ready ? ' done' : '');
  cover.textContent = s.ready
    ? `✅ 완성 — 대표사진: ${s.cover === 'real' ? '큰 하자가 있어 실제 사진을 써요' : 'AI 가 새로 만들어요 (“AI 이미지” 표시)'}`
    : `대표사진: ${s.cover === 'real' ? '큰 하자가 있어 실제 사진을 쓸 거예요' : '필요한 게 다 모이면 AI 가 새로 만들어요'}`;

  // 사진 번호 = 서버가 정한 올린 순서 (사진을 빼도 바뀌지 않는다). 판매글 근거 표시에 같은 번호를 쓴다
  const photoNo = {};
  const label = Object.fromEntries(s.slots.map(x => [x.key, x.label]));
  const box = $('photos');
  box.replaceChildren();
  Object.entries(s.photos).forEach(([fid, p]) => {
    const n = p.no;
    photoNo[fid] = n;
    const d = document.createElement('div');
    d.className = 'photo';
    const img = Object.assign(document.createElement('img'), { src: p.url, alt: label[p.key] || '' });
    const cap = document.createElement('span');
    cap.className = 'cap';
    cap.textContent = `사진 ${n} · ${label[p.key] || p.key}${p.pending ? ' · 확인 전' : ''}`;
    d.append(img, cap);
    if (!p.pending) d.append(button('다시 찍기', () => send(`사진 ${n} 다시 찍을게요`,
      () => post('act', { do: 'retake', file_id: fid, reason: '다시 찍기로 했어요' }))));
    box.append(d);
  });

  const ul = $('lines');
  ul.replaceChildren();
  if (!s.lines.length) {
    const li = document.createElement('li');
    li.className = 'empty';
    li.textContent = '확인된 내용이 생기면 여기에 문장으로 채워져요.';
    ul.append(li);
  }
  for (const ln of s.lines) {
    const li = document.createElement('li');
    li.textContent = ln.text;
    const t = document.createElement('span');
    t.className = 'tag';
    t.textContent = evidenceTag(ln.evidence, photoNo);
    li.append(t);
    ul.append(li);
  }

  const sl = $('slots');
  sl.replaceChildren();
  for (const x of s.slots) {
    const li = document.createElement('li');
    li.textContent = x.label + (x.need ? '' : ' (선택)');
    li.className = [x.settled && 'ok', !x.need && 'opt', s.step && s.step.key === x.key && 'now'].filter(Boolean).join(' ');
    sl.append(li);
  }
}

async function start(fresh) {
  log.replaceChildren();
  askedKey = null;
  const id = !fresh && localStorage.getItem(KEY);
  if (id) {
    try { return show(await call(`/api/sell/${id}`)); } catch { /* 서버가 다시 켜졌으면 새로 */ }
  }
  say('ai', '안녕하세요! 스마트폰 판매글을 같이 준비해요. 필요한 걸 하나씩 여쭤볼게요.');
  show(await call('/api/sell', { method: 'POST' }));
}

$('restart').onclick = () => { if (confirm('처음부터 다시 할까요? 지금까지 한 내용은 사라져요.')) start(true); };
start(false).catch(e => say('err', e.message));
