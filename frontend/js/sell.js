// 판매글 채팅 화면 (12-22) — 장부 API(/api/sell)를 본다. 다음에 물을 것 · 끝났나는 서버의 장부가 정한다.
// 대표사진 생성은 유료 — 판매자가 누를 때만. 작업은 서버가 기억해서 새로고침해도 이어진다.
const $ = id => document.getElementById(id);
const log = $('log'), controls = $('controls');
let st = null;         // 서버가 준 장부 상태
let askedKey = null;   // 마지막으로 대화에 띄운 요청 — 같은 요청을 두 번 쓰지 않게
const KEY = 'carret_sell_id';
const GROUPS = { composition: '대표사진에 필요한 사진', defect: '상태를 보여 주는 사진', fact: '확인할 내용' };
let watching = false;  // 만드는 중인 대표사진을 지켜보는 중

async function call(url, opt = {}) {
  const res = await fetch(url, opt);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(typeof body.detail === 'string' ? body.detail : `요청 실패 (${res.status})`), { status: res.status });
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
    // 서버는 이미 받았는데 답만 못 받았을 수 있다 — 지금 상태를 다시 받는다
    show(await call(`/api/sell/${st.id}`).catch(() => st));
  }
}

function show(s) {
  st = s;
  document.querySelector('.post').hidden = false;
  localStorage.setItem(KEY, s.id);
  const step = s.step;
  $('note').textContent = s.reads_photos ? 'AI 가 사진을 읽고 제안해요. 흠집과 읽은 값은 직접 확인해 주세요.'
    : '사진 내용은 자동으로 확인하지 않아요. 올린 사진은 직접 보고 [이 사진 맞아요]를 눌러 주세요.';
  if (s.message) say('ai', s.message);
  const sig = step ? `${step.key}|${step.do}|${step.ask}` : 'done';
  if (sig !== askedKey) {
    askedKey = sig;
    if (step) {
      const w = document.createElement('span');
      w.className = 'why';
      w.textContent = step.why || '';
      const extra = document.createDocumentFragment();
      if (step.why) extra.append(w);
      if (step.sketch_url) extra.append(Object.assign(document.createElement('img'), { src: step.sketch_url, alt: '이렇게 찍어 주세요 (선 그림)' }));
      else if (step.do.startsWith('confirm') && step.file_id && s.photos[step.file_id])
        extra.append(Object.assign(document.createElement('img'), { src: s.photos[step.file_id].url, alt: '이 사진에서 봤어요' }));
      say('ai', step.ask, extra);
    } else {
      say('ai', ['필요한 건 다 받았어요. 판매글을 확인해 주세요.', ...s.notes].join('\n'));
    }
  }
  drawControls(step);
  drawPost(s);
  if (s.cover.making) watchCover();
}

function drawControls(step) {
  controls.replaceChildren();
  if (!step) return;
  const { key } = step;
  if (step.do === 'photo_check') {
    const fid = step.file_id;
    const also = document.createElement('div');
    also.className = 'also';
    if (step.also.length) also.append('이 사진에 이것도 잘 보이면 골라 주세요');
    for (const x of step.also) {
      const lab = document.createElement('label');
      lab.className = 'check';
      lab.append(Object.assign(document.createElement('input'), { type: 'checkbox', value: x.key }), x.label);
      also.append(lab);
    }
    const keys = () => [...also.querySelectorAll('input:checked')].map(x => x.value);
    if (step.also.length) controls.append(also);
    controls.append(button('이 사진 맞아요', () => { const k = keys(); send('이 사진 맞아요', () => post('act', { do: 'photo_check', file_id: fid, yes: true, keys: k })); }, 'btn-primary'),
                    button('다시 찍을게요', () => send('다시 찍을게요', () => post('act', { do: 'photo_check', file_id: fid, yes: false, reason: '다시 찍기로 했어요' }))));
  } else if (step.do === 'confirm') {
    controls.append(button('맞아요', () => send('맞아요', () => post('act', { do: 'confirm', key, yes: true })), 'btn-primary'),
                    button('아니에요', () => send('아니에요', () => post('act', { do: 'confirm', key, yes: false }))));
  } else if (step.do === 'confirm_defect') {      // 하자 단계는 AI 가 제안하고 판매자가 정한다
    const pick = (text, major) => button(step.major === major ? `${text} (AI 제안)` : text,
      () => send(text, () => post('act', { do: 'confirm', key, yes: true, major })), step.major === major ? 'btn-primary' : 'btn-ghost');
    controls.append(pick('눈에 띄는 하자예요', true), pick('사용감 정도예요', false));
    if (!step.again) controls.append(button('하자가 아니에요', () => send('하자가 아니에요', () => post('act', { do: 'confirm', key, yes: false }))));
  } else if (step.do === 'choose') {
    for (const v of step.options) controls.append(button(key === 'battery' && typeof v === 'number' ? `${v}%` : String(v), () => send(String(v), () => post('act', { do: 'choose', key, value: v }))));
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
    if (step.can_say_off) controls.append(button('전원이 안 켜져요', () => send('전원이 안 켜져요', () => post('act', { do: 'answer', key: 'power', value: '안 켜짐' }))));
    if ((step.reuse || []).length) {
      const d = document.createElement('details');
      d.className = 'reuse';
      d.append(Object.assign(document.createElement('summary'), { textContent: '이미 올린 사진에 보여요' }));
      for (const fid of step.reuse) {
        const b = button('', () => send(`사진 ${st.photos[fid].no}에 보여요`, () => post('act', { do: 'use_photo', key, file_id: fid })));
        b.setAttribute('aria-label', `사진 ${st.photos[fid].no} 쓰기`);
        b.append(Object.assign(document.createElement('img'), { src: st.photos[fid].url, alt: `사진 ${st.photos[fid].no}` }));
        d.append(b);
      }
      controls.append(d);
    }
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
    lab.append(major, '눈에 띄는 하자 (찢어짐 · 깨짐 · 큰 얼룩) — 구매자에게 미리 표시하고 실제 사진을 붙여요');
    const unseen = Object.assign(document.createElement('input'), { type: 'checkbox' });
    const lab2 = document.createElement('label');
    lab2.className = 'check';
    lab2.append(unseen, '사진에 안 보이는 고장 (소리 · 충전 등)');
    unseen.checked = !!step.explain;
    controls.append(where, what, lab, lab2,
      button('하자 추가', () => send(`${where.value} ${what.value}${major.checked ? ' (눈에 띄는 하자)' : ''}`,
        () => post('act', { do: 'defect', where: where.value, what: what.value, major: major.checked, unseen: unseen.checked }))),
      button('더 없어요', () => send('더 없어요', () => post('act', { do: 'defects_done' })), 'btn-primary'));
  } else {
    for (const v of step.options) {
      const value = v === '몰라요' ? 'unknown' : v;
      controls.append(button(v, () => send(v, () => post('act', { do: 'answer', key, value }))));
    }
    if (!step.options.some(v => v !== '몰라요') || step.free || key === 'battery') {
      const inp = Object.assign(document.createElement('input'), {
        type: key === 'battery' ? 'number' : 'text', placeholder: key === 'battery' ? '숫자로 (예: 87)' : '직접 입력' });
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

  drawBadge(s);
  drawCover(s);
  drawRefs(s);

  // 사진 번호 = 서버가 정한 올린 순서 (사진을 빼도 바뀌지 않는다). 판매글 근거 표시에 같은 번호를 쓴다
  const photoNo = {};
  const box = $('photos');
  box.replaceChildren();
  Object.entries(s.photos).forEach(([fid, p]) => {
    const n = p.no;
    photoNo[fid] = n;
    const d = document.createElement('div');
    d.className = 'photo';
    const img = Object.assign(document.createElement('img'), { src: p.url, alt: p.labels.join(', ') || `사진 ${n}` });
    const cap = document.createElement('span');
    cap.className = 'cap';
    cap.textContent = `사진 ${n} · ${p.pending ? '확인 전' : p.labels.join(', ') || '안 씀'}`;
    d.append(img, cap);
    if (!p.pending) d.append(button('빼기', () => send(`사진 ${n} 뺄게요`,
      () => post('act', { do: 'retake', file_id: fid, reason: '사진을 뺐어요' }))));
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
  const busy = s.step && s.step.do === 'photo_check';
  for (const [g, title] of Object.entries(GROUPS)) {
    const mine = s.slots.filter(x => x.group === g);
    if (!mine.length) continue;
    const ul = document.createElement('ul');
    ul.className = 'slots';
    for (const x of mine) {
      const li = document.createElement('li');
      li.textContent = x.label + (x.need ? '' : ' (선택)');
      li.className = [x.settled && 'ok', !x.need && 'opt', s.step && s.step.key === x.key && 'now'].filter(Boolean).join(' ');
      // 선택 칸은 조르지 않는다 — 넣고 싶을 때 여기서
      if (!x.need && x.type === 'photo' && !x.photos.length && !(x.value && x.value.unseen) && x.status !== 'proposed' && !busy
          || !x.need && x.type !== 'photo' && !x.settled && !busy) li.append(button('넣기', () => {
        say('ai', x.ask);
        openSlot(x, s);
      }));
      // 잘못 넣은 답과 하자는 고칠 수 있다 — 사진은 사진 아래 [빼기] 로
      if (x.type === 'fact' && x.settled && !busy) li.append(button('고치기', () => { say('ai', x.ask); openSlot(x, s); }));
      if (x.key.startsWith('defect:') && x.status === 'confirmed' && !busy)
        li.append(button('지우기', () => send(`${x.label} 지울게요`, () => post('act', { do: 'defect_remove', key: x.key }))));
      ul.append(li);
    }
    sl.append(Object.assign(document.createElement('h3'), { textContent: title }), ul);
  }
}

function openSlot(x, s) {
  askedKey = null;
  drawControls({ ...x, do: x.type === 'photo' ? 'photo' : 'answer', reuse: Object.keys(s.photos) });
  controls.append(button('그만두기', () => show(st)));
  controls.scrollIntoView({ block: 'nearest' });
}

// 고른 정답 구도 — 여럿이면 바꿀 수 있다
function drawRefs(s) {
  const box = $('refs');
  box.replaceChildren();
  if (s.refs.length < 2) return;
  box.append(Object.assign(document.createElement('span'), { textContent: '대표사진 구도' }));
  for (const r of s.refs) {
    const on = s.ref && s.ref.file === r.file;
    const b = button('', () => send('구도를 바꿀게요', () => post('act', { do: 'ref', value: r.file })));
    b.classList.toggle('on', !!on);
    b.setAttribute('aria-pressed', String(!!on));
    b.disabled = on || s.cover.making || (s.step && s.step.do === 'photo_check');
    b.append(Object.assign(document.createElement('img'), { src: r.sketch_url, alt: r.note }));
    box.append(b);
  }
}

// 구매자가 글을 열기 전에 보는 하자 표시 — 눈에 띄는 하자만
function drawBadge(s) {
  const el = $('badge');
  el.hidden = !s.badge;
  if (s.badge) el.textContent = `⚠️ ${s.badge.text} — 다른 곳에 올릴 땐 제목 끝에 "${s.badge.title}"를 붙여 주세요`;
}

function drawCover(s) {
  const c = s.cover, el = $('cover'), box = $('cover-img');
  const real = c.mode === 'real';
  el.className = 'cover' + (s.ready ? ' done' : '');
  el.textContent = s.ready
    ? `✅ 완성 — ${real ? '큰 하자가 있어 대표사진도 실제 사진을 써요' : c.result ? '대표사진은 AI 이미지예요' : '이제 대표사진을 만들 수 있어요'}`
    : real ? '큰 하자가 있어 대표사진도 실제 사진을 쓸 거예요' : '필요한 게 다 모이면 대표사진을 AI 가 새로 만들어요';
  box.replaceChildren();
  if (!s.ready) return;
  const picture = (src, badge) => {
    const f = document.createElement('figure');
    f.append(Object.assign(document.createElement('img'), { src, alt: '대표사진' }),
             Object.assign(document.createElement('figcaption'), { textContent: badge }));
    if (s.badge) f.append(Object.assign(document.createElement('span'), { className: 'defect-badge', textContent: s.badge.text }));
    box.append(f);
  };
  if (real) {
    if (c.photos.length) picture(s.photos[c.photos[0]].url, '실제 사진');
    return;
  }
  if (c.result) {
    picture(c.result.url, 'AI 이미지');
    if (!c.result.passed) box.append(Object.assign(document.createElement('p'), { className: 'warn',
      textContent: '자동 검사를 통과하지 못했거나 확인하지 못했어요. 실제 사진과 다른 곳이 없는지 꼭 비교해 주세요.' }));
  }
  if (c.can_make) {
    const b = button(c.making ? '만드는 중…' : c.result ? '다시 만들기' : 'AI 로 대표사진 만들기', () => send('대표사진을 만들어 주세요', () => post('act', { do: 'cover' })), 'btn-primary');
    b.disabled = c.making;
    box.append(b);
  }
}

async function watchCover() {
  if (watching) return;
  watching = true;
  const id = st.id;
  try {
    while (st && st.id === id && st.cover.making) {
      await new Promise(ok => setTimeout(ok, 2000));
      if (!st || st.id !== id) break;
      const s = await call(`/api/sell/${id}`).catch(() => null);      // 한 번 끊겨도 계속 물어본다
      if (!s || !st || st.id !== id || s.cover.making) continue;
      st = s;
      if (s.message) say('err', s.message);
      drawPost(s);                                                    // 대화 입력칸은 건드리지 않는다
    }
  } finally {
    watching = false;
  }
}

async function start(fresh) {
  log.replaceChildren();
  askedKey = null;
  const id = !fresh && localStorage.getItem(KEY);
  if (id) {
    try { return show(await call(`/api/sell/${id}`)); } catch (e) {
      if (e.status !== 404) {      // 잠깐 끊긴 것 — 대화를 버리지 않는다
        say('err', e.message);
        controls.replaceChildren(button('다시 불러오기', () => start(false), 'btn-primary'));
        return;
      }
      localStorage.removeItem(KEY);
    }
  }
  st = null;
  document.querySelector('.post').hidden = true;
  say('ai', '안녕하세요! 판매글을 같이 준비해요. 어떤 물건을 파시나요?');
  const { kinds } = await call('/api/sell/kinds');
  controls.replaceChildren(...kinds.map(k => button(k.label, async () => {
    say('me', k.label);
    controls.querySelectorAll('button').forEach(x => x.disabled = true);
    try {
      show(await call(`/api/sell?kind=${k.key}`, { method: 'POST' }));
    } catch (e) {
      say('err', e.message);
      controls.querySelectorAll('button').forEach(x => x.disabled = false);
    }
  })));
}

$('restart').onclick = () => { if (confirm('처음부터 다시 할까요? 지금까지 한 내용은 사라져요.')) start(true); };
start(false).catch(e => say('err', e.message));
