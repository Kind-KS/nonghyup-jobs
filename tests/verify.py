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

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8791
BASE = f"http://127.0.0.1:{PORT}/"

results = []


def check(name, cond, detail=""):
    results.append((bool(cond), name, detail))
    print(("  ✅ " if cond else "  ❌ ") + name + (f"  — {detail}" if detail else ""), flush=True)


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
            def hay(j):
                parts = [j.get("title"), j.get("corp"), j.get("office"), j.get("region"),
                         j.get("category"), j.get("note"), j.get("contact"), j.get("extra"),
                         " ".join(" ".join(str(v) for v in f.values() if isinstance(v, str))
                                  for f in j.get("fields") or []),
                         " ".join(f'{q.get("label")} {q.get("text")}' for q in j.get("qualify") or [])]
                return "".join(str(x) for x in parts if x).replace(" ", "")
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

            print("[3] 상세 시트", flush=True)
            target = open_ids[0]
            page.locator(f'.job-hit[data-id="{target}"]').click()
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
            page.screenshot(path="/workspace/downloads/nonghyup_jobs_detail.png")
            page.click("#sheetClose")
            page.wait_for_timeout(420)
            check("시트 닫힘", not page.locator("#sheet").is_visible())
            check("해시 제거", page.evaluate("location.hash") == "")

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
            mp.locator(f'.job-hit[data-id="{target}"]').click()
            mp.wait_for_timeout(500)
            box = mp.locator("#sheet").bounding_box()
            check("모바일 바텀시트가 화면 아래에 붙음",
                  box and box["y"] + box["height"] > 800 and box["y"] > 40,
                  str(box))
            mp.screenshot(path="/workspace/downloads/nonghyup_jobs_mobile_detail.png")
            mp.locator("#sheetClose").click()
            mp.wait_for_timeout(400)

            # 필터 후 빈 결과
            mp.fill("#q", "존재하지않는공고검색어")
            mp.wait_for_timeout(400)
            check("빈 결과 상태", mp.locator("#empty").is_visible())
            mp.screenshot(path="/workspace/downloads/nonghyup_jobs_mobile_empty.png")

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
