#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
범농협 채용공고 수집기 (with.nonghyup.com/jbnf/jbnfLst.do)

- 목록: POST /jbnf/jbnfLst.do  (pageIndex, 10건/페이지)
- 상세: GET  /jbnf/jbnfDtl.do?jbnfSqno=<번호>
- 현재 진행 중인 공고 전량 + 최근 마감(기본 14일) 공고만 수집한다.
- 이미 수집된 마감 공고의 상세는 data/jobs.json 에서 재사용한다.
- 목록은 끝 페이지까지 모두 훑어, `농협중앙회`·`NH농협은행` 공고는 마감 여부와 상관없이
  data/stats.json 에 영구 누적한다(채용통계 탭의 월간·연간·부서 통계 원본).

사용:
    python3 scripts/scrape_nh_jobs.py                # 전체 증분 수집
    python3 scripts/scrape_nh_jobs.py --max-details 12 --max-pages 3   # 파서 점검용
"""
from __future__ import annotations

import argparse
import datetime as dt
import html as htmllib
import http.cookiejar
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from html.parser import HTMLParser

BASE = "https://with.nonghyup.com"
LIST_URL = BASE + "/jbnf/jbnfLst.do"
DETAIL_URL = BASE + "/jbnf/jbnfDtl.do"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_PATH = os.path.join(ROOT, "data", "jobs.json")
STATS_PATH = os.path.join(ROOT, "data", "stats.json")
GEO_PATH = os.path.join(ROOT, "data", "geo_cache.json")
CACHE_PATH = os.path.join(ROOT, "data", ".detail_cache.json")
LIST_CACHE_PATH = os.path.join(ROOT, "data", ".list_cache.json")
KST = dt.timezone(dt.timedelta(hours=9))

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

# ── 법인 분류 ────────────────────────────────────────────────────────────────
FINANCE_KEYS = ("중앙회", "금융지주", "농협은행", "농협생명", "농협손해보험",
                "NH농협금융", "NH농협은행", "NH농협생명", "NH농협손해보험")


def group_of(corp: str) -> str:
    c = (corp or "").replace(" ", "")
    if any(k in c for k in FINANCE_KEYS):
        return "finance"
    if c.endswith("농협") or c.endswith("축협"):
        return "coop"
    return "affiliate"


REGIONS = ["서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종",
           "경기", "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주"]


def clean_title(title: str, corp: str = "") -> str:
    """공고명 앞의 [법인] 표기를 떼어 낸다. [긴급] 같은 접두어는 그대로 둔다."""
    t = (title or "").strip()
    c = (corp or "").replace(" ", "")
    for _ in range(3):
        m = re.match(r"^\[([^\]]{2,40})\]\s*", t)
        if not m:
            break
        tag = m.group(1).replace(" ", "")
        is_corp = ("농협" in tag or "축협" in tag or tag.startswith("NH")
                   or (c and tag in c))
        if not is_corp:
            break
        rest = t[m.end():].strip()
        if not rest:
            break
        t = rest
    return t or (title or "").strip()


def region_main(region: str) -> str:
    r = (region or "").replace(" ", "")
    for name in REGIONS:
        if r.startswith(name):
            return name
    if r.startswith("전국"):
        return "전국"
    return "본부"


STATS_CORPS = ("농협중앙회", "NH농협은행")

# ── 부서·조직 단위 추출 ──────────────────────────────────────────────────────
# 채용통계는 공고의 사무소·지역 표기에서 '부서·조직 단위'만 뽑아 집계한다.
#   포함 : ~부(지부·영업부·사업부·지역본부) ·~센터 ·~단 ·~실 ·~처 ·~부문
#          ·~연구소 ·~개발원 ·~교육원 ·~육원 ·~수련원, 그리고 NH농협카드(NH카드분사)
#   제외 : 일반 영업점·출장소(~지점·~지점장·~출장소·~<출>·~(출)), 구내식당 자치운영위원회,
#          '경주,구미,영천,포항'처럼 영업점을 여러 곳 적은 표기, 법인명만 있는 표기
#   scope: 본부 직속(region '본부 …'·'본부 전체')은 hq,
#          지역 지부·영업부·사업부·지역본부·지역 금융센터·지역 단·지역 교육/수련원은 branch.
# 앱(app.js)의 deptOf() 와 같은 규칙이어야 한다.
DEPT_DROP = {"본부", "본부전체", "전체", "다수지역", "NH농협은행", "농협은행", "농협중앙회", "중앙본부"}
CORP_PREFIXES = ("NH농협은행", "농협은행", "농협중앙회", "중앙본부")
# 부서·조직 이름의 끝말
ORG_SUFFIXES = ("부문", "연구소", "개발원", "교육원", "수련원", "센터", "육원", "부", "단", "실", "처")
# '…단'으로 끝나지만 부서가 아닌 이름
NOT_UNIT_TAIL = ("재단",)
# 일반 영업점·출장소 표기
BRANCH_TAIL = ("지점장", "지점", "출장소")
BRANCH_MARK = ("<출>", "(출)", "（출）", "자치운영위원회")
# 지역 조직을 뜻하는 표기 — 걸리면 branch, 아니면 본부 직속(hq)
REGIONAL_MARK = ("지부", "영업부", "사업부", "본부", "관리단", "지원단", "추진단",
                 "센터", "교육원", "육원", "수련원")
# 지역 표기가 없는 사무소명 중 본부 직속으로 보는 조직
HQ_KEYS = ("NH농협카드", "고객행복센터", "디지털여신센터", "창업농지원센터")
NH_CARD = "NH농협카드"


def strip_corp_prefix(name: str) -> str:
    """'NH농협은행 전주시지부' → '전주시지부', 'NH 송탄지점' → '송탄지점'."""
    t = " ".join((name or "").split())
    for p in CORP_PREFIXES:
        while t.startswith(p):
            t = t[len(p):].strip()
    if t.startswith("NH "):
        t = t[3:].strip()
    return t


def norm_dept_name(name: str) -> str:
    """부서명 정리: 앞 법인 표기 제거, 괄호 접미어 제거('자산운용부(손해)' → '자산운용부')."""
    t = strip_corp_prefix(name)
    t = re.sub(r"\s*[\(（][^()（）]*[\)）]\s*$", "", t).strip()
    return t


def _flat(name: str) -> str:
    return (name or "").replace(" ", "")


def is_org_unit(name: str) -> bool:
    """부서·조직 단위 이름인지(…부·센터·단·실·처·부문·연구소·개발원·교육원·육원·수련원)."""
    flat = _flat(name)
    if not flat or flat in DEPT_DROP or flat.endswith(NOT_UNIT_TAIL):
        return False
    return flat.endswith(ORG_SUFFIXES)


def is_branch_office(name: str) -> bool:
    """일반 영업점·출장소 표기인지(…지점·…지점장·…출장소·…<출>·…(출)·자치운영위원회·복수 지점)."""
    flat = _flat(strip_corp_prefix(name))
    if not flat or flat in DEPT_DROP:
        return True
    if any(m in flat for m in BRANCH_MARK):
        return True
    if flat.endswith(BRANCH_TAIL):
        return True
    return "," in flat or "、" in flat


def _is_regional(name: str) -> bool:
    """지부·영업부·사업부·(지역)본부·지역 단·지역 금융센터·지역 교육/수련원 같은 지역 조직 이름인지."""
    flat = _flat(name)
    return any(m in flat for m in REGIONAL_MARK)


def _is_hq_unit(name: str) -> bool:
    flat = _flat(name)
    return any(k in flat for k in HQ_KEYS)


def _sido_rest(region: str) -> str:
    """시·도 접두어를 떼고 남은 지역 표기('경기 경기본부' → '경기본부')."""
    reg = " ".join((region or "").split())
    for name in REGIONS + ["전국"]:
        if reg.replace(" ", "").startswith(name):
            idx = reg.find(name)
            return reg[idx + len(name):].strip()
    return reg


def dept_of(region: str, office: str) -> tuple[str, str]:
    """공고의 지역·사무소 표기에서 부서·조직 단위 이름을 뽑는다.

    반환: (부서명, 'hq' 본부 직속 | 'branch' 지역 조직 | '' 없음)
    """
    reg = " ".join((region or "").split())
    off = norm_dept_name(office)
    # NH농협은행 NH카드분사 → NH농협카드 (이름에 '부'가 없어 따로 잡는다)
    if _flat(strip_corp_prefix(office)) == NH_CARD or _flat(off) == NH_CARD:
        return NH_CARD, "hq"
    # region 이 '본부 …' → 본부 직속 부서
    if _flat(reg).startswith("본부"):
        cand = norm_dept_name(re.sub(r"^본부\s*", "", reg))
        for name in (cand, off):
            if is_org_unit(name):
                return name, "hq"
        return "", ""
    # 일반 영업점·출장소 공고는 부서 집계에서 뺀다
    if is_branch_office(office):
        return "", ""
    if is_org_unit(off):
        # 사무소가 지역 표기 없는 조직명이면 본부 직속(예: 지역 '경기 의왕시' + office '정보보안부')
        if _is_hq_unit(off):
            return off, "hq"
        return off, ("branch" if _is_regional(off) else "hq")
    cand = norm_dept_name(_sido_rest(reg))
    if is_org_unit(cand):
        if _is_hq_unit(cand):
            return cand, "hq"
        return cand, "branch"
    return "", ""


def split_region(region: str) -> tuple[str, str]:
    """지역 표기를 (시·도, 시·군·구/세부 지역) 두 단계로 나눈다.

    예) "전남 광양시"        -> ("전남", "광양시")
        "경기 전체"          -> ("경기", "경기 전체")      # 도 전역
        "서울 서울본부"      -> ("서울", "본부")           # 시·도 본부
        "본부 자산운용부(손해)" -> ("본부", "자산운용부(손해)")
        "다수 지역"          -> ("본부", "다수 지역")
    """
    raw = re.sub(r"\s+", " ", (region or "").strip())
    flat = raw.replace(" ", "")
    sido = ""
    for name in REGIONS + ["전국"]:
        if flat.startswith(name):
            sido = name
            break
    if not sido:
        rest = re.sub(r"^본부\s*", "", raw).strip()
        return "본부", "본부 전체" if not rest or rest == "전체" else rest
    rest = raw[len(sido):].strip() if raw.startswith(sido) else flat[len(sido):]
    if not rest or rest == "전체":
        return sido, f"{sido} 전체"
    if rest.replace(" ", "") == f"{sido}본부":
        return sido, "본부"
    return sido, rest


# ── HTML 도우미 ──────────────────────────────────────────────────────────────
class TableParser(HTMLParser):
    """rowspan/colspan 을 반영해 표를 2차원 배열로 만든다."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables: list[dict] = []
        self._cur: dict | None = None
        self._row: list | None = None
        self._cell: dict | None = None
        self._depth = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table":
            if self._cur is None:
                self._cur = {"attrs": a, "rows": []}
                self._depth = 1
            else:
                self._depth += 1
        elif self._cur is not None:
            if tag == "tr":
                self._row = []
                self._cur["rows"].append(self._row)
            elif tag in ("td", "th") and self._row is not None:
                self._cell = {"text": "", "header": tag == "th",
                              "rowspan": int(a.get("rowspan") or 1),
                              "colspan": int(a.get("colspan") or 1),
                              "attrs": a}
                self._row.append(self._cell)
            elif tag == "br" and self._cell is not None:
                self._cell["text"] += "\n"

    def handle_endtag(self, tag):
        if tag == "table" and self._cur is not None:
            self._depth -= 1
            if self._depth <= 0:
                self.tables.append(self._cur)
                self._cur = None
        elif tag in ("td", "th"):
            self._cell = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell["text"] += data


def tables_in(html: str) -> list[dict]:
    p = TableParser()
    p.feed(html)
    out = []
    empty = {"text": "", "header": False}
    for t in p.tables:
        grid: list[list[dict]] = []
        carry: dict[int, list] = {}  # col -> [남은 행 수, cell]
        for row in t["rows"]:
            cols: list[dict] = []
            queue = list(row)
            ci = 0
            while queue or carry:
                if ci in carry:
                    left, cell = carry[ci]
                    cols.append(cell)
                    if left - 1 > 0:
                        carry[ci] = [left - 1, cell]
                    else:
                        del carry[ci]
                    ci += 1
                    continue
                if not queue:
                    if any(k >= ci for k in carry):
                        cols.append(empty)
                        ci += 1
                        continue
                    break
                cell = queue.pop(0)
                for _ in range(cell["colspan"]):
                    cols.append(cell)
                    if cell["rowspan"] > 1:
                        carry[ci] = [cell["rowspan"] - 1, cell]
                    ci += 1
            grid.append(cols)
        out.append({"attrs": t["attrs"], "grid": grid})
    return out


def clean_text(s: str) -> str:
    if s is None:
        return ""
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.I)
    s = re.sub(r"</p>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = htmllib.unescape(s)
    s = s.replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in s.split("\n")]
    out: list[str] = []
    for ln in lines:
        if not ln and (not out or not out[-1]):
            continue
        out.append(ln)
    return "\n".join(out).strip()


def textarea(name: str, html: str) -> str:
    m = re.search(r'<textarea[^>]*name="%s"[^>]*>(.*?)</textarea>' % re.escape(name), html, re.S)
    return clean_text(m.group(1)) if m else ""


def textareas(name: str, html: str) -> list[str]:
    out = []
    for m in re.finditer(r'<textarea[^>]*name="%s"[^>]*>(.*?)</textarea>' % re.escape(name), html, re.S):
        v = clean_text(m.group(1))
        if v:
            out.append(v)
    return out


# ── 세션 ────────────────────────────────────────────────────────────────────
class Session:
    def __init__(self):
        cj = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
        self.op.addheaders = [("User-Agent", UA), ("Accept-Language", "ko-KR,ko;q=0.9")]

    def post_list(self, page: int) -> str:
        data = urllib.parse.urlencode({"pageIndex": str(page)}).encode()
        req = urllib.request.Request(LIST_URL, data=data,
                                     headers={"Referer": LIST_URL})
        return self._read(req)

    def get_detail(self, seq: str) -> str:
        url = DETAIL_URL + "?jbnfSqno=" + urllib.parse.quote(str(seq))
        req = urllib.request.Request(url, headers={"Referer": LIST_URL})
        return self._read(req)

    def _read(self, req, tries: int = 4) -> str:
        last = None
        backoff = (1.5, 5.0, 12.0)
        for i in range(tries):
            try:
                with self.op.open(req, timeout=40) as r:
                    raw = r.read()
                return raw.decode("utf-8", "replace")
            except Exception as e:  # noqa: BLE001
                last = e
                if i < len(backoff):
                    time.sleep(backoff[i])
        raise RuntimeError(f"request failed: {req.full_url} ({last})")


# ── 목록 파싱 ────────────────────────────────────────────────────────────────
ROW_RE = re.compile(r"<tr>(.*?)</tr>", re.S)
SEQ_RE = re.compile(r"fn_jbnfDtl\('(\d+)'\)\">(.*?)</a>", re.S)
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})\s*~\s*(\d{4}-\d{2}-\d{2})")


def parse_list(html: str) -> list[dict]:
    try:
        tbody = html.split("<tbody>")[1].split("</tbody>")[0]
    except IndexError:
        return []
    rows = []
    for tr in ROW_RE.findall(tbody):
        m = SEQ_RE.search(tr)
        if not m:
            continue
        seq, title_html = m.group(1), m.group(2)
        tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        cat = ""
        cm = re.search(r'<i class="icon_txt[^"]*"([^>]*)>(.*?)</i>', tr, re.S)
        cat_desc = ""
        if cm:
            cat = clean_text(cm.group(2))
            d = re.search(r'title="([^"]*)"', cm.group(1))
            cat_desc = htmllib.unescape(d.group(1)) if d else ""
        period = ""
        dm = DATE_RE.search(clean_text(tds[-1]) if tds else "")
        if dm:
            period = f"{dm.group(1)} ~ {dm.group(2)}"
        start = dm.group(1) if dm else ""
        end = dm.group(2) if dm else ""
        region = clean_text(tds[3]) if len(tds) > 3 else ""
        office = clean_text(tds[4]) if len(tds) > 4 else ""
        corp = clean_text(tds[2]) if len(tds) > 2 else ""
        rows.append({
            "id": seq,
            "title": clean_text(title_html),
            "corp": corp,
            "category": cat,
            "category_desc": cat_desc,
            "region": region,
            "office": office,
            "start": start,
            "end": end,
            "period": period,
        })
    return rows


def total_pages(html: str) -> int:
    m = re.search(r"fn_egov_link_page\((\d+)\); return false;\"><span>마지막 페이지로", html)
    if m:
        return int(m.group(1))
    return 0


# ── 상세 파싱 ────────────────────────────────────────────────────────────────
def split_sections(html: str) -> dict[str, str]:
    """<h3 class="tit_h2 ...">제목</h3> 기준으로 상세 본문을 잘라 둔다."""
    marks = [(m.start(), clean_text(m.group(1)))
             for m in re.finditer(r'<h3 class="tit_h2[^"]*">\s*(?:<[^>]+>\s*)*([^<]*?)\s*<', html)]
    out = {}
    for i, (pos, name) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else len(html)
        out[name] = html[pos:end]
    return out


def first_table(html: str) -> list[list[str]]:
    ts = tables_in(html)
    if not ts:
        return []
    grid = ts[0]["grid"]
    return [[clean_text(c["text"]) for c in row] for row in grid]


FIELD_KEYS = (
    ("지역", "region"), ("채용구분", "category"), ("채용분야", "field"),
    ("직무", "field"), ("사무소명", "office"), ("채용인원", "headcount"),
    ("모집인원", "headcount"), ("자격요건", "qual"), ("근무지", "workplace"),
    ("고용형태", "employ"), ("경력", "career"),
)


def field_key(header: str) -> str:
    h = (header or "").replace(" ", "")
    for k, v in FIELD_KEYS:
        if k in h:
            return v
    return ""



def parse_detail(html: str, row: dict) -> dict:
    secs = split_sections(html)

    corp = ""
    m = re.search(r'id="amnCoNoTxt"[^>]*value="([^"]*)"', html)
    if m:
        corp = htmllib.unescape(m.group(1)).strip()
    if not corp:
        corp = row.get("corp", "")

    title = row.get("title", "")
    tm = re.search(r'<h3 class="tit_h2 view_tit[^"]*">\s*<span>(.*?)</span>', html, re.S)
    if tm:
        t = clean_text(tm.group(1))
        if t:
            title = t
    # 사이트 제목은 "[법인] 공고명" 형태가 많다 → 앞머리 법인 표기는 떼어 둔다
    title_wo = re.sub(r"^\[[^\]]{2,30}\]\s*", "", title).strip() or title

    # 모집분야 표
    fields: list[dict] = []
    af = secs.get("모집분야", "")
    if af:
        grid = first_table(af)
        if grid:
            head = grid[0]
            keys = [field_key(h) or f"col{i}" for i, h in enumerate(head)]
            for r in grid[1:]:
                if not r or not any(x for x in r):
                    continue
                item = {}
                for i, k in enumerate(keys):
                    item[k] = r[i] if i < len(r) else ""
                item["_cols"] = [[head[i] if i < len(head) else "", r[i] if i < len(r) else ""]
                                 for i in range(len(r))]
                if item.get("region") or item.get("field") or item.get("office"):
                    fields.append(item)

    # 지원자격 및 우대사항
    qualify: list[dict] = []
    aq = secs.get("지원자격 및 우대사항", "") or secs.get("지원자격", "")
    if aq:
        grid = first_table(aq)
        if grid:
            head = grid[0]
            for r in grid[1:]:
                if not r or not any(r):
                    continue
                if len(r) >= 2:
                    qualify.append({"label": r[0], "text": r[1]})
                elif r[0]:
                    qualify.append({"label": head[0] if head else "", "text": r[0]})
    for extra in textareas("prmSjtCntn", html) + textareas("etcQlfSjtCntn", html):
        if not any(extra == q["text"] for q in qualify):
            qualify.append({"label": "지원자격", "text": extra})

    # 접수기간 · 접수방법
    def kv(section: str, label: str) -> str:
        for m2 in re.finditer(r"<strong>\s*%s\s*:?\s*</strong>\s*:?\s*(.*?)(?=<strong>|</li>|$)" % re.escape(label),
                              section, re.S):
            v = clean_text(m2.group(1))
            if v:
                return v
        return ""

    acc = secs.get("접수기간 및 접수방법", "")
    period_text = kv(acc, "접수기간")
    apply_method = kv(acc, "접수방법")

    # 전형절차
    proc_sec = secs.get("전형절차 및 합격자 발표", "")
    process: list[dict] = []
    flow = re.search(r'<ol class="recruit_flow">(.*?)</ol>', proc_sec, re.S)
    if flow:
        for li in re.findall(r"<li>(.*?)</li>", flow.group(1), re.S):
            st = re.search(r"<strong>(.*?)</strong>", li, re.S)
            desc = re.search(r"</strong>\s*<div>(.*?)</div>", li, re.S)
            if st:
                process.append({
                    "step": clean_text(st.group(1)),
                    "desc": clean_text(desc.group(1)) if desc else "",
                })
    doc_result = kv(proc_sec, "서류합격자발표일")
    announce = kv(proc_sec, "발표방법")

    # 날짜 보정
    start = row.get("start", "") or ""
    end = row.get("end", "") or ""
    if period_text:
        dates = re.findall(r"(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일", period_text)
        dates = ["%s-%02d-%02d" % (y, int(mo), int(d)) for y, mo, d in dates]
        if len(dates) >= 2:
            start = start or dates[0]
            end = end or dates[1]
        elif len(dates) == 1:
            end = end or dates[0]
    doc_result_date = ""
    dm = re.search(r"(\d{4})-(\d{2})-(\d{2})", doc_result)
    if dm:
        doc_result_date = dm.group(0)
    else:
        dm = re.search(r"(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일", doc_result)
        if dm:
            doc_result_date = "%s-%02d-%02d" % (dm.group(1), int(dm.group(2)), int(dm.group(3)))

    job = {
        "id": row["id"],
        "seq": int(row["id"]),
        "title": title,
        "title_clean": title_wo,
        "corp": corp,
        "group": group_of(corp),
        "category": row.get("category", ""),
        "category_desc": row.get("category_desc", ""),
        "region": row.get("region", ""),
        "region_main": region_main(row.get("region", "")),
        "region_sido": split_region(row.get("region", ""))[0],
        "region_sub": split_region(row.get("region", ""))[1],
        "office": row.get("office", ""),
        "start": start,
        "end": end,
        "period": row.get("period", "") or (f"{start} ~ {end}" if start and end else ""),
        "period_text": period_text,
        "apply_method": apply_method,
        "fields": fields,
        "note": textarea("refCntn", html),
        "qualify": qualify,
        "process": process,
        "doc_result": doc_result,
        "doc_result_date": doc_result_date,
        "announce": announce,
        "etc": textarea("etcBrkct", html),
        "documents": textarea("smtDcmCntn", html),
        "contact": textarea("qstGdcCntn", html),
        "extra": textarea("sptMdfSjtCntn", html),
        "url": f"{DETAIL_URL}?jbnfSqno={row['id']}",
        "fetched_at": dt.datetime.now(KST).isoformat(timespec="seconds"),
        "detail_ok": True,
    }
    return job


# ── 수집 흐름 ────────────────────────────────────────────────────────────────
def commit_data(paths: list[str], message: str) -> None:
    """GitHub Actions 에서 돌 때만 수집 결과를 커밋·푸시한다.

    워크플로 파일(`.github/workflows/*`)은 GitHub App 권한(`workflows`)이 없어 수정할 수 없으므로,
    워크플로는 그대로 두고 수집기가 data/jobs.json·data/stats.json 을 직접 올린다.
    로컬 실행에서는 아무것도 하지 않는다.
    """
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    import subprocess

    def run(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(args, capture_output=True, text=True)

    run("git", "add", *paths)
    if run("git", "diff", "--cached", "--quiet").returncode == 0:
        print("  커밋할 변경 없음", flush=True)
        return
    run("git", "config", "user.name", "github-actions[bot]")
    run("git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    run("git", "commit", "-m", message)
    branch = os.environ.get("GITHUB_REF_NAME") or "main"
    run("git", "pull", "--rebase", "--autostash", "origin", branch)
    pushed = run("git", "push")
    if pushed.returncode != 0:
        print(f"  ! 커밋 푸시 실패: {pushed.stderr.strip()[:300]}", file=sys.stderr, flush=True)
    else:
        print(f"  커밋·푸시 완료: {message}", flush=True)


def load_stats() -> dict:
    try:
        with open(STATS_PATH, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("jobs"), list):
            return data
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    return {}


def stat_entry(row: dict) -> dict:
    """목록 한 줄 → 채용통계 레코드(부서·조직 단위 이름 포함)."""
    region = row.get("region", "") or ""
    office = row.get("office", "") or ""
    dept, scope = dept_of(region, office)
    start = row.get("start", "") or ""
    end = row.get("end", "") or ""
    return {
        "id": str(row["id"]),
        "corp": row.get("corp", ""),
        "title": row.get("title", ""),
        "title_clean": clean_title(row.get("title", ""), row.get("corp", "")),
        "category": row.get("category", ""),
        "region": region,
        "region_sido": split_region(region)[0],
        "office": office,
        "start": start,
        "end": end,
        "period": row.get("period", "") or (f"{start} ~ {end}" if start and end else ""),
        "dept": dept,
        "dept_scope": scope,
    }


def merge_stats(stats: dict, rows: list[dict], today: dt.date) -> tuple[list[dict], int, int]:
    """기존 누적분을 지우지 않고 공고번호(id) 기준으로 병합한다."""
    by_id: dict[str, dict] = {str(j.get("id")): j for j in stats.get("jobs", []) if j.get("id")}
    added = updated = 0
    for r in rows:
        if (r.get("corp") or "") not in STATS_CORPS:
            continue
        e = stat_entry(r)
        old = by_id.get(e["id"])
        if old:
            changed = False
            for k, v in e.items():
                if v and old.get(k) != v:
                    old[k] = v
                    changed = True
            if changed:
                updated += 1
            continue
        e["first_seen"] = today.isoformat()
        by_id[e["id"]] = e
        added += 1
    jobs = sorted(by_id.values(), key=lambda j: -int(j.get("id") or 0))
    # 분류 규칙을 고쳤을 때 기존 누적분에도 바로 반영되도록 부서명을 다시 뽑는다
    reclassify_jobs(jobs)
    return jobs, added, updated


def reclassify_jobs(jobs: list[dict]) -> None:
    """누적분 각각에 현재 분류 규칙을 다시 적용한다(수집 없이 재계산)."""
    for j in jobs:
        j["dept"], j["dept_scope"] = dept_of(j.get("region", ""), j.get("office", ""))
        j["title_clean"] = clean_title(j.get("title", ""), j.get("corp", ""))
        j["region_sido"] = split_region(j.get("region", ""))[0]


def reclassify_stats() -> dict:
    """data/stats.json 누적분 전체를 현재 분류 규칙으로 다시 계산해 저장한다."""
    stats_old = load_stats()
    jobs = stats_old.get("jobs") or []
    if not jobs:
        raise SystemExit("data/stats.json 에 누적분이 없습니다.")
    reclassify_jobs(jobs)
    return save_stats(jobs, int(stats_old.get("pages_total") or 0))


def save_stats(jobs: list[dict], pages_total: int) -> dict:
    by_corp: dict[str, int] = {}
    by_scope: dict[str, int] = {}
    starts: list[str] = []
    for j in jobs:
        by_corp[j.get("corp", "")] = by_corp.get(j.get("corp", ""), 0) + 1
        scope = j.get("dept_scope") or "none"
        by_scope[scope] = by_scope.get(scope, 0) + 1
        d = j.get("start") or j.get("end") or ""
        if d:
            starts.append(d)
    payload = {
        "source": LIST_URL,
        "site": "범농협 채용시스템",
        "corps": list(STATS_CORPS),
        "generated_at": dt.datetime.now(KST).isoformat(timespec="seconds"),
        "pages_total": pages_total,
        "stats": {
            "jobs": len(jobs),
            "with_dept": sum(1 for j in jobs if j.get("dept")),
            "by_corp": by_corp,
            "by_dept_scope": by_scope,
            "first_start": min(starts) if starts else "",
            "last_start": max(starts) if starts else "",
            "departments": len({j["dept"] for j in jobs if j.get("dept")}),
        },
        "jobs": jobs,
    }
    os.makedirs(os.path.dirname(STATS_PATH), exist_ok=True)
    tmp = STATS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATS_PATH)
    return payload


def load_existing() -> dict[str, dict]:
    try:
        with open(DATA_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return {j["id"]: j for j in data.get("jobs", []) if j.get("id")}
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError:
        return {}


def load_cache() -> dict[str, dict]:
    try:
        with open(CACHE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_cache(cache: dict[str, dict]) -> None:
    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    tmp = CACHE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False)
    os.replace(tmp, CACHE_PATH)


def scan_listing(ses: Session, today: dt.date, cutoff: dt.date,
                 max_pages: int | None, verbose: bool) -> tuple[list[dict], int]:
    """목록을 끝 페이지까지 훑는다(채용통계 누적을 위해 마감이 오래된 페이지도 포함)."""
    rows: list[dict] = []
    seen: set[str] = set()
    page = 1
    pages_total = 0
    stale_pages = 0
    while True:
        html = ses.post_list(page)
        if page == 1:
            pages_total = total_pages(html)
        got = parse_list(html)
        if not got:
            break
        fresh = 0
        all_old = True
        for r in got:
            if r["id"] in seen:
                continue
            seen.add(r["id"])
            rows.append(r)
            fresh += 1
            end = r.get("end") or ""
            if not end:
                all_old = False
                continue
            try:
                end_d = dt.date.fromisoformat(end)
            except ValueError:
                all_old = False
                continue
            if end_d >= cutoff:
                all_old = False
        if verbose and (page % 20 == 0 or page == 1 or (pages_total and page == pages_total)):
            print(f"  page {page:>3}/{pages_total}  +{fresh}건  (누적 {len(rows)})", flush=True)
        stale_pages = stale_pages + 1 if all_old else 0
        if pages_total and page >= pages_total:
            break
        if max_pages and page >= max_pages:
            break
        page += 1
        time.sleep(0.12)
    return rows, pages_total


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--today", default=None, help="기준일 YYYY-MM-DD (기본: 한국 시간 오늘)")
    ap.add_argument("--days", type=int, default=14, help="최근 마감 공고 포함 일수")
    ap.add_argument("--max-pages", type=int, default=0)
    ap.add_argument("--max-details", type=int, default=0, help="상세 수집 최대 건수(점검용)")
    ap.add_argument("--no-reuse", action="store_true")
    ap.add_argument("--refetch-ids", default="", help="강제로 다시 받을 공고번호(콤마 구분 파일 경로)")
    ap.add_argument("--refresh-list", action="store_true", help="같은 날 목록 재사용 건너뛰기")
    ap.add_argument("--reclassify", action="store_true",
                    help="수집 없이 data/stats.json 누적분의 부서 분류만 다시 계산")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    verbose = not args.quiet

    if args.reclassify:
        payload = reclassify_stats()
        st = payload["stats"]
        print(f"  재분류 {st['jobs']}건 · 부서 {st['departments']}곳"
              f" · 본부 {st['by_dept_scope'].get('hq', 0)} / 지부·영업부 {st['by_dept_scope'].get('branch', 0)}"
              f" · 부서 없음 {st['by_dept_scope'].get('none', 0)}", flush=True)
        return 0

    today = dt.date.fromisoformat(args.today) if args.today else dt.datetime.now(KST).date()
    cutoff = today - dt.timedelta(days=args.days)

    ses = Session()
    # 첫 요청이 막히면(해외 러너 IP 일시 차단 등) 잠시 쉬었다 한 번 더 시도한다
    try:
        ses.post_list(1)  # 세션 쿠키 확보
    except Exception as e:  # noqa: BLE001
        print(f"  ! 초기 접속 실패({e}) — 60초 후 재시도", file=sys.stderr, flush=True)
        time.sleep(60)
        ses = Session()
        ses.post_list(1)

    if verbose:
        print(f"[1/3] 목록 수집 (기준일 {today}, 최근 마감 {args.days}일 포함)", flush=True)
    rows: list[dict] = []
    pages_total = 0
    cached_list = None
    if not args.refresh_list and not args.max_pages:
        try:
            with open(LIST_CACHE_PATH, encoding="utf-8") as f:
                cached_list = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            cached_list = None
    if cached_list and cached_list.get("date") == today.isoformat():
        rows = cached_list.get("rows", [])
        pages_total = cached_list.get("pages_total", 0)
        if verbose:
            print(f"  같은 날 목록 재사용: {len(rows)}건 (--refresh-list 로 갱신)", flush=True)
    else:
        rows, pages_total = scan_listing(ses, today, cutoff, args.max_pages or None, verbose)
        try:
            with open(LIST_CACHE_PATH + ".tmp", "w", encoding="utf-8") as f:
                json.dump({"date": today.isoformat(), "pages_total": pages_total,
                           "rows": rows}, f, ensure_ascii=False)
            os.replace(LIST_CACHE_PATH + ".tmp", LIST_CACHE_PATH)
        except OSError:
            pass

    # ── 채용통계 누적(농협중앙회·NH농협은행, 마감 여부 무관) ──────────────
    if verbose:
        print(f"[1b] 채용통계 누적 — 목록 {len(rows)}건 중 농협중앙회·NH농협은행", flush=True)
    stats_old = load_stats()
    stat_rows, added, updated = merge_stats(stats_old, rows, today)
    stats_payload = save_stats(stat_rows, pages_total)
    if verbose:
        st = stats_payload["stats"]
        print(f"  누적 {st['jobs']}건 (신규 {added}·갱신 {updated}) · 부서 {st['departments']}곳"
              f" · 본부 {st['by_dept_scope'].get('hq', 0)} / 지부·영업부 {st['by_dept_scope'].get('branch', 0)}",
              flush=True)

    def in_scope(r: dict) -> bool:
        end = r.get("end") or ""
        if not end:
            return True
        try:
            return dt.date.fromisoformat(end) >= cutoff
        except ValueError:
            return True

    targets = [r for r in rows if in_scope(r)]
    existing = {} if args.no_reuse else load_existing()
    cache = {} if args.no_reuse else load_cache()
    today_s = today.isoformat()
    force: set[str] = set()
    if args.refetch_ids:
        p = args.refetch_ids
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                force = {x.strip() for x in re.split(r"[,\s]+", f.read()) if x.strip()}
        else:
            force = {x.strip() for x in p.split(",") if x.strip()}

    if verbose:
        print(f"[2/3] 상세 수집 대상 {len(targets)}건 (목록 {len(rows)}건 중)", flush=True)

    jobs: list[dict] = []
    fetched = reused = failed = 0
    for i, r in enumerate(targets, 1):
        old = existing.get(r["id"])
        force_this = r["id"] in force
        use_old = False
        if old and old.get("detail_ok") and not force_this:
            old_end = old.get("end") or ""
            is_closed = bool(old_end) and old_end < today_s
            same_period = (old_end == (r.get("end") or ""))
            if is_closed and same_period:
                use_old = True
        if use_old:
            job = dict(old)
            # 목록에서 온 최신 값 반영
            for k in ("title", "corp", "category", "region", "office", "period"):
                if r.get(k):
                    job[k] = r[k]
            job["group"] = group_of(job.get("corp", ""))
            jobs.append(job)
            reused += 1
            continue
        # 오늘 이미 받아 둔 상세는 그대로 쓴다(중단·재실행 대비)
        cached = cache.get(r["id"])
        if (cached and cached.get("detail_ok") and not force_this
                and (cached.get("fetched_at") or "")[:10] == today_s
                and (cached.get("end") or "") == (r.get("end") or "")):
            job = dict(cached)
            for k in ("title", "corp", "category", "region", "office", "period"):
                if r.get(k):
                    job[k] = r[k]
            job["group"] = group_of(job.get("corp", ""))
            jobs.append(job)
            reused += 1
            continue
        if args.max_details and fetched >= args.max_details:
            if old:
                jobs.append(old)
            continue
        try:
            html = ses.get_detail(r["id"])
            job = parse_detail(html, r)
            if not (job["corp"] and job["title"]):
                raise ValueError("법인/공고명 파싱 실패")
            jobs.append(job)
            cache[job["id"]] = job
            fetched += 1
            if fetched % 10 == 0:
                save_cache(cache)
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"  ! {r['id']} {r.get('title','')[:30]} — {e}", file=sys.stderr, flush=True)
            fallback = dict(old) if old else dict(r)
            fallback.update({
                "id": r["id"], "seq": int(r["id"]),
                "corp": r.get("corp", ""), "group": group_of(r.get("corp", "")),
                "region_main": region_main(r.get("region", "")),
                "region_sido": split_region(r.get("region", ""))[0],
                "region_sub": split_region(r.get("region", ""))[1],
                "url": f"{DETAIL_URL}?jbnfSqno={r['id']}",
                "detail_ok": bool(old and old.get("detail_ok")),
            })
            fallback.setdefault("fields", [])
            fallback.setdefault("qualify", [])
            fallback.setdefault("process", [])
            jobs.append(fallback)
        if verbose and i % 25 == 0:
            print(f"  … {i}/{len(targets)} (신규 {fetched}·재사용 {reused}·실패 {failed})", flush=True)
        time.sleep(0.12)

    # 정렬: 등록번호 내림차순(최신 등록 먼저)
    jobs.sort(key=lambda j: int(j.get("id", 0)), reverse=True)
    for j in jobs:
        j["title_clean"] = clean_title(j.get("title", ""), j.get("corp", ""))
    save_cache(cache)

    # ── 지도 좌표: 새로 들어온 (지역, 사무소)만 무료 지오코딩해 geo_cache.json 에 쌓는다 ──
    geo_cached = 0
    try:
        import geocode_jobs  # scripts/geocode_jobs.py
        jobs, geo_store = geocode_jobs.attach_geo(
            jobs,
            allow_network=os.environ.get("GEOCODE_OFFLINE") != "1",
            verbose=verbose,
            progress=lambda s: geocode_jobs.save_json(geocode_jobs.GEO_PATH, s),
        )
        geocode_jobs.save_json(geocode_jobs.GEO_PATH, geo_store)
        geo_cached = len(geo_store.get("entries") or {})
    except Exception as e:  # noqa: BLE001  — 좌표가 없어도 수집은 마친다
        print(f"  ! 지도 좌표 계산 실패({e}) — geo 없이 저장", file=sys.stderr, flush=True)

    open_cnt = sum(1 for j in jobs if (j.get("end") or "") >= today.isoformat())
    today_cnt = sum(1 for j in jobs if (j.get("end") or "") == today.isoformat())
    closed_cnt = len(jobs) - open_cnt
    cats: dict[str, int] = {}
    for j in jobs:
        cats[j.get("category") or "기타"] = cats.get(j.get("category") or "기타", 0) + 1

    payload = {
        "source": LIST_URL,
        "site": "범농협 채용시스템",
        "generated_at": dt.datetime.now(KST).isoformat(timespec="seconds"),
        "today": today.isoformat(),
        "cutoff": cutoff.isoformat(),
        "pages_total": pages_total,
        "stats": {
            "listed": len(rows),
            "jobs": len(jobs),
            "open": open_cnt,
            "closing_today": today_cnt,
            "closed": closed_cnt,
            "fetched": fetched,
            "reused": reused,
            "failed": failed,
            "categories": dict(sorted(cats.items(), key=lambda kv: -kv[1])),
        },
        "jobs": jobs,
    }
    if geo_cached:
        payload["geo"] = {"cached": geo_cached,
                          "generated_at": dt.datetime.now(KST).isoformat(timespec="seconds")}
    os.makedirs(os.path.dirname(DATA_PATH), exist_ok=True)
    tmp = DATA_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    os.replace(tmp, DATA_PATH)

    if verbose:
        print(f"[3/3] 저장 완료 → {DATA_PATH}", flush=True)
        print(f"  공고 {len(jobs)}건 · 진행중 {open_cnt} · 오늘마감 {today_cnt} · 마감 {closed_cnt}")
        print(f"  신규 상세 {fetched} · 재사용 {reused} · 실패 {failed} · 전체 페이지 {pages_total}")
        print(f"  채용통계 → {STATS_PATH} ({stats_payload['stats']['jobs']}건 누적)")

    commit_data(
        [DATA_PATH, STATS_PATH, GEO_PATH],
        f"chore(data): 범농협 채용공고 갱신 {open_cnt}건 진행중 / 전체 {len(jobs)}건"
        f" · 채용통계 누적 {stats_payload['stats']['jobs']}건",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
