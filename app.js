/* 범농협 채용공고 — 정적 뷰어
   data/jobs.json 을 읽어 진행중 공고를 마감임박순으로 보여 주고,
   카드를 누르면 상세 정보를 바텀시트(모바일) / 모달(데스크톱)로 연다. */
(() => {
  'use strict';

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const GROUP_LABEL = { all: '전체', finance: '중앙회·금융', affiliate: '경제·유통·계열사', coop: '농·축협' };
  const DATA_URL = 'data/jobs.json';
  const STATS_URL = 'data/stats.json';
  const DETAIL_BASE = 'https://with.nonghyup.com/jbnf/jbnfDtl.do';

  const state = {
    jobs: [],
    view: 'jobs',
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
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }
  // 링크는 http(s) 주소만 허용한다(공고 데이터에 javascript: 등이 섞여도 실행하지 않도록).
  function safeHref(u) {
    const s = String(u == null ? '' : u).trim();
    return /^https?:\/\//i.test(s) && !/[\u0000-\u001f\u007f]/.test(s) ? s : '';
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
    const baseForCat = state.jobs.filter((j) => !mapSkipped(j) && passFilters(j, { ignoreCat: true, ignoreRegion: true, ignoreQuery: true }));
    const catCount = countBy(baseForCat, (j) => j.category);
    const catOrder = [...catCount.entries()].sort((a, b) => b[1] - a[1]);
    const catWrap = $('#catChips');
    catWrap.innerHTML = '';
    catWrap.appendChild(chipEl('전체', 'cat', 'all', baseForCat.length));
    catOrder.forEach(([name, n]) => catWrap.appendChild(chipEl(name, 'cat', name, n)));

    // 지역(시·도)
    const baseForRegion = state.jobs.filter((j) => !mapSkipped(j) && passFilters(j, { ignoreRegion: true, ignoreQuery: true }));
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

    const base = state.jobs.filter((j) => !mapSkipped(j) && passFilters(j, { ignoreSigungu: true, ignoreQuery: true }));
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
      refresh();
    });
    return b;
  }

  /* ── 렌더: 카드 ───────────────────────────────────────── */
  const PRECISION_LABEL = { exact: '정확 위치', sigungu: '시·군·구 대표', sido: '시·도 대표', hq: '본부 위치' };
  const PRECISION_RANK = { exact: 0, sigungu: 1, sido: 2, hq: 3 };

  function geoTag(precision) {
    if (!precision) return '';
    return `<span class="geo-tag ${esc(precision)}">${esc(PRECISION_LABEL[precision] || '대표 위치')}</span>`;
  }

  function cardHTML(job, withGeo = false) {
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
            ${withGeo ? geoTag(job.geo && job.geo.precision) : ''}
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

  /* 공고 목록과 지도를 함께 다시 그린다(필터가 바뀔 때). */
  function refresh() {
    renderList();
    if (state.view === 'map') renderMap({ fit: true });
  }

  /* ── 채용지도 ────────────────────────────────────────────
     위도·경도(data/jobs.json 의 geo)는 scripts/geocode_jobs.py 가 미리 계산해 둔다.
     지도는 Leaflet + OpenStreetMap/CARTO 타일 + markercluster 로 그리고, API 키는 쓰지 않는다.
     같은 좌표(본부·시·군·구 대표 위치)의 공고는 마커 하나에 모아 팝업 안에서 모두 고를 수 있다. */
  const SEL = '#map';
  const MAP = {
    inited: false, failed: false, map: null, group: null,
    list: [], places: [], placeMap: new Map(), selected: null, fitted: false,
  };
  const HOME = { center: [36.35, 127.85], zoom: 7 };
  const LIST_LIMIT = 300;

  const hasGeo = (job) => !!(job.geo && Number.isFinite(job.geo.lat) && Number.isFinite(job.geo.lng));
  const placeKeyOf = (geo) => `${geo.lat.toFixed(3)},${geo.lng.toFixed(3)}`;

  /* 채용지도는 지역 농·축협(전국 1,000여 개 조합) 공고를 그리지 않는다.
     중앙회·금융·경제·유통·계열사 공고만 지도·목록·요약에 올리고, 농·축협은 채용공고 탭에서 본다. */
  const MAP_OFF_GROUP = 'coop';
  function mapSkipped(job) {
    return state.view === 'map' && job.group === MAP_OFF_GROUP;
  }

  function mapJobs() {
    return state.jobs.filter((j) => !mapSkipped(j) && hasGeo(j) && passFilters(j));
  }

  function buildPlaces(jobs) {
    const map = new Map();
    jobs.forEach((j) => {
      const key = placeKeyOf(j.geo);
      let p = map.get(key);
      if (!p) {
        p = { key, lat: j.geo.lat, lng: j.geo.lng, precision: j.geo.precision,
          rank: PRECISION_RANK[j.geo.precision] ?? 3, label: j.geo.label || '', jobs: [] };
        map.set(key, p);
      }
      const rank = PRECISION_RANK[j.geo.precision] ?? 3;
      if (rank < p.rank) { p.rank = rank; p.precision = j.geo.precision; p.label = j.geo.label || p.label; }
      p.jobs.push(j);
    });
    return [...map.values()].sort((a, b) => b.jobs.length - a.jobs.length);
  }

  function pinIcon(precision) {
    const cls = precision === 'exact' ? '' : ` ${precision}`;
    const size = precision === 'exact' ? 16 : precision === 'sigungu' ? 14 : 12;
    return L.divIcon({
      className: 'map-pin-wrap',
      html: `<span class="map-pin${cls}" style="width:${size}px;height:${size}px"></span>`,
      iconSize: [size, size], iconAnchor: [size / 2, size / 2], popupAnchor: [0, -size / 2],
    });
  }

  function clusterIcon(cluster) {
    const n = cluster.getAllChildMarkers().reduce((s, m) => s + (m.__jobs || 1), 0);
    const size = n < 10 ? 38 : n < 50 ? 46 : 54;
    return L.divIcon({
      className: `map-cluster ${n < 10 ? 'c1' : n < 50 ? 'c2' : 'c3'}`,
      html: `<span>${n}</span>`, iconSize: [size, size],
    });
  }

  function popupHTML(place) {
    const shown = sortJobs(place.jobs).slice(0, 8);
    const more = place.jobs.length - shown.length;
    return `<div class="pop">
      <div class="pop-head">${geoTag(place.precision)}<strong>${place.jobs.length}건</strong></div>
      <p class="pop-place">${esc(place.label)}</p>
      <div class="pop-list">${shown.map((j) => `
        <button type="button" class="pop-job" data-id="${esc(j.id)}">
          <span class="pop-t">${esc(displayTitle(j))}</span>
          <span class="pop-m">${esc(corpLabel(j))} · ${esc(ddayOf(j).label)} · ${esc(fmtDate(j.end) || '마감일 미정')}</span>
        </button>`).join('')}</div>
      ${more > 0 ? `<p class="pop-more">${more}건 더 있어요 · 옆 목록에서 볼 수 있어요</p>` : ''}
    </div>`;
  }

  function initMap() {
    const el = $('#mapCanvas');
    if (!window.L) {
      MAP.failed = true;
      el.innerHTML = '<p class="map-fallback">지도를 불러오지 못했어요. 목록 탭에서는 그대로 볼 수 있어요.</p>';
      $('#mapError').hidden = false;
      return;
    }
    MAP.map = L.map(el, {
      center: HOME.center, zoom: HOME.zoom, minZoom: 6, maxZoom: 18,
      zoomControl: true, scrollWheelZoom: true,
    });
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> 기여자',
    }).addTo(MAP.map);
    MAP.group = (typeof L.markerClusterGroup === 'function')
      ? L.markerClusterGroup({
        showCoverageOnHover: false, maxClusterRadius: 46, spiderfyOnMaxZoom: true,
        disableClusteringAtZoom: 15, spiderfyDistanceMultiplier: 1.6,
        iconCreateFunction: clusterIcon, chunkedLoading: true,
      })
      : L.layerGroup();
    MAP.map.addLayer(MAP.group);
    MAP.map.on('moveend', () => { if (!MAP.selected) renderMapList(); });
    MAP.map.on('click', () => {
      if (!MAP.selected) return;
      MAP.selected = null;
      renderMapList();
    });
    MAP.inited = true;
    window.addEventListener('resize', () => { if (MAP.map) MAP.map.invalidateSize(); });
  }

  /* 카드 높이만큼 지도가 늦게 잡히므로 화면에 붙은 뒤 크기를 다시 알려 준다 */
  function layoutMap() {
    if (!MAP.map) return;
    setTimeout(() => MAP.map.invalidateSize(), 80);
    setTimeout(() => MAP.map.invalidateSize(), 320);
  }

  function updateMapSummary(list, places) {
    const exact = list.filter((j) => j.geo.precision === 'exact').length;
    $('#mapTotal').textContent = list.length.toLocaleString('ko-KR');
    $('#mapExact').textContent = exact.toLocaleString('ko-KR');
    $('#mapApprox').textContent = (list.length - exact).toLocaleString('ko-KR');
    $('#mapPlaces').textContent = places.length.toLocaleString('ko-KR');
    const stamp = fmtStamp(state.meta.generated_at);
    $('#mapStamp').textContent = [stamp ? `${stamp} 기준` : '',
      `공고 ${list.length.toLocaleString('ko-KR')}건 · 마커 ${places.length.toLocaleString('ko-KR')}곳`]
      .filter(Boolean).join(' · ');
  }

  function renderMap({ fit = false } = {}) {
    MAP.list = mapJobs();
    MAP.places = buildPlaces(MAP.list);
    MAP.placeMap = new Map(MAP.places.map((p) => [p.key, p]));
    if (MAP.selected && !MAP.placeMap.has(MAP.selected)) MAP.selected = null;
    updateMapSummary(MAP.list, MAP.places);
    if (!MAP.inited) initMap();
    if (!MAP.inited) { renderMapList(); return; }
    const marks = new Map();
    MAP.group.clearLayers();
    MAP.places.forEach((p) => {
      const m = L.marker([p.lat, p.lng], {
        icon: pinIcon(p.precision), keyboard: true,
        title: `${p.jobs.length}건 · ${p.label}`,
        alt: `${p.jobs.length}건 · ${p.label}`,
      });
      m.__jobs = p.jobs.length;
      m.bindPopup(popupHTML(p), { maxWidth: 320, minWidth: 220, autoPanPadding: [26, 26] });
      m.on('click', () => {
        MAP.selected = p.key;
        renderMapList();
      });
      MAP.group.addLayer(m);
      marks.set(p.key, m);
    });
    MAP.marks = marks;
    renderMapList();
    // 필터를 바꿨을 때 지금 보이는 범위에 결과가 하나도 없으면 그 결과로 지도를 옮긴다
    if (fit && MAP.list.length && mapScopeJobs().length === 0) fitMap();
  }

  function mapScopeJobs() {
    if (MAP.selected && MAP.placeMap.has(MAP.selected)) {
      return MAP.placeMap.get(MAP.selected).jobs.slice();
    }
    const bounds = MAP.map && MAP.inited ? MAP.map.getBounds() : null;
    if (!bounds) return MAP.list.slice();
    return MAP.list.filter((j) => bounds.contains([j.geo.lat, j.geo.lng]));
  }

  function renderMapList() {
    const scope = mapScopeJobs();
    const shown = sortJobs(scope);
    const wrap = $('#mapJobList');
    const place = MAP.selected ? MAP.placeMap.get(MAP.selected) : null;
    wrap.innerHTML = shown.slice(0, LIST_LIMIT).map((j) => cardHTML(j, true)).join('');
    wrap.hidden = shown.length === 0;
    $('#mapEmpty').hidden = shown.length > 0;
    $('#mapCount').textContent = shown.length.toLocaleString('ko-KR');
    $('#mapClearSel').hidden = !place;
    let scopeText = place
      ? `· ${place.label.length > 22 ? `${place.label.slice(0, 22)}…` : place.label}`
      : '· 현재 지도 범위';
    if (shown.length > LIST_LIMIT) scopeText += ` · 상위 ${LIST_LIMIT}건`;
    $('#mapScope').textContent = scopeText;
    $$('.job-hit', wrap).forEach((btn) => {
      btn.addEventListener('click', () => openSheet(btn.dataset.id));
    });
  }

  function fitMap() {
    if (!MAP.map) return;
    MAP.selected = null;
    const pts = MAP.list.map((j) => [j.geo.lat, j.geo.lng]);
    if (!pts.length) { MAP.map.setView(HOME.center, HOME.zoom); renderMapList(); return; }
    if (pts.length === 1) { MAP.map.setView(pts[0], 13, { animate: false }); renderMapList(); return; }
    MAP.map.fitBounds(L.latLngBounds(pts).pad(0.12), { maxZoom: 12, animate: false });
    renderMapList();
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
    link.href = safeHref(job.url) || 'https://with.nonghyup.com/jbnf/jbnfLst.do';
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
    if (history.replaceState) history.replaceState(null, '', `#job=${id}`);  }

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
    if (id) setHash(hashForView());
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
      refresh();
    });
    $('#sortSeg').addEventListener('click', (e) => {
      const b = e.target.closest('button[data-sort]');
      if (!b) return;
      state.sort = b.dataset.sort;
      syncControls();
      refresh();
    });
    $('#incClosed').addEventListener('change', (e) => {
      state.incClosed = e.target.checked;
      syncControls();
      renderChips();
      refresh();
    });

    let t = null;
    $('#q').addEventListener('input', (e) => {
      const v = e.target.value;
      clearTimeout(t);
      t = setTimeout(() => {
        state.q = v.trim();
        syncControls();
        renderChips();
        refresh();
      }, 130);
    });

    const reset = () => {
      state.group = 'all'; state.cat = 'all'; state.region = 'all'; state.sigungu = 'all'; state.q = '';
      state.incClosed = false;
      $('#q').value = '';
      $('#incClosed').checked = false;
      syncControls(); renderChips(); refresh();
    };
    $('#resetAll').addEventListener('click', reset);
    $('#emptyReset').addEventListener('click', reset);
    $('#topReset').addEventListener('click', reset);
    $('#qClear').addEventListener('click', () => {
      $('#q').value = '';
      state.q = '';
      syncControls(); renderChips(); refresh();
      $('#q').focus();
    });

    $('#sheetClose').addEventListener('click', closeSheet);
    scrim.addEventListener('click', closeSheet);
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && state.openId) closeSheet();
      if (e.key === '/' && state.view === 'jobs' && document.activeElement !== $('#q')) {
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

    /* ── 채용공고 / 채용통계 / 채용지도 탭 ── */
    $('#viewTabs').addEventListener('click', (e) => {
      const b = e.target.closest('button[data-view]');
      if (!b || b.dataset.view === state.view) return;
      setView(b.dataset.view);
      window.scrollTo({ top: 0, behavior: 'smooth' });
    });

    /* ── 채용지도 도구 ── */
    $('#mapFit').addEventListener('click', fitMap);
    $('#mapEmptyFit').addEventListener('click', fitMap);
    $('#mapClearSel').addEventListener('click', () => {
      MAP.selected = null;
      renderMapList();
    });
    document.addEventListener('click', (e) => {
      const b = e.target.closest('.pop-job');
      if (b) openSheet(b.dataset.id);
    });

    $('#periodSeg').addEventListener('click', (e) => {
      const b = e.target.closest('button[data-period]');
      if (!b) return;
      stats.period = b.dataset.period;
      syncStatsControls();
      renderStatsView();
    });
    $('#corpSeg').addEventListener('click', (e) => {
      const b = e.target.closest('button[data-corp]');
      if (!b) return;
      stats.corp = b.dataset.corp;
      syncStatsControls();
      renderStatsView();
    });
    $('#scopeSeg').addEventListener('click', (e) => {
      const b = e.target.closest('button[data-scope]');
      if (!b) return;
      stats.scope = b.dataset.scope;
      syncStatsControls();
      renderStatsView();
    });
    $('#yearSel').addEventListener('change', (e) => {
      stats.year = e.target.value;
      syncMonthToYear();
      renderStatsView();
    });
    $('#monthSel').addEventListener('change', (e) => {
      stats.month = e.target.value;
      renderStatsView();
    });
    $('#chart').addEventListener('click', (e) => {
      const b = e.target.closest('.bar');
      if (!b) return;
      if (stats.period === 'month') {
        stats.month = b.dataset.key;
        $('#monthSel').value = stats.month;
      } else {
        stats.year = b.dataset.key;
        syncMonthToYear();
        fillYearOptions();
      }
      renderStatsView();
    });
    $('#deptTable').addEventListener('click', (e) => {
      const b = e.target.closest('.dept-hit');
      if (!b) return;
      const name = b.closest('.dept-row').dataset.dept;
      stats.openDept = stats.openDept === name ? null : name;
      renderStatsView();
    });
    $('#statsRetry').addEventListener('click', () => {
      stats.loaded = false;
      $('#statsError').hidden = true;
      ensureStats();
    });
    window.addEventListener('hashchange', onHash);
  }

  /* ── 채용통계 뷰 ────────────────────────────────────────
     data/stats.json — 농협중앙회·NH농협은행 공고의 영구 누적본.
     부서·조직 단위(…부·센터·단·실·처·부문·연구소·개발원·교육원·육원·수련원)만 집계하고,
     접수 시작일이 속한 달·연도로 묶는다. scripts/scrape_nh_jobs.py 의 dept_of() 와 같은 규칙. */
  const SCOPE_LABEL = { all: '전체', hq: '본부 부서만', branch: '지부·영업부만' };
  const DEPT_DROP = new Set(['본부', '본부전체', '전체', '다수지역', 'NH농협은행', '농협은행', '농협중앙회', '중앙본부']);
  const CORP_PREFIX = ['NH농협은행', '농협은행', '농협중앙회', '중앙본부'];
  const ORG_SUFFIXES = ['부문', '연구소', '개발원', '교육원', '수련원', '센터', '육원', '부', '단', '실', '처'];
  const NOT_UNIT_TAIL = ['재단'];
  const BRANCH_TAIL = ['지점장', '지점', '출장소'];
  const BRANCH_MARK = ['<출>', '(출)', '（출）', '자치운영위원회'];
  const REGIONAL_MARK = ['지부', '영업부', '사업부', '본부', '관리단', '지원단', '추진단',
    '센터', '교육원', '육원', '수련원'];
  const HQ_KEYS = ['NH농협카드', '고객행복센터', '디지털여신센터', '창업농지원센터'];
  const NH_CARD = 'NH농협카드';

  const flatName = (s) => String(s || '').replace(/\s+/g, '');

  function stripCorpPrefix(s) {
    let t = String(s || '').replace(/\s+/g, ' ').trim();
    let hit = true;
    while (hit) {
      hit = false;
      for (const p of CORP_PREFIX) {
        if (t.startsWith(p)) { t = t.slice(p.length).trim(); hit = true; }
      }
    }
    if (t.startsWith('NH ')) t = t.slice(3).trim();
    return t;
  }
  const normDept = (s) => stripCorpPrefix(s).replace(/\s*[\(（][^()（）]*[\)）]\s*$/, '').trim();

  function isOrgUnit(s) {
    const f = flatName(s);
    if (!f || DEPT_DROP.has(f) || NOT_UNIT_TAIL.some((m) => f.endsWith(m))) return false;
    return ORG_SUFFIXES.some((m) => f.endsWith(m));
  }
  function isBranchOffice(s) {
    const f = flatName(stripCorpPrefix(s));
    if (!f || DEPT_DROP.has(f)) return true;
    if (BRANCH_MARK.some((m) => f.includes(m))) return true;
    if (BRANCH_TAIL.some((m) => f.endsWith(m))) return true;
    return f.includes(',') || f.includes('、');
  }
  const isRegional = (s) => {
    const f = flatName(s);
    return REGIONAL_MARK.some((m) => f.includes(m));
  };
  const isHqUnit = (s) => {
    const f = flatName(s);
    return HQ_KEYS.some((m) => f.includes(m));
  };
  function sidoRest(region) {
    const reg = String(region || '').replace(/\s+/g, ' ').trim();
    const flat = reg.replace(/\s+/g, '');
    for (const name of SIDO_LIST) {
      if (flat.startsWith(name)) {
        const i = reg.indexOf(name);
        return reg.slice(i + name.length).trim();
      }
    }
    return reg;
  }
  /* 수집기가 dept/dept_scope 를 넣어 주지만, 혹시 빠진 옛 기록은 앱에서 같은 규칙으로 뽑는다. */
  function deptOf(region, office) {
    const reg = String(region || '').replace(/\s+/g, ' ').trim();
    const off = normDept(office);
    if (flatName(stripCorpPrefix(office)) === NH_CARD || flatName(off) === NH_CARD) return [NH_CARD, 'hq'];
    if (flatName(reg).startsWith('본부')) {
      const cand = normDept(reg.replace(/^본부\s*/, ''));
      for (const name of [cand, off]) {
        if (isOrgUnit(name)) return [name, 'hq'];
      }
      return ['', ''];
    }
    if (isBranchOffice(office)) return ['', ''];
    if (isOrgUnit(off)) {
      if (isHqUnit(off)) return [off, 'hq'];
      return [off, isRegional(off) ? 'branch' : 'hq'];
    }
    const cand = normDept(sidoRest(reg));
    if (isOrgUnit(cand)) return [cand, isHqUnit(cand) ? 'hq' : 'branch'];
    return ['', ''];
  }

  const stats = {
    loaded: false,
    loading: false,
    meta: null,
    jobs: [],
    period: 'month',
    year: '',
    month: '',
    corp: 'all',
    scope: 'all',
    openDept: null,
  };

  function statJob(j) {
    if (j._ready) return j;
    if (!j.dept || !j.dept_scope) {
      const [d, sc] = deptOf(j.region, j.office);
      if (!j.dept) j.dept = d;
      if (!j.dept_scope) j.dept_scope = sc;
    }
    j._month = (j.start || j.end || '').slice(0, 7);
    j._year = j._month.slice(0, 4);
    j._date = j.start || j.end || '';
    j._ready = true;
    return j;
  }

  const todayStr = () => {
    const d = new Date();
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  };
  const fmtShort = (s) => (s ? `${s.slice(5, 7)}.${s.slice(8, 10)}` : '');
  const statsYears = () => [...new Set(stats.jobs.map((j) => j._year).filter(Boolean))].sort().reverse();
  const scopeName = () => SCOPE_LABEL[stats.scope] || SCOPE_LABEL.all;
  const corpName = () => (stats.corp === 'all' ? '전체 법인' : stats.corp);

  async function ensureStats() {
    if (stats.loaded || stats.loading) return;
    stats.loading = true;
    try {
      const res = await fetch(STATS_URL, { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      stats.jobs = (data.jobs || []).map(statJob);
      stats.meta = data;
      stats.loaded = true;
      $('#statsError').hidden = true;
      initStatsControls();
      renderStatsView();
    } catch (err) {
      $('#statsStamp').textContent = '통계 데이터를 불러오지 못했어요';
      $('#statsErrorSub').textContent = `${err.message || '알 수 없는 오류'} · 잠시 뒤 새로고침해 주세요.`;
      $('#statsError').hidden = false;
    } finally {
      stats.loading = false;
    }
  }

  function initStatsControls() {
    const years = statsYears();
    const now = new Date();
    const curYear = String(now.getFullYear());
    if (!years.length) { stats.year = curYear; stats.month = pad(now.getMonth() + 1); return; }
    if (!years.includes(stats.year)) stats.year = curYear && years.includes(curYear) ? curYear : years[0];
    const counts = new Map();
    stats.jobs.forEach((j) => {
      if (j._year !== stats.year || !j._month) return;
      const m = j._month.slice(5, 7);
      counts.set(m, (counts.get(m) || 0) + 1);
    });
    const withData = [...counts.keys()].sort();
    const curMonth = pad(now.getMonth() + 1);
    if (!counts.has(stats.month)) {
      stats.month = stats.year === curYear && counts.has(curMonth)
        ? curMonth
        : (withData[withData.length - 1] || curMonth);
    }
    fillYearOptions();
    fillMonthOptions();
    syncStatsControls();
  }

  function fillYearOptions() {
    const years = statsYears();
    const list = years.length ? years : [stats.year];
    $('#yearSel').innerHTML = list.map((y) => `<option value="${esc(y)}">${esc(y)}년</option>`).join('');
    if (!list.includes(stats.year)) stats.year = list[0];
    $('#yearSel').value = stats.year;
  }

  function fillMonthOptions(scoped) {
    const counts = new Map();
    (scoped || scopeJobs()).forEach((j) => {
      if (j._year !== stats.year || !j._month) return;
      const m = j._month.slice(5, 7);
      counts.set(m, (counts.get(m) || 0) + 1);
    });
    const opts = [];
    for (let i = 1; i <= 12; i += 1) {
      const m = pad(i);
      const n = counts.get(m) || 0;
      opts.push(`<option value="${m}">${i}월${n ? ` · ${n}건` : ''}</option>`);
    }
    $('#monthSel').innerHTML = opts.join('');
    $('#monthSel').value = stats.month;
  }

  function syncStatsControls() {
    $$('#periodSeg button').forEach((b) => b.setAttribute('aria-selected', b.dataset.period === stats.period ? 'true' : 'false'));
    $$('#corpSeg button').forEach((b) => b.setAttribute('aria-selected', b.dataset.corp === stats.corp ? 'true' : 'false'));
    $$('#scopeSeg button').forEach((b) => b.setAttribute('aria-selected', b.dataset.scope === stats.scope ? 'true' : 'false'));
    $('#monthWrap').hidden = stats.period !== 'month';
  }

  function scopeJobs() {
    return stats.jobs.filter((j) => j.dept
      && (stats.corp === 'all' || j.corp === stats.corp)
      && (stats.scope === 'all' || j.dept_scope === stats.scope));
  }

  const inPeriod = (j) => (stats.period === 'month'
    ? j._month === `${stats.year}-${stats.month}`
    : j._year === stats.year);

  function syncMonthToYear() {
    const months = stats.jobs.filter((j) => j._year === stats.year && j._month)
      .map((j) => j._month.slice(5, 7)).sort();
    if (!months.includes(stats.month)) stats.month = months[months.length - 1] || stats.month;
  }

  function renderStatsView() {
    if (!stats.loaded) return;
    const scoped = scopeJobs();
    const periodJobs = scoped.filter(inPeriod);
    if (stats.period === 'month') fillMonthOptions(scoped);
    renderStatsKpis(periodJobs, scoped);
    renderChart(scoped);
    renderDeptTable(periodJobs);
    renderStatsNote();
    const stamp = fmtStamp((stats.meta && stats.meta.generated_at) || '');
    $('#statsStamp').textContent = `${stamp ? `${stamp} 기준 · ` : ''}농협중앙회·NH농협은행 ${stats.jobs.length.toLocaleString('ko-KR')}건 누적`;
  }

  function renderStatsKpis(periodJobs, scoped) {
    const depts = new Map();
    periodJobs.forEach((j) => depts.set(j.dept, (depts.get(j.dept) || 0) + 1));
    const top = [...depts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], 'ko'))[0];
    const openNow = scoped.filter((j) => (j.end || '') >= todayStr()).length;
    const label = stats.period === 'month'
      ? `${stats.year}년 ${Number(stats.month)}월`
      : `${stats.year}년`;
    $('#kpis').innerHTML = `
      <div class="kpi accent">
        <span class="k">${esc(label)} 공고</span>
        <strong class="v">${periodJobs.length.toLocaleString('ko-KR')}<small>건</small></strong>
        <span class="d">부서·조직 공고 · 접수 시작일 기준</span>
      </div>
      <div class="kpi">
        <span class="k">채용한 부서</span>
        <strong class="v">${depts.size.toLocaleString('ko-KR')}<small>곳</small></strong>
        <span class="d">부·센터·단 등 조직 단위</span>
      </div>
      <div class="kpi">
        <span class="k">최다 채용 부서</span>
        <strong class="v dept">${top ? esc(top[0]) : '–'}</strong>
        <span class="d">${top ? `${top[1]}건` : '해당 기간 공고 없음'}</span>
      </div>
      <div class="kpi">
        <span class="k">현재 진행중</span>
        <strong class="v">${openNow.toLocaleString('ko-KR')}<small>건</small></strong>
        <span class="d">${esc(corpName())} · ${esc(scopeName())}</span>
      </div>`;
  }

  function renderChart(scoped) {
    const bars = [];
    if (stats.period === 'month') {
      const y = stats.year;
      const counts = new Map();
      scoped.forEach((j) => {
        if (j._month.startsWith(`${y}-`)) counts.set(j._month.slice(5, 7), (counts.get(j._month.slice(5, 7)) || 0) + 1);
      });
      for (let i = 1; i <= 12; i += 1) {
        const m = pad(i);
        bars.push({ key: m, label: `${i}월`, n: counts.get(m) || 0, active: m === stats.month });
      }
      $('#chartTitle').textContent = `${y}년 월별 채용 추이`;
    } else {
      const counts = new Map();
      scoped.forEach((j) => { if (j._year) counts.set(j._year, (counts.get(j._year) || 0) + 1); });
      const years = [...counts.keys()].sort();
      (years.length ? years : [stats.year]).forEach((y) => {
        bars.push({ key: y, label: `${y}년`, n: counts.get(y) || 0, active: y === stats.year });
      });
      $('#chartTitle').textContent = '연도별 채용 추이';
    }
    const max = Math.max(1, ...bars.map((b) => b.n));
    const H = window.innerWidth <= 420 ? 116 : 130;
    const total = bars.reduce((s, b) => s + b.n, 0);
    $('#chartSub').textContent = `합계 ${total}건 · ${corpName()} · ${scopeName()}`;
    $('#chart').innerHTML = bars.map((b) => `
      <button class="bar" type="button" data-key="${esc(b.key)}" aria-pressed="${b.active}"
        aria-label="${esc(b.label)} ${b.n}건">
        <span class="bar-col">
          <span class="bar-val">${b.n || ''}</span>
          <span class="bar-fill${b.n ? '' : ' zero'}" style="height:${b.n ? Math.max(5, Math.round((b.n / max) * H)) : 3}px"></span>
        </span>
        <span class="bar-lb">${esc(b.label)}</span>
      </button>`).join('');
  }

  function renderDeptTable(periodJobs) {
    const map = new Map();
    periodJobs.forEach((j) => {
      let e = map.get(j.dept);
      if (!e) { e = { dept: j.dept, corp: new Set(), n: 0, last: '', jobs: [] }; map.set(j.dept, e); }
      e.n += 1;
      e.corp.add(j.corp);
      if (j._date > e.last) e.last = j._date;
      e.jobs.push(j);
    });
    const rows = [...map.values()].sort((a, b) => b.n - a.n
      || (a.last < b.last ? 1 : a.last > b.last ? -1 : 0)
      || a.dept.localeCompare(b.dept, 'ko'));
    if (stats.openDept && !map.has(stats.openDept)) stats.openDept = null;
    $('#deptEmpty').hidden = rows.length > 0;
    $('#deptHead').hidden = rows.length === 0;
    $('#deptSub').textContent = `${rows.length}곳 · ${periodJobs.length}건`;
    $('#deptTable').innerHTML = rows.map((e, i) => {
      const open = stats.openDept === e.dept;
      const corp = e.corp.size > 1 ? `${e.corp.size}개 법인` : [...e.corp][0] || '';
      const detail = open ? `<div class="dept-detail">${e.jobs.map((j) => `
        <a class="dept-job" href="${esc(`${DETAIL_BASE}?jbnfSqno=${j.id}`)}" target="_blank" rel="noopener">
          <span class="dj-title">${esc(j.title_clean || j.title || '공고')}</span>
          <span class="dj-meta">${esc([j.corp, j.category, j.period || `${fmtDate(j.start)} ~ ${fmtDate(j.end)}`].filter(Boolean).join(' · '))} ↗</span>
        </a>`).join('')}</div>` : '';
      return `<div class="dept-row${open ? ' open' : ''}" data-dept="${esc(e.dept)}">
        <button class="dept-hit" type="button" aria-expanded="${open}">
          <span class="rank">${i + 1}</span>
          <span class="name">${esc(e.dept)}</span>
          <span class="corp">${esc(corp)}</span>
          <span class="n">${e.n}<small>건</small></span>
          <span class="last">${esc(fmtShort(e.last) || '–')}</span>
          <span class="chev" aria-hidden="true"></span>
        </button>
        ${detail}
      </div>`;
    }).join('');
  }

  function renderStatsNote() {
    const all = stats.jobs;
    const withDept = all.filter((j) => j.dept).length;
    const stamp = fmtStamp((stats.meta && stats.meta.generated_at) || '');
    $('#statsNote').innerHTML = `부·센터·단·실·처·연구소 등 조직 단위 공고만 집계하며, 공고는 <b>접수 시작일</b>이 속한 달로 묶습니다.
      수집 범위는 범농협 채용시스템 보관분(2026년 8월 이후)이고, 매일 3회 자동 수집으로 누적됩니다.
      현재 농협중앙회·NH농협은행 <b>${all.length.toLocaleString('ko-KR')}건</b> 중 부서 집계 <b>${withDept.toLocaleString('ko-KR')}건</b>${stamp ? ` · ${stamp} 기준` : ''}.`;
  }

  function setHash(h) {
    if (!history.replaceState) return;
    const base = location.pathname + location.search;
    if ((h || '') === (location.hash || '')) return;
    history.replaceState(null, '', h ? base + h : base);
  }

  /* 상단 필터 패널은 공고 탭과 지도 탭이 함께 쓰도록 자리만 옮긴다. */
  function placeFilters(view) {
    const panel = $('#filterPanel');
    const slot = view === 'map' ? $('#mapFilterSlot') : $('#jobFilterSlot');
    if (panel && slot && panel.parentElement !== slot) slot.appendChild(panel);
  }

  /* 채용지도 탭에서는 '농·축협' 세그먼트를 감춘다(지도에 그리지 않는 법인이므로).
     채용공고·채용통계 탭으로 돌아가면 다시 보인다. */
  function syncMapFilters() {
    const btn = $('#groupSeg button[data-group="coop"]');
    if (btn) btn.hidden = state.view === 'map';
  }

  const hashForView = () => (state.view === 'map' ? '#map' : state.view === 'stats' ? '#stats' : '');

  function setView(view, { hash = true } = {}) {
    if (state.openId) closeSheet();
    const prevMap = state.view === 'map';
    state.view = view;
    syncMapFilters();
    $('#viewJobs').hidden = view !== 'jobs';
    $('#viewStats').hidden = view !== 'stats';
    $('#viewMap').hidden = view !== 'map';
    placeFilters(view);
    $$('#viewTabs button').forEach((b) => b.setAttribute('aria-selected', b.dataset.view === view ? 'true' : 'false'));
    document.body.classList.toggle('view-stats', view === 'stats');
    document.body.classList.toggle('view-map', view === 'map');
    if (view === 'stats') {
      ensureStats();
      if (hash) setHash('#stats');
      return;
    }
    if (view === 'map') {
      // 채용공고 탭에서 '농·축협'만 골라 둔 채 지도로 넘어오면 지도가 비므로 '전체'로 돌린다
      if (state.group === MAP_OFF_GROUP) {
        state.group = 'all';
        syncControls();
      }
      renderChips();   // 칩 건수도 지도 기준(농·축협 제외)으로 다시 센다
      renderMap();
      if (!MAP.fitted) { MAP.fitted = true; fitMap(); }
      layoutMap();
      if (hash) setHash('#map');
      return;
    }
    if (prevMap) renderChips();   // 지도 기준으로 센 칩 건수를 농·축협 포함으로 되돌린다
    if (hash) setHash('');
  }

  function onHash() {
    const h = location.hash || '';
    if (h === '#map') { setView('map', { hash: false }); return; }
    if (h === '#stats') { setView('stats', { hash: false }); return; }
    const m = h.match(/job=([\w-]+)/);
    if (m) {
      const id = m[1];
      if (state.view === 'map') renderMapList();
      else setView('jobs', { hash: false });
      if (state.jobs.some((j) => j.id === id)) openSheet(id);
      return;
    }
    if (state.view !== 'jobs') setView('jobs', { hash: false });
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
      const hash = location.hash || '';
      if (hash === '#map') {
        setView('map', { hash: false });
        window.scrollTo({ top: 0 });
      } else if (hash === '#stats') {
        setView('stats', { hash: false });
        window.scrollTo({ top: 0 });
      } else {
        setView('jobs', { hash: false });
        const m = hash.match(/job=([\w-]+)/);
        if (m) {
          const id = m[1];
          if (state.jobs.some((j) => j.id === id)) openSheet(id);
        }
      }
    } catch (err) {
      $('#loadErrorSub').textContent = `${err.message || '알 수 없는 오류'} · 잠시 뒤 새로고침해 주세요.`;
      $('#loadError').hidden = false;
      $('#stampText').textContent = '데이터를 불러오지 못했어요';
      if (location.hash === '#stats' || location.hash === '#map') setView(location.hash.slice(1), { hash: false });
    }
    $('#retryBtn').addEventListener('click', () => { location.reload(); });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
