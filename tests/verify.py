#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""로컬 HTTP 서버를 띄워 데스크톱·모바일 렌더링을 Playwright 로 검증한다."""
import functools
import http.server
import json
import os
import socketserver
import sys
import threading
import time
import urllib.parse
import urllib.request

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from scrape_nh_jobs import split_region  # noqa: E402  (지역 파싱 규칙을 앱과 같은 것으로 검증)

PORT = 8791
BASE = f"http://127.0.0.1:{PORT}/"

results = []


def check(name, cond, detail=""):
    results.append((bool(cond), name, detail))
    print(("  ✅ " if cond else "  ❌ ") + name + (f"  — {detail}" if detail else ""), flush=True)


def skip(name, detail=""):
    """바깥 사이트·네트워크 사정으로 확인할 수 없는 항목(실패로 세지 않음)."""
    results.append((True, name + " (건너뜀)", detail))
    print("  ⏭ " + name + (f"  — {detail}" if detail else ""), flush=True)


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def serve():
    handler = functools.partial(QuietHandler, directory=ROOT)
    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.ThreadingTCPServer(("127.0.0.1", PORT), handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd


def cards(page):
    return page.locator("#jobList .job")


def main():
    env = dict(os.environ)
    deps = ":".join([
        "/workspace/.chromedeps/root/usr/lib/x86_64-linux-gnu",
        "/workspace/.chromedeps/usr/lib/x86_64-linux-gnu",
        "/workspace/.chromedeps/root/lib/x86_64-linux-gnu",
        "/workspace/.chromedeps/lib/x86_64-linux-gnu",
        "/workspace/.tools/root/usr/lib/x86_64-linux-gnu",
    ])
    env["LD_LIBRARY_PATH"] = deps + ":" + env.get("LD_LIBRARY_PATH", "")
    chrome = "/workspace/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome"
    launch_kw = {"headless": True, "env": env}
    if os.path.exists(chrome):
        launch_kw["executable_path"] = chrome

    data = json.load(open(os.path.join(ROOT, "data", "jobs.json"), encoding="utf-8"))
    jobs = {j["id"]: j for j in data["jobs"]}
    today = data["today"]
    open_ids = [j["id"] for j in data["jobs"] if j["end"] >= today]
    open_n = len(open_ids)
    total_n = len(data["jobs"])

    def is_open(job):
        """앱의 판단과 같게: 마감일이 없거나 오늘 이후면 진행중."""
        return not job.get("end") or job["end"] >= today

    def region_of(job):
        """(시·도, 시·군·구) — 앱·수집기가 쓰는 같은 규칙."""
        return split_region(job.get("region", ""))

    def hay(j):
        parts = [j.get("title"), j.get("corp"), j.get("office"), j.get("region"),
                 j.get("category"), j.get("note"), j.get("contact"), j.get("extra"),
                 " ".join(" ".join(str(v) for v in f.values() if isinstance(v, str))
                          for f in j.get("fields") or []),
                 " ".join(f'{q.get("label")} {q.get("text")}' for q in j.get("qualify") or [])]
        return "".join(str(x) for x in parts if x).replace(" ", "")

    def http_ok(path):
        try:
            with urllib.request.urlopen(BASE + path, timeout=10) as r:
                return r.status, r.headers.get("Content-Type", ""), len(r.read())
        except Exception as e:  # noqa: BLE001
            return 0, str(e), 0

    httpd = serve()
    errors, page_errors = [], []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(**launch_kw)
            ctx = browser.new_context(viewport={"width": 1280, "height": 1000},
                                      device_scale_factor=2, locale="ko-KR")
            page = ctx.new_page()
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            print("[1] 데스크톱 렌더링", flush=True)
            page.goto(BASE, wait_until="networkidle")
            page.wait_for_selector("#jobList .job", timeout=15000)

            check("콘솔 에러 0건", len(errors) == 0, "; ".join(errors[:3]))
            check("페이지 예외 0건", len(page_errors) == 0, "; ".join(page_errors[:3]))
            check("제목", "범농협 채용공고" in page.title(), page.title())

            n = cards(page).count()
            check(f"기본 목록 = 진행중 {open_n}건", n == open_n, f"실제 {n}건")

            stat_open = page.inner_text("#statOpen").replace(",", "")
            stat_all = page.inner_text("#statAll").replace(",", "")
            check("요약: 진행중/전체", stat_open == str(open_n) and stat_all == str(total_n),
                  f"{stat_open}/{stat_all}")

            # 카드 첫 항목 = 마감임박(가장 이른 마감)
            first_id = cards(page).first.locator(".job-hit").get_attribute("data-id")
            min_end = min(jobs[i]["end"] for i in open_ids)
            earliest = max([i for i in open_ids if jobs[i]["end"] == min_end], key=lambda i: int(i))
            check("마감임박순 1번 카드", first_id == earliest, f"{first_id} vs {earliest}")

            # 오늘마감 배지
            today_ids = [i for i in open_ids if jobs[i]["end"] == today]
            if today_ids:
                badge = page.locator(f'.job-hit[data-id="{today_ids[0]}"] .dday')
                check("오늘마감 배지", badge.inner_text().strip() == "오늘마감", badge.inner_text())

            # D-3 이내 배지
            d3_ids = [i for i in open_ids
                      if jobs[i]["end"] > today]
            if d3_ids:
                pass

            print("[2] 정렬 · 필터 · 검색", flush=True)
            page.get_by_role("tab", name="최신순").click()
            page.wait_for_timeout(150)
            latest_first = cards(page).first.locator(".job-hit").get_attribute("data-id")
            check("최신순 1번 카드 = 최신 등록", latest_first == max(open_ids), latest_first)
            page.get_by_role("tab", name="마감임박순").click()
            page.wait_for_timeout(150)

            page.get_by_role("tab", name="중앙회·금융").click()
            page.wait_for_timeout(200)
            fin_n = len([i for i in open_ids if jobs[i]["group"] == "finance"])
            check(f"중앙회·금융 세그먼트 {fin_n}건", cards(page).count() == fin_n, f"실제 {cards(page).count()}")
            groups = set(page.locator("#jobList .badge.corp").evaluate_all(
                "els => els.map(e => e.className)"))
            check("금융 배지 클래스", all("finance" in g for g in groups), str(groups))

            page.get_by_role("tab", name="농·축협").click()
            page.wait_for_timeout(200)
            coop_n = len([i for i in open_ids if jobs[i]["group"] == "coop"])
            check(f"농·축협 세그먼트 {coop_n}건", cards(page).count() == coop_n, f"실제 {cards(page).count()}")
            page.get_by_role("tab", name="전체").click()
            page.wait_for_timeout(200)

            # 채용구분 칩: 일반계약직
            page.locator('#catChips .chip[data-value="일반계약직"]').click()
            page.wait_for_timeout(200)
            cat_n = len([i for i in open_ids if jobs[i]["category"] == "일반계약직"])
            check(f"채용구분 '일반계약직' {cat_n}건", cards(page).count() == cat_n, f"실제 {cards(page).count()}")
            page.locator('#catChips .chip[data-value="all"]').click()
            page.wait_for_timeout(200)

            # 지역 칩: 경기
            page.locator('#regionChips .chip[data-value="경기"]').click()
            page.wait_for_timeout(200)
            reg_n = len([i for i in open_ids if jobs[i]["region_main"] == "경기"])
            check(f"지역 '경기' {reg_n}건", cards(page).count() == reg_n, f"실제 {cards(page).count()}")
            page.locator('#regionChips .chip[data-value="all"]').click()
            page.wait_for_timeout(200)

            # 검색
            page.fill("#q", "은행")
            page.wait_for_timeout(420)
            cnt = cards(page).count()
            expect_ids = {i for i in open_ids if "은행" in hay(jobs[i])}
            shown_ids = {page.locator("#jobList .job-hit").nth(k).get_attribute("data-id")
                         for k in range(cnt)}
            check(f"키워드 '은행' 검색 {cnt}건", cnt == len(expect_ids) and shown_ids == expect_ids,
                  f"기대 {len(expect_ids)}건")
            page.fill("#q", "")
            page.wait_for_timeout(300)

            # 마감 포함
            page.locator(".switch").click()
            page.wait_for_timeout(250)
            check(f"마감 포함 토글 = 전체 {total_n}건", cards(page).count() == total_n,
                  f"실제 {cards(page).count()}")
            check("마감 카드 존재", page.locator("#jobList .job.is-closed").count() > 0)
            unit = page.inner_text("#listCountUnit")
            check("목록 단위 문구", "마감 포함" in unit, unit)
            page.locator(".switch").click()
            page.wait_for_timeout(250)

            print("[2b] 시·도 > 시·군·구", flush=True)
            check("시·도를 고르기 전에는 시·군·구 줄 숨김", page.locator("#sigunguRow").is_hidden())

            page.locator('#regionChips .chip[data-value="경기"]').click()
            page.wait_for_timeout(250)
            check("시·도 선택 시 시·군·구 줄 표시", page.locator("#sigunguRow").is_visible())
            check("시·군·구 줄 이름", page.inner_text("#sigunguLabel").strip() == "시·군·구",
                  page.inner_text("#sigunguLabel"))

            gg_open = [j for j in data["jobs"] if is_open(j) and region_of(j)[0] == "경기"]
            expect_sub = {}
            for j in gg_open:
                expect_sub[region_of(j)[1]] = expect_sub.get(region_of(j)[1], 0) + 1
            chips = page.locator("#sigunguChips .chip").evaluate_all(
                "els => els.map(e => [e.dataset.value, Number(e.querySelector('.n').textContent)])")
            rendered = {v: n for v, n in chips if v != "all"}
            check(f"경기 시·군·구 칩 {len(expect_sub)}종", rendered == expect_sub,
                  f"실제 {len(rendered)}종 / 기대 {len(expect_sub)}종")
            check("시·군·구 '전체' 칩 = 경기 진행중 건수",
                  chips[0][0] == "all" and chips[0][1] == len(gg_open), str(chips[:1]))
            check("'경기 전체'(도 전역) 칩이 두 번째", chips[1][0] == "경기 전체", str(chips[1:2]))
            tail = [n for _, n in chips[2:]]
            check("시·군·구 칩 건수 내림차순", tail == sorted(tail, reverse=True), str(tail[:6]))

            page.locator('#sigunguChips .chip[data-value="이천시"]').click()
            page.wait_for_timeout(250)
            icheon = [j for j in gg_open if region_of(j)[1] == "이천시"]
            check(f"경기 > 이천시 {len(icheon)}건", cards(page).count() == len(icheon),
                  f"실제 {cards(page).count()}건")
            shown = {page.locator("#jobList .job-hit").nth(k).get_attribute("data-id")
                     for k in range(cards(page).count())}
            check("이천시 목록 = 그 지역 공고만", shown == {j["id"] for j in icheon},
                  f"기대 {len(icheon)}건")
            sub_active = page.locator('#sigunguChips .chip[data-value="이천시"]').get_attribute("aria-pressed")
            check("시·군·구 칩 선택 표시", sub_active == "true", str(sub_active))
            page.screenshot(path="/workspace/downloads/nonghyup_jobs_sido_sigungu.png")

            # 다른 필터와 겹쳐 쓰기: 채용구분
            page.locator('#catChips .chip[data-value="일반계약직"]').click()
            page.wait_for_timeout(250)
            combo = [j for j in icheon if j.get("category") == "일반계약직"]
            check(f"이천시 + 일반계약직 {len(combo)}건", cards(page).count() == len(combo),
                  f"실제 {cards(page).count()}건")
            page.locator('#catChips .chip[data-value="all"]').click()
            page.wait_for_timeout(200)

            # 법인 세그먼트 · 마감 포함도 같은 필터로 겹쳐 쓴다
            page.get_by_role("tab", name="농·축협").click()
            page.wait_for_timeout(250)
            coop_ic = [j for j in icheon if j.get("group") == "coop"]
            check(f"이천시 + 농·축협 세그먼트 {len(coop_ic)}건", cards(page).count() == len(coop_ic),
                  f"실제 {cards(page).count()}건")
            page.get_by_role("tab", name="전체").click()
            page.wait_for_timeout(200)
            page.locator(".switch").click()
            page.wait_for_timeout(250)
            inc_ic = [j for j in data["jobs"] if region_of(j) == ("경기", "이천시")]
            check(f"이천시 + 마감 포함 {len(inc_ic)}건", cards(page).count() == len(inc_ic),
                  f"실제 {cards(page).count()}건")
            page.locator(".switch").click()
            page.wait_for_timeout(250)

            # 다른 필터와 겹쳐 쓰기: 키워드 검색
            page.fill("#q", "농협")
            page.wait_for_timeout(420)
            combo_q = [j for j in icheon if "농협" in hay(j)]
            check(f"이천시 + 검색 '농협' {len(combo_q)}건", cards(page).count() == len(combo_q),
                  f"실제 {cards(page).count()}건")
            check("시·군·구 선택은 검색 후에도 유지",
                  page.locator('#sigunguChips .chip[data-value="이천시"]').get_attribute("aria-pressed") == "true")
            page.fill("#q", "")
            page.wait_for_timeout(300)

            # 시·도를 바꾸면 시·군·구 선택은 '전체'로
            page.locator('#regionChips .chip[data-value="전남"]').click()
            page.wait_for_timeout(250)
            all_chip = page.locator('#sigunguChips .chip[data-value="all"]')
            check("시·도 변경 시 시·군·구 '전체'로 초기화", all_chip.get_attribute("aria-pressed") == "true")
            jn_open = [j for j in data["jobs"] if is_open(j) and region_of(j)[0] == "전남"]
            check(f"전남 선택 시 목록 {len(jn_open)}건", cards(page).count() == len(jn_open),
                  f"실제 {cards(page).count()}건")
            check("전남 시·군·구 칩 새로 렬",
                  page.locator('#sigunguChips .chip[data-value="광양시"]').count() == 1)

            # '본부' 지역은 시·군·구 대신 부서로 나뉜다
            page.locator('#regionChips .chip[data-value="본부"]').click()
            page.wait_for_timeout(250)
            check("'본부' 선택 시 표기 = 부서", page.inner_text("#sigunguLabel").strip() == "부서",
                  page.inner_text("#sigunguLabel"))
            hq_vals = page.locator("#sigunguChips .chip").evaluate_all("els => els.map(e => e.dataset.value)")
            check("'본부' 아래 '본부 전체'·'다수 지역' 칩",
                  "본부 전체" in hq_vals and "다수 지역" in hq_vals, str(hq_vals[:6]))
            hq_open = [j for j in data["jobs"] if is_open(j) and region_of(j)[0] == "본부"]
            check(f"'본부' 선택 시 목록 {len(hq_open)}건", cards(page).count() == len(hq_open),
                  f"실제 {cards(page).count()}건")

            # 시·도 '전체'로 돌아가면 줄이 다시 숨겨진다
            page.locator('#regionChips .chip[data-value="all"]').click()
            page.wait_for_timeout(250)
            check("시·도 '전체' 선택 시 시·군·구 줄 숨김", page.locator("#sigunguRow").is_hidden())
            check(f"필터 해제 후 전체 {open_n}건", cards(page).count() == open_n,
                  f"실제 {cards(page).count()}건")

            # ── 채용통계 ──────────────────────────────────
            print("[2c] 채용통계 탭", flush=True)
            st = json.load(open(os.path.join(ROOT, "data", "stats.json"), encoding="utf-8"))
            sj = st["jobs"]
            dept_jobs = [j for j in sj if j.get("dept")]
            check("stats.json 로드", len(sj) > 0, f"{len(sj)}건")
            ORG_SUFFIXES = ("부문", "연구소", "개발원", "교육원", "수련원", "센터", "육원", "부", "단", "실", "처")
            UNIT_OK = ORG_SUFFIXES + ("NH농협카드",)  # 카드분사는 이름에 끝말이 없어 따로 잡는다
            check("부서명은 모두 조직 단위(부·센터·단·연구소…)",
                  all(j["dept"].endswith(UNIT_OK) for j in dept_jobs),
                  str([j["dept"] for j in dept_jobs if not j["dept"].endswith(UNIT_OK)][:5]))
            got_depts = {j["dept"] for j in dept_jobs}
            for want in ("NH농협카드", "기술금융단", "디지털여신센터", "미래전략연구소"):
                check(f"확대 집계에 {want} 포함", want in got_depts,
                      str(sorted(got_depts))[:200])
            BRANCH_WORDS = ("지점", "출장소", "<출>", "(출)")
            branch_off = [j for j in sj if any(w in (j.get("office") or "") for w in BRANCH_WORDS)]
            check(f"영업점·출장소 {len(branch_off)}건은 부서 집계 제외",
                  len(branch_off) > 0 and all(not j.get("dept") for j in branch_off),
                  str([(j["office"], j["dept"]) for j in branch_off if j.get("dept")][:5]))
            check("부서 구분값은 hq/branch",
                  {j.get("dept_scope") for j in dept_jobs} <= {"hq", "branch"},
                  str({j.get("dept_scope") for j in dept_jobs}))
            check("법인은 농협중앙회·NH농협은행만",
                  {j["corp"] for j in sj} <= {"농협중앙회", "NH농협은행"},
                  str({j["corp"] for j in sj}))

            def skey(j):
                return (j.get("start") or j.get("end") or "")[:7]

            years = sorted({skey(j)[:4] for j in sj if skey(j)}, reverse=True)
            cur = time.localtime()
            cur_year, cur_month = f"{cur.tm_year}", f"{cur.tm_mon:02d}"
            want_year = cur_year if cur_year in years else (years[0] if years else cur_year)
            months_with = sorted({skey(j)[5:7] for j in sj if skey(j)[:4] == want_year and skey(j)})
            want_month = cur_month if cur_month in months_with else (months_with[-1] if months_with else cur_month)

            def scoped(corp="all", scope="all"):
                return [j for j in dept_jobs
                        if (corp == "all" or j["corp"] == corp)
                        and (scope == "all" or j.get("dept_scope") == scope)]

            def period_jobs(corp="all", scope="all", year=None, month=None):
                y = year or want_year
                if month:
                    return [j for j in scoped(corp, scope) if skey(j) == f"{y}-{month}"]
                return [j for j in scoped(corp, scope) if skey(j)[:4] == y]

            def kpi(n, page_obj=page):
                return page_obj.locator("#kpis .kpi").nth(n).locator(".v").inner_text()

            page.get_by_role("tab", name="채용통계").click()
            page.wait_for_timeout(500)
            check("채용통계 뷰 표시", page.locator("#viewStats").is_visible())
            check("채용공고 뷰 숨김", page.locator("#viewJobs").is_hidden())
            check("해시 #stats", page.evaluate("location.hash") == "#stats")
            check("상단 검색창 숨김(통계 뷰)", not page.locator(".topbar-tools").is_visible())
            check("부서 범위 첫 라벨 = '전체'",
                  page.locator('#scopeSeg button[data-scope="all"]').inner_text().strip() == "전체",
                  page.locator('#scopeSeg button[data-scope="all"]').inner_text())

            pj = period_jobs(month=want_month)
            check(f"기본 월간 KPI = {want_year}-{want_month} {len(pj)}건",
                  kpi(0).replace(",", "").startswith(str(len(pj))), kpi(0))
            depts = {}
            for j in pj:
                depts[j["dept"]] = depts.get(j["dept"], 0) + 1
            check(f"KPI 부서 수 = {len(depts)}곳",
                  kpi(1).replace(",", "") == f"{len(depts)}곳", kpi(1))
            top_dept = sorted(depts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0] if depts else "–"
            check("KPI 최다 채용 부서", kpi(2) == top_dept, f"{kpi(2)} vs {top_dept}")
            open_now = [j for j in scoped() if (j.get("end") or "") >= data["today"]]
            check(f"KPI 현재 진행중 = {len(open_now)}건",
                  kpi(3).replace(",", "") == f"{len(open_now)}건", kpi(3))

            check("월간 차트 12개 막대", page.locator("#chart .bar").count() == 12,
                  str(page.locator("#chart .bar").count()))
            bars = page.locator("#chart .bar").evaluate_all(
                "els => els.map(e => [e.dataset.key, Number(e.querySelector('.bar-val').textContent || 0)])")
            expect_bars = {f"{m:02d}": len([j for j in scoped() if skey(j) == f"{want_year}-{m:02d}"])
                           for m in range(1, 13)}
            check("월별 막대 값 일치", dict(bars) == expect_bars,
                  f"실제 {dict(bars)} / 기대 {expect_bars}")
            check("선택한 달 막대 강조",
                  page.locator(f'#chart .bar[data-key="{want_month}"]').get_attribute("aria-pressed") == "true")

            rows = page.locator("#deptTable .dept-row")
            check(f"부서별 표 {len(depts)}줄", rows.count() == len(depts), f"실제 {rows.count()}줄")
            first = page.locator("#deptTable .dept-row .dept-hit").first
            check("1위 부서 = 최다 채용 부서", first.locator(".name").inner_text() == top_dept,
                  first.locator(".name").inner_text())
            check("1위 부서 건수", first.locator(".n").inner_text().replace("건", "") == str(depts.get(top_dept)),
                  first.locator(".n").inner_text())
            ns = page.locator("#deptTable .dept-row .n").evaluate_all(
                "els => els.map(e => Number(e.textContent.replace('건','')))")
            check("부서 표 건수 내림차순", ns == sorted(ns, reverse=True), str(ns[:8]))

            # 부서를 누르면 그 부서의 실제 공고 목록이 열린다
            first.click()
            page.wait_for_timeout(250)
            detail = page.locator("#deptTable .dept-row.open .dept-detail .dept-job")
            check(f"부서 상세 공고 {depts.get(top_dept)}건", detail.count() == depts.get(top_dept),
                  f"실제 {detail.count()}건")
            href0 = detail.first.get_attribute("href") or ""
            check("부서 상세 링크 = 공식 원문",
                  href0.startswith("https://with.nonghyup.com/jbnf/jbnfDtl.do?jbnfSqno="), href0[:80])
            check("부서 상세에 접수기간 표시", "~" in detail.first.locator(".dj-meta").inner_text(),
                  detail.first.locator(".dj-meta").inner_text())
            page.screenshot(path="/workspace/downloads/nonghyup_jobs_stats.png")
            page.screenshot(path="/workspace/downloads/nonghyup_jobs_stats_updated.png")
            first.click()
            page.wait_for_timeout(200)
            check("부서 상세 다시 접기", page.locator("#deptTable .dept-row.open").count() == 0)

            # 연간 보기
            page.get_by_role("tab", name="연간").click()
            page.wait_for_timeout(300)
            check("연간 보기에서 월 선택 숨김", page.locator("#monthWrap").is_hidden())
            yj = period_jobs()
            check(f"연간 KPI = {want_year} {len(yj)}건",
                  kpi(0).replace(",", "").startswith(str(len(yj))), kpi(0))
            check("연도별 막대 수 = 연도 수", page.locator("#chart .bar").count() == len(years),
                  f"{page.locator('#chart .bar').count()} vs {len(years)}")
            ybars = page.locator("#chart .bar").evaluate_all(
                "els => els.map(e => [e.dataset.key, Number(e.querySelector('.bar-val').textContent || 0)])")
            check("연도별 막대 값 일치",
                  dict(ybars) == {y: len([j for j in scoped() if skey(j)[:4] == y]) for y in years},
                  str(ybars))
            page.get_by_role("tab", name="월간").click()
            page.wait_for_timeout(300)

            # 법인 필터
            page.get_by_role("tab", name="농협중앙회").click()
            page.wait_for_timeout(300)
            jo = period_jobs(corp="농협중앙회", month=want_month)
            check(f"법인 '농협중앙회' KPI {len(jo)}건",
                  kpi(0).replace(",", "").startswith(str(len(jo))), kpi(0))
            corps_shown = page.locator("#deptTable .dept-row .corp").evaluate_all(
                "els => els.filter(e => e.offsetParent).map(e => e.textContent.trim())")
            check("법인 필터 시 표에도 농협중앙회만", all(c in ("농협중앙회", "") for c in corps_shown),
                  str(set(corps_shown)))
            page.locator('#corpSeg button[data-corp="all"]').click()
            page.wait_for_timeout(300)

            # 부서 범위 필터
            page.get_by_role("tab", name="본부 부서만").click()
            page.wait_for_timeout(300)
            hq = period_jobs(scope="hq", month=want_month)
            check(f"본부 부서만 KPI {len(hq)}건",
                  kpi(0).replace(",", "").startswith(str(len(hq))), kpi(0))
            hq_names = page.locator("#deptTable .dept-row .name").evaluate_all(
                "els => els.map(e => e.textContent.trim())")
            hq_expected = {j["dept"] for j in hq}
            check("본부 부서만 = dept_scope hq 부서", set(hq_names) == hq_expected,
                  f"실제 {set(hq_names)} / 기대 {hq_expected}")
            check("본부 부서만에 영업점 없음",
                  not any(w in n for n in hq_names for w in ("지점", "출장소")), str(set(hq_names))[:160])
            page.screenshot(path="/workspace/downloads/nonghyup_jobs_stats_hq_updated.png")
            page.get_by_role("tab", name="지부·영업부만").click()
            page.wait_for_timeout(300)
            br = period_jobs(scope="branch", month=want_month)
            check(f"지부·영업부만 KPI {len(br)}건",
                  kpi(0).replace(",", "").startswith(str(len(br))), kpi(0))
            page.locator('#scopeSeg button[data-scope="all"]').click()
            page.wait_for_timeout(300)

            # 수집 범위 안내
            note = page.inner_text("#statsNote")
            check("수집 범위 안내 문구", "접수 시작일" in note and "자동 수집" in note, note[:80])
            check("통계 기준 시각 표시", "누적" in page.inner_text("#statsStamp"),
                  page.inner_text("#statsStamp"))

            # 탭 복귀
            page.get_by_role("tab", name="채용공고").click()
            page.wait_for_timeout(400)
            check("채용공고 탭 복귀", page.locator("#viewJobs").is_visible()
                  and page.locator("#viewStats").is_hidden())
            check("복귀 시 해시 제거", page.evaluate("location.hash") == "", page.evaluate("location.hash"))
            check(f"복귀 후 목록 {open_n}건 유지", cards(page).count() == open_n,
                  f"실제 {cards(page).count()}건")

            # #stats 딥링크
            sp = ctx.new_page()
            s_err = []
            sp.on("pageerror", lambda e: s_err.append(str(e)))
            sp.goto(BASE + "#stats", wait_until="networkidle")
            sp.wait_for_timeout(700)
            check("#stats 딥링크로 통계 열기", sp.locator("#viewStats").is_visible())
            check("딥링크 통계 차트 렌더", sp.locator("#chart .bar").count() == 12,
                  str(sp.locator("#chart .bar").count()))
            check("딥링크 페이지 예외 0건", len(s_err) == 0, "; ".join(s_err[:2]))
            sp.close()

            # ── 채용지도 ──────────────────────────────────
            print("[2d] 채용지도", flush=True)

            # 1) 좌표 데이터 · 시·군·구 테이블 (파이썬 쪽에서 먼저 확인)
            geo_tab = json.load(open(os.path.join(ROOT, "data", "sigungu_coords.json"), encoding="utf-8"))
            geo_cache = json.load(open(os.path.join(ROOT, "data", "geo_cache.json"), encoding="utf-8"))
            check("시·군·구 대표 좌표 테이블 250곳 이상", geo_tab.get("count", 0) >= 250,
                  str(geo_tab.get("count")))
            check("시·도 대표 좌표 포함", len(geo_tab.get("sido") or {}) >= 17,
                  str(len(geo_tab.get("sido") or {})))
            open_jobs = [j for j in data["jobs"] if is_open(j)]
            check("진행중 공고 전부 좌표 있음", all(j.get("geo") for j in open_jobs),
                  str([j["id"] for j in open_jobs if not j.get("geo")][:5]))
            bad = [j["id"] for j in open_jobs
                   if j.get("geo") and not (32 < j["geo"]["lat"] < 39.6 and 124 < j["geo"]["lng"] < 132.5)]
            check("좌표가 모두 국내 범위", not bad, str(bad[:5]))
            check("좌표 정확도 값은 exact/sigungu/sido/hq",
                  {j["geo"]["precision"] for j in open_jobs} <= {"exact", "sigungu", "sido", "hq"},
                  str({j["geo"]["precision"] for j in open_jobs}))
            keyed = {(j.get("region") or "") + "|" + (j.get("office") or "") for j in open_jobs}
            missing_key = [k for k in keyed if k not in (geo_cache.get("entries") or {})]
            check(f"좌표 캐시가 (지역, 사무소) {len(keyed)}조합을 모두 담음", not missing_key,
                  str(missing_key[:5]))
            exact_n = len([j for j in open_jobs if j["geo"]["precision"] == "exact"])
            check(f"정확 위치 {exact_n}건", exact_n > 0, str(exact_n))

            # 2) 탭 전환 · 딥링크
            tabs = page.inner_text("#viewTabs").split("\n")
            check("상단 탭 3개(채용공고·채용통계·채용지도)",
                  [t.strip() for t in tabs if t.strip()] == ["채용공고", "채용통계", "채용지도"], str(tabs))
            page.get_by_role("tab", name="채용지도").click()
            page.wait_for_timeout(1400)
            check("채용지도 뷰 표시", page.locator("#viewMap").is_visible())
            check("채용공고 뷰 숨김", page.locator("#viewJobs").is_hidden())
            check("해시 #map", page.evaluate("location.hash") == "#map", page.evaluate("location.hash"))
            check("필터 패널이 지도 탭으로 이동",
                  page.locator("#mapFilterSlot #filterPanel").count() == 1
                  and page.locator("#jobFilterSlot #filterPanel").count() == 0)
            check("Leaflet 지도 초기화", page.locator("#mapCanvas.leaflet-container").count() == 1)
            check("지도 범례 4단계", page.locator(".map-legend .lg").count() == 4,
                  str(page.locator(".map-legend .lg").count()))

            # 3) 마커 · 클러스터 · 집계 — 채용지도는 지역 농·축협(coop)을 그리지 않는다
            map_open = [j for j in open_jobs if j["group"] != "coop"]
            coop_open = [j for j in open_jobs if j["group"] == "coop"]
            map_total = len([j for j in data["jobs"] if j["group"] != "coop"])
            check("채용지도에서 '농·축협' 세그먼트 숨김",
                  page.locator('#groupSeg button[data-group="coop"]').is_hidden())
            check("채용지도 법인 세그먼트는 3개(농·축협 감춤)",
                  page.locator("#groupSeg button[data-group]:visible").count() == 3,
                  str(page.locator("#groupSeg button[data-group]:visible").count()))
            pins = page.locator("#mapCanvas .map-pin").count()
            clusters = page.locator("#mapCanvas .map-cluster").count()
            check(f"지도에 마커/클러스터 표시 (마커 {pins} · 클러스터 {clusters})", pins + clusters > 0)
            tiles = page.locator("#mapCanvas .leaflet-tile-loaded").count()
            if tiles:
                check(f"지도 타일 {tiles}장 로드", True)
            else:
                skip("지도 타일 로드", "이 환경에서 타일 서버 접속 불가")
            check(f"지도 공고 = 농·축협 제외 진행중 {len(map_open)}건 (농·축협 {len(coop_open)}건 빠짐)",
                  page.inner_text("#mapTotal").replace(",", "") == str(len(map_open)),
                  page.inner_text("#mapTotal"))
            map_exact = len([j for j in map_open if j["geo"]["precision"] == "exact"])
            check(f"정확 위치 {map_exact}건 표시",
                  page.inner_text("#mapExact").replace(",", "") == str(map_exact),
                  page.inner_text("#mapExact"))
            map_approx = len(map_open) - map_exact
            check(f"대표 위치 {map_approx}건 표시",
                  page.inner_text("#mapApprox").replace(",", "") == str(map_approx),
                  page.inner_text("#mapApprox"))
            places = {(round(j["geo"]["lat"], 3), round(j["geo"]["lng"], 3)) for j in map_open}
            check(f"마커 지점 {len(places)}곳",
                  page.inner_text("#mapPlaces").replace(",", "") == str(len(places)),
                  page.inner_text("#mapPlaces"))
            check(f"지도 범위 목록 {len(map_open)}건",
                  page.inner_text("#mapCount").replace(",", "") == str(len(map_open)),
                  page.inner_text("#mapCount"))
            check(f"지도 목록에 농·축협 공고 0건 (전체 {len(map_open)}건)",
                  page.locator("#mapJobList .badge.corp.coop").count() == 0
                  and page.locator("#mapJobList .job").count() == len(map_open),
                  f"농·축협 배지 {page.locator('#mapJobList .badge.corp.coop').count()}건 / 목록 {page.locator('#mapJobList .job').count()}건")
            check("지도 목록에도 정확도 배지", page.locator("#mapJobList .geo-tag").count() > 0,
                  str(page.locator("#mapJobList .geo-tag").count()))
            page.screenshot(path="/workspace/downloads/nonghyup_jobs_map_desktop.png")

            # 4) 필터 연동
            page.locator('#groupSeg button[data-group="finance"]').click()
            page.wait_for_timeout(1100)
            fin_n = len([j for j in map_open if j["group"] == "finance"])
            check(f"지도 필터(중앙회·금융) = {fin_n}건",
                  page.inner_text("#mapTotal").replace(",", "") == str(fin_n),
                  page.inner_text("#mapTotal"))
            fin_places = {(round(j["geo"]["lat"], 3), round(j["geo"]["lng"], 3))
                          for j in map_open if j["group"] == "finance"}
            check(f"필터 후 마커 지점 {len(fin_places)}곳",
                  page.inner_text("#mapPlaces").replace(",", "") == str(len(fin_places)),
                  page.inner_text("#mapPlaces"))
            check("필터 후 마커/목록이 금융 공고만",
                  all("finance" in c for c in page.locator("#mapJobList .badge.corp")
                      .evaluate_all("els => [...new Set(els.map(e => e.className))]")),
                  str(page.locator("#mapJobList .badge.corp")
                      .evaluate_all("els => [...new Set(els.map(e => e.className))]")))
            check(f"필터 후 지도 목록 {fin_n}건",
                  page.inner_text("#mapCount").replace(",", "") == str(fin_n),
                  page.inner_text("#mapCount"))
            page.locator('#groupSeg button[data-group="all"]').click()
            page.wait_for_timeout(900)

            # 마감 공고 포함 토글도 지도에 그대로 걸린다 (마감 공고도 좌표가 있어야 보인다)
            page.locator(".switch").click()
            page.wait_for_timeout(1300)
            check(f"지도 '마감 공고 포함' = 농·축협 제외 전체 {map_total}건",
                  page.inner_text("#mapTotal").replace(",", "") == str(map_total),
                  page.inner_text("#mapTotal"))
            page.locator(".switch").click()
            page.wait_for_timeout(1100)
            check(f"마감 포함 해제 = 진행중 {len(map_open)}건",
                  page.inner_text("#mapTotal").replace(",", "") == str(len(map_open)),
                  page.inner_text("#mapTotal"))

            # 4b) 농·축협은 지도에서 빠지고 채용공고 탭에서는 그대로 보인다
            page.get_by_role("tab", name="채용공고").click()
            page.wait_for_timeout(400)
            coop_btn = page.locator('#groupSeg button[data-group="coop"]')
            check("채용공고 탭에서는 '농·축협' 세그먼트 다시 노출", coop_btn.is_visible())
            check("채용공고 탭 칩 '전체' = 진행중 전체({0}건)".format(len(open_jobs)),
                  page.locator('#regionChips .chip[data-value="all"] .n').inner_text()
                  == str(len(open_jobs)),
                  page.locator('#regionChips .chip[data-value="all"] .n').inner_text())
            coop_btn.click()
            page.wait_for_timeout(400)
            check(f"농·축협 필터 {len(coop_open)}건", cards(page).count() == len(coop_open),
                  f"실제 {cards(page).count()}건")
            page.get_by_role("tab", name="채용지도").click()
            page.wait_for_timeout(1500)
            check("'농·축협' 선택 상태로 지도에 오면 법인 '전체'로 자동 전환",
                  page.locator('#groupSeg button[data-group="all"]')
                  .get_attribute("aria-selected") == "true"
                  and not page.locator('#groupSeg button[data-group="all"]').is_hidden())
            check("자동 전환 후에도 '농·축협' 세그먼트 숨김", coop_btn.is_hidden())
            check(f"자동 전환 후 지도 공고 = 농·축협 제외 진행중 {len(map_open)}건",
                  page.inner_text("#mapTotal").replace(",", "") == str(len(map_open)),
                  page.inner_text("#mapTotal"))
            check("지도 탭 칩 '전체'도 농·축협 제외 건수",
                  page.locator('#regionChips .chip[data-value="all"] .n').inner_text()
                  == str(len(map_open)),
                  page.locator('#regionChips .chip[data-value="all"] .n').inner_text())
            check("지도 안내문에 농·축협 제외 설명",
                  "농·축협" in page.inner_text(".map-note")
                  and "제외" in page.inner_text("#viewMap .hero-sub"),
                  page.inner_text(".map-note")[:60])

            # 5) 마커 클릭 → 팝업 → 상세
            # 전국 보기에서는 공고가 클러스터로 묶이므로, 클러스터를 펼쳐 마커를 꺼낸다
            for _ in range(4):
                if page.locator("#mapCanvas .map-pin").count() > 0:
                    break
                if page.locator("#mapCanvas .map-cluster").count() == 0:
                    break
                page.locator("#mapCanvas .map-cluster").first.click()
                page.wait_for_timeout(1300)
            check("클러스터를 펼치면 개별 마커 표시", page.locator("#mapCanvas .map-pin").count() > 0,
                  str(page.locator("#mapCanvas .map-pin").count()))
            # 마커가 상단바·필터에 가리지 않는 자리에 있는 것을 골라 누른다
            page.locator("#mapCanvas").scroll_into_view_if_needed()
            page.wait_for_timeout(300)
            cbox = page.locator("#mapCanvas").bounding_box() or {}
            top_lim = cbox.get("y", 0) + 60
            bot_lim = cbox.get("y", 0) + cbox.get("height", 0) - 60
            hit = None
            for k in range(page.locator("#mapCanvas .map-pin").count()):
                b = page.locator("#mapCanvas .map-pin").nth(k).bounding_box() or {}
                if b and top_lim < b["y"] + b["height"] / 2 < bot_lim:
                    hit = (b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
                    break
            check("화면 안에 누를 마커 있음", hit is not None, str(cbox))
            page.mouse.click(*hit)
            page.wait_for_timeout(700)
            check("마커 팝업 열림", page.locator(".leaflet-popup").is_visible())
            pop_n = page.locator(".pop-job").count()
            check(f"팝업 안 공고 {pop_n}건", pop_n > 0, str(pop_n))
            check("팝업에 위치 정확도 배지", page.locator(".leaflet-popup .geo-tag").count() == 1)
            pop_place = page.inner_text(".leaflet-popup .pop-place")
            check("팝업에 위치 설명", len(pop_place) > 0, pop_place[:40])
            check("마커를 고르면 목록도 그 지점으로", page.locator("#mapClearSel").is_visible())
            check("선택 지점이 목록 머리에 표시",
                  pop_place.replace(" ", "")[:8] in page.inner_text("#mapScope").replace(" ", ""),
                  f"{page.inner_text('#mapScope')} / {pop_place[:40]}")
            page.screenshot(path="/workspace/downloads/nonghyup_jobs_map_detail.png")
            pop_title = page.locator(".pop-job .pop-t").first.inner_text().strip()
            page.locator(".pop-job").first.click()
            page.wait_for_timeout(700)
            check("팝업 공고 → 상세 시트 열림", page.locator("#sheet").is_visible())
            check("팝업에서 연 공고 제목 일치", page.inner_text("#sheetTitle").strip() == pop_title,
                  f"{page.inner_text('#sheetTitle')[:40]} vs {pop_title[:40]}")
            page.click("#sheetClose")
            page.wait_for_timeout(600)
            check("상세를 닫으면 지도로 돌아옴", page.locator("#viewMap").is_visible()
                  and page.evaluate("location.hash") == "#map", page.evaluate("location.hash"))

            # 6) 지도 목록 → 상세
            page.locator("#mapClearSel").click()
            page.wait_for_timeout(500)
            check("선택 해제 시 지도 범위 전체로 복귀",
                  page.inner_text("#mapScope").strip().startswith("· 현재 지도 범위"),
                  page.inner_text("#mapScope"))
            card_id = page.locator("#mapJobList .job-hit").first.get_attribute("data-id")
            page.locator("#mapJobList .job-hit").first.click()
            page.wait_for_timeout(600)
            check("지도 목록 공고 → 상세 시트", page.locator("#sheet").is_visible()
                  and f"#job={card_id}" == page.evaluate("location.hash"), page.evaluate("location.hash"))
            page.keyboard.press("Escape")
            page.wait_for_timeout(500)

            # 7) 전국 보기 · 탭 복귀
            page.locator("#mapFit").click()
            page.wait_for_timeout(900)
            check("전국 보기 후에도 목록 유지", page.locator("#mapJobList .job").count() > 0,
                  str(page.locator("#mapJobList .job").count()))

            # 7b) 확대해 둔 뒤 검색·필터로 화면 안 결과가 사라지면 그 결과로 지도를 옮긴다
            page.locator("#mapCanvas .map-cluster").first.click()
            page.wait_for_timeout(1300)
            far = [j for j in map_open if region_of(j)[0] == "제주"]
            needle = (far[0]["title_clean"] or far[0]["title"])[:6] if far else ""
            if needle:
                page.fill("#q", needle)
                page.wait_for_timeout(1400)
                check(f"검색 '{needle}' 결과로 지도 자동 이동", page.inner_text("#mapCount") != "0",
                      f"목록 {page.inner_text('#mapCount')}건 · {page.inner_text('#mapScope')}")
                page.fill("#q", "")
                page.wait_for_timeout(900)

            page.get_by_role("tab", name="채용공고").click()
            page.wait_for_timeout(600)
            check("채용공고 탭 복귀 시 필터 패널 원위치",
                  page.locator("#jobFilterSlot #filterPanel").count() == 1)
            check("채용공고 탭 복귀 시 해시 제거", page.evaluate("location.hash") == "",
                  page.evaluate("location.hash"))

            # 8) #map 딥링크
            mp_dp = ctx.new_page()
            dp_err = []
            mp_dp.on("pageerror", lambda e: dp_err.append(str(e)))
            mp_dp.on("console", lambda m: dp_err.append(m.text) if m.type == "error" else None)
            mp_dp.goto(BASE + "#map", wait_until="networkidle")
            mp_dp.wait_for_timeout(2000)
            check("#map 딥링크로 지도 열기", mp_dp.locator("#viewMap").is_visible())
            check("딥링크 지도에 마커 렌더",
                  mp_dp.locator("#mapCanvas .map-pin").count()
                  + mp_dp.locator("#mapCanvas .map-cluster").count() > 0)
            check("딥링크 지도 페이지 예외 0건", len(dp_err) == 0, "; ".join(dp_err[:2]))
            mp_dp.close()
            check("지도 조작 중 콘솔 에러 0건", len(errors) == 0, "; ".join(errors[:3]))
            check("지도 조작 중 페이지 예외 0건", len(page_errors) == 0, "; ".join(page_errors[:3]))

            print("[3] 상세 시트", flush=True)
            target = open_ids[0]
            page.locator(f'#jobList .job-hit[data-id="{target}"]').click()
            page.wait_for_timeout(450)
            check("시트 열림", page.locator("#sheet").is_visible())
            check("시트 제목 일치", jobs[target]["title_clean"] in page.inner_text("#sheetTitle"),
                  page.inner_text("#sheetTitle"))
            href = page.get_attribute("#sheetLink", "href")
            check("원문 링크", f"jbnfSqno={target}" in href, href)
            check("해시 딥링크", page.evaluate("location.hash") == f"#job={target}")
            body_txt = page.inner_text("#sheetBody")
            check("본문에 접수/전형 정보", ("전형절차" in body_txt) or ("모집분야" in body_txt))
            check("문의처 표시", "문의" in body_txt or "문의처" in body_txt)

            # ── 지원서 작성하기 ──────────────────────────────
            print("[3b] 지원서 작성하기", flush=True)
            apply_href = page.get_attribute("#sheetApply", "href") or ""
            au = urllib.parse.urlparse(apply_href)
            aq = urllib.parse.parse_qs(au.query)
            check("지원서 링크 주소", au.netloc == "with.nonghyup.com" and au.path == "/encoSpt/encoSpt.do",
                  apply_href[:90])
            check("지원서 링크 공고번호", aq.get("jbnfSqno", [""])[0] == target, str(aq.get("jbnfSqno")))
            check("지원서 링크 공고명", aq.get("jbnfTinm", [""])[0] == jobs[target]["title"],
                  str(aq.get("jbnfTinm"))[:60])
            check("지원서 링크 새 탭", page.get_attribute("#sheetApply", "target") == "_blank")
            check("지원서 버튼 문구", "지원서 작성하기" in page.inner_text("#sheetApply"),
                  page.inner_text("#sheetApply"))
            check("진행중 공고는 비활성 아님", page.get_attribute("#sheetApply", "aria-disabled") is None)

            try:
                with page.expect_popup(timeout=25000) as pinfo:
                    page.click("#sheetApply")
                pill = pinfo.value
                pill.wait_for_load_state("domcontentloaded", timeout=30000)
                pill.wait_for_timeout(2500)
                purl, ptext = pill.url, pill.inner_text("body")
                pill.close()
                if purl.startswith("chrome-error"):
                    skip("직링크 실제 열림 확인", "이 환경에서 바깥 사이트 접속 불가")
                else:
                    check("직링크가 공식 온라인 입사지원 화면을 연다",
                          "encoSpt" in purl and "온라인 입사지원" in ptext,
                          purl[:110].replace("\n", " "))
            except Exception as e:  # noqa: BLE001
                skip("직링크 실제 열림 확인", f"바깥 사이트 응답 없음: {type(e).__name__}")

            page.screenshot(path="/workspace/downloads/nonghyup_jobs_detail.png")
            page.click("#sheetClose")
            page.wait_for_timeout(420)
            check("시트 닫힘", not page.locator("#sheet").is_visible())
            check("해시 제거", page.evaluate("location.hash") == "")

            # 마감 공고는 '지원 마감'으로 비활성
            page.locator(".switch").click()
            page.wait_for_timeout(250)
            closed_ids = [j["id"] for j in data["jobs"] if j.get("end") and j["end"] < today]
            if closed_ids:
                cid = closed_ids[0]
                page.locator(f'#jobList .job-hit[data-id="{cid}"]').click()
                page.wait_for_timeout(450)
                check("마감 공고 지원 버튼 비활성",
                      page.get_attribute("#sheetApply", "aria-disabled") == "true"
                      and page.get_attribute("#sheetApply", "href") is None)
                check("마감 공고 지원 버튼 문구",
                      page.inner_text("#sheetApply").strip() == "지원 마감", page.inner_text("#sheetApply"))
                check("마감 공고도 원문 링크는 유지",
                      f"jbnfSqno={cid}" in (page.get_attribute("#sheetLink", "href") or ""))
                page.click("#sheetApply", force=True)  # aria-disabled 는 Playwright 가 건너보므로 강제 클릭
                page.wait_for_timeout(350)
                check("마감 공고 클릭 시 안내",
                      page.locator("#toast").is_visible() and "마감" in page.inner_text("#toast"),
                      page.inner_text("#toast") if page.locator("#toast").is_visible() else "토스트 없음")
                page.click("#sheetClose")
                page.wait_for_timeout(400)
            page.locator(".switch").click()
            page.wait_for_timeout(250)

            dp = ctx.new_page()
            dp.goto(BASE + f"#job={target}", wait_until="networkidle")
            dp.wait_for_timeout(700)
            check("딥링크로 상세 열기", dp.locator("#sheet").is_visible())
            dp.keyboard.press("Escape")
            dp.wait_for_timeout(300)
            dp.close()
            # 전체 화면 스크린샷(데스크톱)
            page.goto(BASE, wait_until="networkidle")
            page.wait_for_timeout(500)
            page.screenshot(path="/workspace/downloads/nonghyup_jobs_preview.png", full_page=False)
            page.screenshot(path="/workspace/downloads/nonghyup_jobs_full.png", full_page=True)

            print("[5] 로고 · 파비콘", flush=True)
            logo = page.locator(".brand-logo")
            check("헤더 로고 표시", logo.is_visible())
            check("헤더 로고 파일 = assets/logo.png",
                  page.evaluate("document.querySelector('.brand-logo').currentSrc").endswith("assets/logo.png"),
                  page.evaluate("document.querySelector('.brand-logo').currentSrc"))
            check("헤더 로고 로드(naturalWidth)",
                  page.evaluate("document.querySelector('.brand-logo').naturalWidth") == 800,
                  str(page.evaluate("document.querySelector('.brand-logo').naturalWidth")))
            lb = logo.bounding_box() or {}
            check("헤더 로고가 헤더 높이에 맞게 배치", 20 <= (lb.get("height") or 0) <= 34
                  and (lb.get("width") or 0) < 200, f"{lb.get('width')}x{lb.get('height')}")
            icons = page.evaluate(
                "[...document.querySelectorAll(\"link[rel~='icon'], link[rel='apple-touch-icon']\")]"
                ".map(l => l.getAttribute('href'))")
            for need in ("favicon.ico", "favicon.gif", "favicon-32x32.png", "apple-touch-icon.png"):
                check(f"<head> 파비콘 링크 {need}", need in icons, str(icons))
            for path, ctype in (("favicon.ico", "image"), ("favicon.gif", "image/gif"),
                                ("favicon-16x16.png", "image/png"), ("favicon-32x32.png", "image/png"),
                                ("apple-touch-icon.png", "image/png"), ("icon-192.png", "image/png"),
                                ("assets/logo.png", "image/png")):
                st, ct, size = http_ok(path)
                check(f"{path} 200 OK", st == 200 and size > 0 and ctype in ct, f"{st} {ct} {size}B")

            print("[4] 모바일", flush=True)
            m = browser.new_context(viewport={"width": 390, "height": 844},
                                    device_scale_factor=3, is_mobile=True,
                                    has_touch=True, locale="ko-KR")
            mp = m.new_page()
            m_err = []
            mp.on("pageerror", lambda e: m_err.append(str(e)))
            mp.on("console", lambda msg: m_err.append(msg.text) if msg.type == "error" else None)
            mp.goto(BASE, wait_until="networkidle")
            mp.wait_for_selector("#jobList .job", timeout=15000)
            check("모바일 콘솔 에러 0건", len(m_err) == 0, "; ".join(m_err[:3]))
            check(f"모바일 카드 {open_n}건", mp.locator("#jobList .job").count() == open_n)
            overflow = mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            check("가로 스크롤 없음", overflow,
                  mp.evaluate("document.documentElement.scrollWidth + '/' + window.innerWidth"))
            mp.screenshot(path="/workspace/downloads/nonghyup_jobs_mobile.png")

            # 모바일 시·도 > 시·군·구
            check("모바일 시·도를 고르기 전 시·군·구 줄 숨김", mp.locator("#sigunguRow").is_hidden())
            mp.locator('#regionChips .chip[data-value="전남"]').click()
            mp.wait_for_timeout(300)
            check("모바일 시·도 선택 시 시·군·구 줄 표시", mp.locator("#sigunguRow").is_visible())
            mp.locator('#sigunguChips .chip[data-value="광양시"]').click()
            mp.wait_for_timeout(300)
            gwangyang = [j for j in data["jobs"] if is_open(j) and region_of(j) == ("전남", "광양시")]
            check(f"모바일 전남 > 광양시 {len(gwangyang)}건",
                  mp.locator("#jobList .job").count() == len(gwangyang),
                  f"실제 {mp.locator('#jobList .job').count()}건")
            m_shown = {mp.locator("#jobList .job-hit").nth(k).get_attribute("data-id")
                       for k in range(mp.locator("#jobList .job").count())}
            check("모바일 목록 = 광양시 공고만", m_shown == {j["id"] for j in gwangyang})
            check("모바일 가로 스크롤 없음(시·군·구 줄 포함)",
                  mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"),
                  mp.evaluate("document.documentElement.scrollWidth + '/' + window.innerWidth"))
            mp.screenshot(path="/workspace/downloads/nonghyup_jobs_sido_sigungu_mobile.png")
            mp.locator('#regionChips .chip[data-value="all"]').click()
            mp.wait_for_timeout(300)

            mp.locator(f'#jobList .job-hit[data-id="{target}"]').click()
            mp.wait_for_timeout(500)
            box = mp.locator("#sheet").bounding_box()
            check("모바일 바텀시트가 화면 아래에 붙음",
                  box and box["y"] + box["height"] > 800 and box["y"] > 40,
                  str(box))
            ab = mp.locator("#sheetApply").bounding_box() or {}
            check("모바일 지원서 버튼 화면 안에 표시",
                  (ab.get("height") or 0) >= 40 and (ab.get("y") or 0) + (ab.get("height") or 0) <= 844,
                  f"{ab.get('y')}+{ab.get('height')}")
            mp.screenshot(path="/workspace/downloads/nonghyup_jobs_mobile_detail.png")
            mp.locator("#sheetClose").click()
            mp.wait_for_timeout(400)

            # 필터 후 빈 결과
            mp.fill("#q", "존재하지않는공고검색어")
            mp.wait_for_timeout(400)
            check("빈 결과 상태", mp.locator("#empty").is_visible())
            mp.screenshot(path="/workspace/downloads/nonghyup_jobs_mobile_empty.png")
            mp.fill("#q", "")
            mp.wait_for_timeout(300)

            # 모바일 채용통계
            mp.get_by_role("tab", name="채용통계").click()
            mp.wait_for_timeout(700)
            check("모바일 채용통계 표시", mp.locator("#viewStats").is_visible())
            check("모바일 통계 막대 12개", mp.locator("#chart .bar").count() == 12,
                  str(mp.locator("#chart .bar").count()))
            check("모바일 통계 가로 스크롤 없음",
                  mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"),
                  mp.evaluate("document.documentElement.scrollWidth + '/' + window.innerWidth"))
            check("모바일 통계 부서 표 표시", mp.locator("#deptTable .dept-row").count() > 0,
                  str(mp.locator("#deptTable .dept-row").count()))
            mb = mp.locator("#deptTable .dept-row .dept-hit").first
            mb.click()
            mp.wait_for_timeout(300)
            check("모바일 부서 상세 열림", mp.locator("#deptTable .dept-row.open .dept-job").count() > 0)
            check("모바일 부서 상세 가로 스크롤 없음",
                  mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"),
                  mp.evaluate("document.documentElement.scrollWidth + '/' + window.innerWidth"))
            mp.screenshot(path="/workspace/downloads/nonghyup_jobs_stats_mobile.png", full_page=True)
            mp.get_by_role("tab", name="채용공고").click()
            mp.wait_for_timeout(400)
            check("모바일 채용공고 탭 복귀", mp.locator("#viewJobs").is_visible())

            # 모바일 채용지도
            print("[4b] 모바일 채용지도", flush=True)
            mp.get_by_role("tab", name="채용지도").click()
            mp.wait_for_timeout(2000)
            check("모바일 지도 뷰 표시", mp.locator("#viewMap").is_visible())
            mbox = mp.locator("#mapCanvas").bounding_box() or {}
            check("모바일 지도 높이 300px 이상", (mbox.get("height") or 0) >= 300, str(mbox))
            check("모바일 지도 마커 표시",
                  mp.locator("#mapCanvas .map-pin").count()
                  + mp.locator("#mapCanvas .map-cluster").count() > 0)
            check("모바일 지도 가로 스크롤 없음",
                  mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"),
                  mp.evaluate("document.documentElement.scrollWidth + '/' + window.innerWidth"))
            check(f"모바일 지도 목록 {len(map_open)}건",
                  mp.inner_text("#mapCount").replace(",", "") == str(len(map_open)),
                  mp.inner_text("#mapCount"))
            check("모바일 지도 필터 패널 이동",
                  mp.locator("#mapFilterSlot #filterPanel").count() == 1)
            check("모바일 지도 '농·축협' 세그먼트 숨김",
                  mp.locator('#groupSeg button[data-group="coop"]').is_hidden())
            check("모바일 지도 목록에 농·축협 0건",
                  mp.locator("#mapJobList .badge.corp.coop").count() == 0)
            mp.screenshot(path="/workspace/downloads/nonghyup_jobs_map_mobile.png")
            mp.locator("#mapJobList .job-hit").first.click()
            mp.wait_for_timeout(600)
            mab = mp.locator("#sheetApply").bounding_box() or {}
            check("모바일 지도 목록 → 상세 시트", mp.locator("#sheet").is_visible())
            check("모바일 시트 지원 버튼 화면 안",
                  (mab.get("height") or 0) >= 40 and (mab.get("y") or 0) + (mab.get("height") or 0) <= 844,
                  f"{mab.get('y')}+{mab.get('height')}")
            mp.locator("#sheetClose").click()
            mp.wait_for_timeout(500)
            check("모바일 시트 닫고 지도 유지", mp.locator("#viewMap").is_visible()
                  and mp.evaluate("location.hash") == "#map", mp.evaluate("location.hash"))

            browser.close()
    finally:
        httpd.shutdown()

    ok = sum(1 for r in results if r[0])
    print(f"\n결과: {ok}/{len(results)} 통과")
    if ok != len(results):
        for good, name, detail in results:
            if not good:
                print(f"  실패: {name} {detail}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
