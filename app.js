/* 범농협 채용공고 — 정적 뷰어
   data/jobs.json 을 읽어 진행중 공고를 마감임박순으로 보여 주고,
   카드를 누르면 상세 정보를 바텀시트(모바일) / 모달(데스크톱)로 연다. */
(() => {
  'use strict';

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const GROUP_LABEL = { all: '전체', finance: '중앙회·금융', affiliate: '경제·유통·계열사', coop: '농·축협' };
  const DATA_URL = 'data/jobs.json';

  const state = {
    jobs: [],
    group: 'all',
    cat: 'all',
    region: 'all',       // 시·도 (또는 본부 · 전국)
    sigungu: 'all',      // 선택한 시·도 안의 시·군·구(세부 지역)
    q: '',
    sort: 'deadline',
    incClosed: false,
    openId: null,
    meta: { generated_at: '', stats: {} },
  };

  /* ── 날짜 ─────────────────────────────────────────────── */
  const pad = (n) => String(n).padStart(2, '0');
  function todayUTC() {
    const d = new Date();
    return Date.UTC(d.getFullYear(), d.getMonth(), d.getDate());
  }
  function dayDiff(end) {
    if (!end) return null;
    const p = String(end).split('-').map(Number);
    if (p.length !== 3 || p.some((x) => Number.isNaN(x))) return null;
    return Math.round((Date.UTC(p[0], p[1] - 1, p[2]) - todayUTC()) / 86400000);
  }
  function fmtDate(s) {
    if (!s) return '';
    const [y, m, d] = String(s).split('-');
    if (!m || !d) return s;
    return `${y}.${m}.${d}`;
  }
  function fmtStamp(iso) {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    return `${d.getMonth() + 1}월 ${d.getDate()}일 ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }
  function ddayOf(job) {
    const n = dayDiff(job.end);
    if (n === null) return { n: null, label: '마감일 미정', cls: 'far', left: '' };
    if (n < 0) return { n, label: '마감', cls: 'closed', left: `${-n}일 전 마감` };
    if (n === 0) return { n, label: '오늘마감', cls: 'today', left: '오늘 마감' };
    if (n <= 3) return { n, label: `D-${n}`, cls: 'soon', left: `${n}일 남음` };
    return { n, label: `D-${n}`, cls: 'far', left: `${n}일 남음` };
  }

  /* ── 지역 파싱: 시·도 > 시·군·구 ───────────────────────────
     data 의 region 표기는 "전남 광양시" 처럼 시·도 + 세부 지역이거나,
     "경기 전체"(도 전역) · "서울 서울본부"(도 본부) · "본부 자산운용부(손해)" · "다수 지역" 처럼
     시·도 표기가 없는 값도 섞여 있다. 아래 규칙으로 (시·도, 세부 지역) 두 단계로 나눈다.
       1) 앞머리에 오는 시·도 이름 → sido (없으면 '본부')
       2) 남은 문자열이 비었거나 '전체' → '<시·도> 전체' (그 시·도 전역 공고)
       3) 남은 문자열이 '<시·도>본부' → '본부' (시·도 본부 사무소) */
  const SIDO_LIST = ['서울', '경기', '인천', '부산', '대구', '광주', '대전', '울산', '세종',
    '강원', '충북', '충남', '전북', '전남', '경북', '경남', '제주', '전국'];
  const SIDO_ORDER = ['서울', '경기', '인천', '부산', '대구', '광주', '대전', '울산', '세종',
    '강원', '충북', '충남', '전북', '전남', '경북', '경남', '제주', '전국', '본부'];

  function splitRegion(region) {
    const raw = String(region || '').replace(/\s+/g, ' ').trim();
    const flat = raw.replace(/\s+/g, '');
    let sido = '';
    for (const name of SIDO_LIST) {
      if (flat.startsWith(name)) { sido = name; break; }
    }
    if (!sido) {
      const rest = raw.replace(/^본부\s*/, '').trim();
      return { sido: '본부', sub: !rest || rest === '전체' ? '본부 전체' : rest };
    }
    const rest = (raw.startsWith(sido) ? raw.slice(sido.length) : flat.slice(sido.length)).trim();
    if (!rest || rest === '전체') return { sido, sub: `${sido} 전체` };
    if (rest.replace(/\s+/g, '') === `${sido}본부`) return { sido, sub: '본부' };
    return { sido, sub: rest };
  }

  /* 수집 데이터가 region_sido/region_sub 를 함께 주면 그대로 쓰고, 없으면 region 문자열에서 파싱한다. */
  function regionOf(job) {
    if (!job._sido) {
      const p = job.region_sido
        ? { sido: job.region_sido, sub: job.region_sub || `${job.region_sido} 전체` }
        : splitRegion(job.region);
      job._sido = p.sido;
      job._sub = p.sub;
    }
    return job;
  }

  /* ── 문자열 ───────────────────────────────────────────── */
  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }
  const squash = (s) => String(s || '').toLowerCase().replace(/\s+/g, '');

  function corpLabel(job) {
    const corp = (job.corp || '').trim();
    const office = (job.office || '').trim();
    if (!corp || corp === '농·축협' || corp === '농협계열사') return office || corp || '농협';
    return corp;
  }

  function displayTitle(job) {
    const t = (job.title_clean || '').trim();
    return t || (job.title || '').trim() || '(제목 없음)';
  }

  /* ── 데이터 ───────────────────────────────────────────── */
  let hayCache = new Map();
  function haystack(job) {
    if (hayCache.has(job.id)) return hayCache.get(job.id);
    const parts = [
      job.title, job.title_clean, job.corp, job.office, job.region, job.category,
      job.note, job.contact, job.extra, job.documents,
      (job.fields || []).map((f) => Object.values(f).filter((v) => typeof v === 'string').join(' ')).join(' '),
      (job.qualify || []).map((q) => `${q.label} ${q.text}`).join(' '),
    ];
    const hay = squash(parts.filter(Boolean).join(' '));
    hayCache.set(job.id, hay);
    return hay;
  }

  function inGroup(job) {
    return state.group === 'all' || job.group === state.group;
  }

  function passFilters(job, { ignoreCat = false, ignoreRegion = false, ignoreSigungu = false, ignoreQuery = false } = {}) {
    if (!inGroup(job)) return false;
    const d = dayDiff(job.end);
    const closed = d !== null && d < 0;
    if (closed && !state.incClosed) return false;
    if (!ignoreCat && state.cat !== 'all' && job.category !== state.cat) return false;
    if (!ignoreRegion) {
      if (state.region !== 'all' && regionOf(job)._sido !== state.region) return false;
      if (!ignoreSigungu && state.sigungu !== 'all' && regionOf(job)._sub !== state.sigungu) return false;
    }
    if (!ignoreQuery && state.q) {
      const q = squash(state.q);
      if (q && !haystack(job).includes(q)) return false;
    }
    return true;
  }

  function sortJobs(list) {
    const arr = list.slice();
    if (state.sort === 'latest') {
      arr.sort((a, b) => (b.seq || 0) - (a.seq || 0));
      return arr;
    }
    arr.sort((a, b) => {
      const da = dayDiff(a.end);
      const db = dayDiff(b.end);
      const ca = da === null ? 1 : da < 0 ? 2 : 0;
      const cb = db === null ? 1 : db < 0 ? 2 : 0;
      if (ca !== cb) return ca - cb;               // 진행중 → 미정 → 마감
      if (ca === 0) return (da - db) || (b.seq - a.seq);
      if (ca === 2) return (db - da) || (b.seq - a.seq); // 최근 마감 먼저
      return (b.seq || 0) - (a.seq || 0);
    });
    return arr;
  }

  /* ── 렌더: 요약 ───────────────────────────────────────── */
  function renderStats() {
    const jobs = state.jobs;
    const open = jobs.filter((j) => (dayDiff(j.end) ?? 1) >= 0).length;
    const today = jobs.filter((j) => dayDiff(j.end) === 0).length;
    const d3 = jobs.filter((j) => {
      const d = dayDiff(j.end);
      return d !== null && d >= 0 && d <= 3;
    }).length;
    $('#statOpen').textContent = open.toLocaleString('ko-KR');
    $('#statToday').textContent = today.toLocaleString('ko-KR');
    $('#statD3').textContent = d3.toLocaleString('ko-KR');
    $('#statAll').textContent = jobs.length.toLocaleString('ko-KR');

    const stamp = fmtStamp(state.meta.generated_at);
    const parts = [];
    if (stamp) parts.push(`${stamp} 기준`);
    parts.push(`전체 ${jobs.length.toLocaleString('ko-KR')}건 수집`);
    $('#stampText').textContent = parts.join(' · ');
    $('#footStamp').textContent = stamp ? `데이터 기준 ${stamp}` : '데이터 기준 —';
  }

  /* ── 렌더: 칩 ─────────────────────────────────────────── */
  function countBy(list, keyFn) {
    const m = new Map();
    list.forEach((j) => {
      const k = keyFn(j);
      if (k) m.set(k, (m.get(k) || 0) + 1);
    });
    return m;
  }

  function renderChips() {
    // 채용구분: 현재 법인·기간 조건 안에서의 분포
    const baseForCat = state.jobs.filter((j) => passFilters(j, { ignoreCat: true, ignoreRegion: true, ignoreQuery: true }));
    const catCount = countBy(baseForCat, (j) => j.category);
    const catOrder = [...catCount.entries()].sort((a, b) => b[1] - a[1]);
    const catWrap = $('#catChips');
    catWrap.innerHTML = '';
    catWrap.appendChild(chipEl('전체', 'cat', 'all', baseForCat.length));
    catOrder.forEach(([name, n]) => catWrap.appendChild(chipEl(name, 'cat', name, n)));

    // 지역(시·도)
    const baseForRegion = state.jobs.filter((j) => passFilters(j, { ignoreRegion: true, ignoreQuery: true }));
    const regCount = countBy(baseForRegion, (j) => regionOf(j)._sido);
    const regionOrder = [...regCount.entries()].sort((a, b) => {
      const ia = SIDO_ORDER.indexOf(a[0]);
      const ib = SIDO_ORDER.indexOf(b[0]);
      return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
    });
    const regWrap = $('#regionChips');
    regWrap.innerHTML = '';
    if (state.region !== 'all' && !regCount.has(state.region)) state.region = 'all';  // 조건 변경으로 사라진 선택 해제
    regWrap.appendChild(chipEl('전체', 'region', 'all', baseForRegion.length));
    regionOrder.forEach(([name, n]) => regWrap.appendChild(chipEl(name, 'region', name, n)));

    renderSigunguChips();
  }

  /* 시·도를 고른 뒤에만 나타나는 시·군·구(세부 지역) 줄 */
  function renderSigunguChips() {
    const row = $('#sigunguRow');
    const wrap = $('#sigunguChips');
    wrap.innerHTML = '';
    if (state.region === 'all') {
      row.hidden = true;
      return;
    }
    row.hidden = false;
    $('#sigunguLabel').textContent = state.region === '본부' ? '부서'
      : state.region === '전국' ? '지역' : '시·군·구';

    const base = state.jobs.filter((j) => passFilters(j, { ignoreSigungu: true, ignoreQuery: true }));
    const counts = countBy(base, (j) => regionOf(j)._sub);
    const whole = `${state.region} 전체`;
    if (state.sigungu !== 'all' && !counts.has(state.sigungu)) state.sigungu = 'all';  // 사라진 세부 지역 선택은 초기화
    const entries = [...counts.entries()].sort((a, b) => {
      const wa = a[0] === whole ? 0 : 1;
      const wb = b[0] === whole ? 0 : 1;
      if (wa !== wb) return wa - wb;
      return (b[1] - a[1]) || a[0].localeCompare(b[0], 'ko');
    });
    wrap.appendChild(chipEl('전체', 'sigungu', 'all', base.length));
    entries.forEach(([name, n]) => wrap.appendChild(chipEl(name, 'sigungu', name, n)));
  }

  function chipEl(label, kind, value, count) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'chip';
    b.dataset.kind = kind;
    b.dataset.value = value;
    const active = state[kind] === value;
    b.setAttribute('aria-pressed', active ? 'true' : 'false');
    b.innerHTML = `${esc(label)}<span class="n">${count}</span>`;
    b.addEventListener('click', () => {
      state[kind] = value;
      if (kind === 'region') state.sigungu = 'all';  // 시·도를 바꾸면 시·군·구 선택은 초기화
      syncControls();
      renderChips();
      renderList();
    });
    return b;
  }

  /* ── 렌더: 카드 ───────────────────────────────────────── */
  function cardHTML(job) {
    const d = ddayOf(job);
    const corp = corpLabel(job);
    const meta = [];
    if (corp && (job.corp === '농·축협' || job.corp === '농협계열사')) {
      if (job.region) meta.push(esc(job.region));
    } else {
      if (job.office) meta.push(esc(job.office));
      if (job.region) meta.push(esc(job.region));
    }
    const title = displayTitle(job);
    const tFlat = title.replace(/\s+/g, '');
    const fieldNames = [...new Set((job.fields || []).map((f) => f.field).filter(Boolean))]
      .filter((f) => {
        const fFlat = f.replace(/\s+/g, '');
        return !tFlat.includes(fFlat) && !fFlat.includes(tFlat);
      });
    const fieldTxt = fieldNames.slice(0, 2).join(' · ');
    const period = job.end
      ? `${fmtDate(job.start || job.end)} ~ ${fmtDate(job.end)}`
      : '접수기간 미정';
    const closed = d.n !== null && d.n < 0;
    return `
      <li class="job${closed ? ' is-closed' : ''}">
        <button class="job-hit" type="button" data-id="${esc(job.id)}" aria-haspopup="dialog">
          <div class="job-top">
            <span class="badge cat">${esc(job.category || '채용')}</span>
            <span class="badge corp ${esc(job.group || '')}">${esc(corp)}</span>
            <span class="dday ${d.cls}">${esc(d.label)}</span>
          </div>
          <h3 class="job-title">${esc(title)}</h3>
          <div class="job-meta">
            ${meta.map((m, i) => `<span>${i ? '<i class="sep">·</i>' : ''}${m}</span>`).join('')}
            ${fieldTxt ? `<span><i class="sep">·</i>${esc(fieldTxt)}</span>` : ''}
          </div>
          <div class="job-date">
            <span>접수 <b>${esc(period)}</b></span>
            <span class="left ${closed ? '' : d.cls}">${esc(d.left)}</span>
          </div>
        </button>
      </li>`;
  }

  function renderList() {
    const list = sortJobs(state.jobs.filter((j) => passFilters(j)));
    const wrap = $('#jobList');
    wrap.innerHTML = list.map(cardHTML).join('');
    $('#listCount').textContent = list.length.toLocaleString('ko-KR');
    $('#listCountUnit').textContent = state.incClosed ? '건 · 마감 포함' : '건 · 진행중';
    $('#empty').hidden = list.length > 0;
    $('#loadError').hidden = true;
    $$('.job-hit', wrap).forEach((btn) => {
      btn.addEventListener('click', () => openSheet(btn.dataset.id));
    });
  }

  /* ── 지원서 작성 ────────────────────────────────────────
     공식 상세 화면의 '입사지원서 작성(수정)' 은 폼을 /encoSpt/encoSpt.do 로 POST 하지만
     세션 쿠키가 없는 새 탭에서는 302 가 반복된다. 같은 화면을 쿼리스트링으로 열면
     (jbnfSqno=공고번호, jbnfTinm=공고명) 로그인·본인확인 단계부터 바로 열리고 공고명도 보인다. */
  const APPLY_URL = 'https://with.nonghyup.com/encoSpt/encoSpt.do';

  function applyURL(job) {
    const t = (job.title || job.title_clean || '').trim();
    const q = new URLSearchParams({ jbnfSqno: String(job.id) });
    if (t) q.set('jbnfTinm', t);
    return `${APPLY_URL}?${q.toString()}`;
  }

  function syncApplyButton(job, d) {
    const btn = $('#sheetApply');
    const closed = d.n !== null && d.n < 0;
    if (closed) {
      btn.removeAttribute('href');
      btn.setAttribute('role', 'button');
      btn.setAttribute('aria-disabled', 'true');
      btn.dataset.state = 'closed';
      btn.innerHTML = '지원 마감';
    } else {
      btn.href = applyURL(job);
      btn.removeAttribute('role');
      btn.removeAttribute('aria-disabled');
      delete btn.dataset.state;
      btn.innerHTML = '지원서 작성하기 <span class="ext" aria-hidden="true">↗</span>';
    }
  }

  /* ── 상세 ─────────────────────────────────────────────── */
  function parseNote(text) {
    const out = [];
    let cur = null;
    String(text || '').split('\n').forEach((raw) => {
      const t = raw.trim();
      if (!t) {
        if (cur && cur.type !== 'kv') out.push({ type: 'gap' });
        return;
      }
      const sec = t.match(/^[\[【]\s*(.+?)\s*[\]】]$/);
      if (sec) { out.push({ type: 'sec', v: sec[1] }); cur = null; return; }
      const kv = t.match(/^[-•·*]\s*([^:：]{1,18})\s*[:：]\s*(.+)$/);
      if (kv) { const o = { type: 'kv', k: kv[1].trim(), v: kv[2].trim() }; out.push(o); cur = o; return; }
      const bullet = t.match(/^[-•·*※]\s*(.+)$/);
      if (bullet) { const o = { type: 'b', v: bullet[1].trim() }; out.push(o); cur = o; return; }
      if (cur && (cur.type === 'kv' || cur.type === 'b' || cur.type === 't')) { cur.v += '\n' + t; return; }
      const o = { type: 't', v: t };
      out.push(o);
      cur = o;
    });
    return out;
  }

  function noteHTML(blocks) {
    return blocks.map((b) => {
      if (b.type === 'sec') return `<div class="nb-sec">[${esc(b.v)}]</div>`;
      if (b.type === 'kv') return `<div class="nb-kv"><span class="k">${esc(b.k)}</span><span class="v">${esc(b.v)}</span></div>`;
      if (b.type === 'b') return `<div class="nb-b">${esc(b.v)}</div>`;
      if (b.type === 'gap') return '<div class="nb-gap"></div>';
      return `<div class="nb-t">${esc(b.v)}</div>`;
    }).join('');
  }

  const KEY_INFO = /직무|급여|임금|시급|연봉|월급|수당|근무지|근무형태|근무시간|채용인원|모집인원|계약기간|고용형태|업무내용|담당업무/;

  function firstField(job, keys) {
    for (const f of job.fields || []) {
      for (const k of keys) {
        const v = f[k];
        if (v) return String(v);
      }
    }
    return '';
  }

  function keyInfo(job, blocks) {
    const out = [];
    const seen = new Set();
    blocks.forEach((b) => {
      if (b.type !== 'kv') return;
      if (!KEY_INFO.test(b.k)) return;
      const key = b.k.replace(/\s/g, '');
      if (seen.has(key)) return;
      if (/^0\s*(명|인|건)?$/.test(b.v.trim())) return; // '0명' 같은 미기재 값은 핵심 정보에서 제외
      seen.add(key);
      out.push({ k: b.k, v: b.v });
    });
    const field = firstField(job, ['field']);
    if (field && !out.some((o) => /직무|분야/.test(o.k))) out.unshift({ k: '채용분야', v: field });
    const head = firstField(job, ['headcount']);
    if (head && !/^0\s*(명|인|건)?$/.test(head.trim()) && !out.some((o) => /인원/.test(o.k))) {
      out.push({ k: '채용인원', v: head });
    }
    return out.slice(0, 8);
  }

  function fieldsTable(job) {
    const rows = job.fields || [];
    if (!rows.length) return '';
    const heads = [];
    rows.forEach((r) => (r._cols || []).forEach(([h]) => {
      if (h && !heads.includes(h)) heads.push(h);
    }));
    if (!heads.length) return '';
    const body = rows.map((r) => {
      const map = new Map((r._cols || []).map(([h, v]) => [h, v]));
      return `<tr>${heads.map((h) => `<td>${esc(map.get(h) || '')}</td>`).join('')}</tr>`;
    }).join('');
    return `<div class="table-wrap"><table class="mini">
      <thead><tr>${heads.map((h) => `<th>${esc(h)}</th>`).join('')}</tr></thead>
      <tbody>${body}</tbody></table></div>`;
  }

  function buildSheet(job) {
    const d = ddayOf(job);
    const corp = corpLabel(job);
    const blocks = parseNote(job.note);
    const info = keyInfo(job, blocks);
    const parts = [];

    $('#sheetBadges').innerHTML = `
      <span class="badge cat">${esc(job.category || '채용')}</span>
      <span class="badge corp ${esc(job.group || '')}">${esc(corp)}</span>
      <span class="dday ${d.cls}">${esc(d.label)}</span>`;
    $('#sheetTitle').textContent = displayTitle(job);

    const metaBits = [];
    if (job.period_text) metaBits.push(`<span>${esc(job.period_text)}</span>`);
    else if (job.period) metaBits.push(`<span>${esc(job.period)}</span>`);
    if (job.region) metaBits.push(`<span><b>지역</b> ${esc(job.region)}</span>`);
    if (job.office && job.office !== corp) metaBits.push(`<span><b>사무소</b> ${esc(job.office)}</span>`);
    $('#sheetMeta').innerHTML = metaBits.join('');

    if (info.length) {
      parts.push(`<section class="sec"><h3>핵심 정보</h3>
        <div class="kv-grid">${info.map((o) => `<div class="kv"><span class="k">${esc(o.k)}</span><span class="v">${esc(o.v)}</span></div>`).join('')}</div>
      </section>`);
    }

    const ft = fieldsTable(job);
    if (ft) parts.push(`<section class="sec"><h3>모집분야</h3>${ft}</section>`);

    if (job.note) {
      parts.push(`<section class="sec"><h3>채용 안내 (참고사항)</h3>
        <div class="note-box">${noteHTML(blocks)}</div></section>`);
    }

    if ((job.qualify || []).length) {
      parts.push(`<section class="sec"><h3>지원자격 및 우대사항</h3>
        <dl class="qual-list">${job.qualify.map((q) => `<div class="qual"><dt>${esc(q.label || '지원자격')}</dt><dd>${esc(q.text)}</dd></div>`).join('')}</dl>
      </section>`);
    }

    if ((job.process || []).length) {
      const steps = job.process.map((p, i) => {
        const arrow = i ? '<div class="flow-arrow" aria-hidden="true">›</div>' : '';
        return `${arrow}<div class="flow-step">${esc(p.step)}${p.desc ? `<small>${esc(p.desc)}</small>` : ''}</div>`;
      }).join('');
      parts.push(`<section class="sec"><h3>전형절차</h3><div class="flow">${steps}</div></section>`);
    }

    const announceRows = [];
    if (job.doc_result_date) announceRows.push(['서류합격자 발표일', fmtDate(job.doc_result_date)]);
    else if (job.doc_result) announceRows.push(['서류합격자 발표', job.doc_result]);
    if (job.announce) announceRows.push(['발표방법', job.announce]);
    if (job.apply_method) announceRows.push(['접수방법', job.apply_method]);
    if (announceRows.length) {
      parts.push(`<section class="sec"><h3>발표 · 접수</h3><dl class="info-rows">
        ${announceRows.map(([k, v]) => `<div class="info-row"><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('')}
      </dl></section>`);
    }

    if (job.etc) {
      parts.push(`<section class="sec"><h3>유의사항</h3>
        <div class="note-box">${noteHTML(parseNote(job.etc))}</div></section>`);
    }

    if (job.documents) {
      parts.push(`<section class="sec"><details class="fold"><summary>제출서류 보기</summary>
        <div class="fold-body">${esc(job.documents)}</div></details></section>`);
    }

    if (job.contact) {
      parts.push(`<section class="sec"><h3>문의처</h3>
        <div class="contact-box">${esc(job.contact)}</div></section>`);
    }

    if (job.extra) {
      parts.push(`<section class="sec"><h3>기타</h3><div class="note-box"><div class="nb-t">${esc(job.extra)}</div></div></section>`);
    }

    parts.push(`<section class="sec"><p class="foot-fine" style="margin:0">
      표시 내용은 공식 사이트 공고를 자동으로 정리한 것입니다. 지원 전
      <b>범농협 채용시스템 원문</b>에서 접수기간·자격요건을 다시 확인하세요.
    </p></section>`);

    $('#sheetBody').innerHTML = parts.join('');
    syncApplyButton(job, d);
    const link = $('#sheetLink');
    link.href = job.url || 'https://with.nonghyup.com/jbnf/jbnfLst.do';
  }

  const sheet = $('#sheet');
  const scrim = $('#scrim');

  function openSheet(id) {
    const job = state.jobs.find((j) => j.id === id);
    if (!job) return;
    state.openId = id;
    buildSheet(job);
    sheet.hidden = false;
    scrim.hidden = false;
    sheet.scrollTop = 0;
    $('#sheetBody').scrollTop = 0;
    requestAnimationFrame(() => {
      sheet.classList.add('open');
      scrim.classList.add('show');
      document.body.classList.add('lock');
      $('#sheetClose').focus({ preventScroll: true });
    });
    if (history.replaceState) history.replaceState(null, '', `#job=${id}`);
  }

  function closeSheet() {
    const id = state.openId;
    state.openId = null;
    sheet.classList.remove('open');
    scrim.classList.remove('show');
    document.body.classList.remove('lock');
    setTimeout(() => {
      if (state.openId) return;
      sheet.hidden = true;
      scrim.hidden = true;
    }, 300);
    if (id && history.replaceState) history.replaceState(null, '', location.pathname + location.search);
  }

  /* ── 컨트롤 동기화 ───────────────────────────────────── */
  function syncControls() {
    $$('#groupSeg button').forEach((b) => b.setAttribute('aria-selected', b.dataset.group === state.group ? 'true' : 'false'));
    $$('#sortSeg button').forEach((b) => b.setAttribute('aria-selected', b.dataset.sort === state.sort ? 'true' : 'false'));
    const active = state.group !== 'all' || state.cat !== 'all' || state.region !== 'all'
      || state.sigungu !== 'all' || state.q || state.incClosed;
    $('#resetAll').hidden = !active;
    $('#topReset').hidden = !active;
    $('#qClear').hidden = !state.q;
  }

  function toast(msg) {
    const el = $('#toast');
    el.textContent = msg;
    el.hidden = false;
    requestAnimationFrame(() => el.classList.add('show'));
    clearTimeout(toast._t);
    toast._t = setTimeout(() => {
      el.classList.remove('show');
      setTimeout(() => { el.hidden = true; }, 200);
    }, 1900);
  }

  /* ── 이벤트 ───────────────────────────────────────────── */
  function bind() {
    $('#groupSeg').addEventListener('click', (e) => {
      const b = e.target.closest('button[data-group]');
      if (!b) return;
      state.group = b.dataset.group;
      syncControls();
      renderChips();
      renderList();
    });
    $('#sortSeg').addEventListener('click', (e) => {
      const b = e.target.closest('button[data-sort]');
      if (!b) return;
      state.sort = b.dataset.sort;
      syncControls();
      renderList();
    });
    $('#incClosed').addEventListener('change', (e) => {
      state.incClosed = e.target.checked;
      syncControls();
      renderChips();
      renderList();
    });

    let t = null;
    $('#q').addEventListener('input', (e) => {
      const v = e.target.value;
      clearTimeout(t);
      t = setTimeout(() => {
        state.q = v.trim();
        syncControls();
        renderChips();
        renderList();
      }, 130);
    });

    const reset = () => {
      state.group = 'all'; state.cat = 'all'; state.region = 'all'; state.sigungu = 'all'; state.q = '';
      state.incClosed = false;
      $('#q').value = '';
      $('#incClosed').checked = false;
      syncControls(); renderChips(); renderList();
    };
    $('#resetAll').addEventListener('click', reset);
    $('#emptyReset').addEventListener('click', reset);
    $('#topReset').addEventListener('click', reset);
    $('#qClear').addEventListener('click', () => {
      $('#q').value = '';
      state.q = '';
      syncControls(); renderChips(); renderList();
      $('#q').focus();
    });

    $('#sheetClose').addEventListener('click', closeSheet);
    scrim.addEventListener('click', closeSheet);
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && state.openId) closeSheet();
      if (e.key === '/' && document.activeElement !== $('#q')) {
        e.preventDefault();
        $('#q').focus();
      }
    });

    $('#sheetApply').addEventListener('click', (e) => {
      if (e.currentTarget.dataset.state === 'closed') {
        e.preventDefault();
        toast('이미 마감된 공고예요 · 원문에서 내용을 확인해 주세요');
      }
    });

    $('#sheetCopy').addEventListener('click', async () => {
      const id = state.openId;
      if (!id) return;
      const url = `${location.origin}${location.pathname}#job=${id}`;
      try {
        await navigator.clipboard.writeText(url);
        toast('공고 링크를 복사했어요');
      } catch {
        toast(url);
      }
    });

    // 시트 아래로 쓸어 내려 닫기 (모바일)
    let startY = null;
    const grab = $('#sheetGrab');
    grab.addEventListener('touchstart', (e) => { startY = e.touches[0].clientY; }, { passive: true });
    grab.addEventListener('touchmove', (e) => {
      if (startY === null) return;
      const dy = Math.max(0, e.touches[0].clientY - startY);
      sheet.style.transform = `translateY(${dy}px)`;
    }, { passive: true });
    grab.addEventListener('touchend', (e) => {
      const dy = Math.max(0, (e.changedTouches[0]?.clientY || 0) - (startY || 0));
      sheet.style.transform = '';
      startY = null;
      if (dy > 90) closeSheet();
    });
  }

  /* ── 시작 ─────────────────────────────────────────────── */
  async function boot() {
    bind();
    try {
      const res = await fetch(DATA_URL, { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      state.jobs = (data.jobs || []).map((j) => ({ ...j, id: String(j.id) }));
      state.meta = { generated_at: data.generated_at || '', stats: data.stats || {} };
      hayCache = new Map();
      renderStats();
      syncControls();
      renderChips();
      renderList();
      const m = (location.hash || '').match(/job=([\w-]+)/);
      if (m) {
        const id = m[1];
        if (state.jobs.some((j) => j.id === id)) openSheet(id);
      }
    } catch (err) {
      $('#loadErrorSub').textContent = `${err.message || '알 수 없는 오류'} · 잠시 뒤 새로고침해 주세요.`;
      $('#loadError').hidden = false;
      $('#stampText').textContent = '데이터를 불러오지 못했어요';
    }
    $('#retryBtn').addEventListener('click', () => { location.reload(); });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
