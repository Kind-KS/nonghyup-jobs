#!/usr/bin/env python3
# 실서버(nonghyup-jobs.vercel.app) 채용지도 확인 — 임시 스크립트.
import os
from playwright.sync_api import sync_playwright

BASE = "https://nonghyup-jobs.vercel.app/"

env = dict(os.environ)
env["LD_LIBRARY_PATH"] = ":".join([
    "/workspace/.chromedeps/root/usr/lib/x86_64-linux-gnu",
    "/workspace/.chromedeps/usr/lib/x86_64-linux-gnu",
    "/workspace/.chromedeps/root/lib/x86_64-linux-gnu",
    "/workspace/.chromedeps/lib/x86_64-linux-gnu",
    "/workspace/.tools/root/usr/lib/x86_64-linux-gnu",
]) + ":" + env.get("LD_LIBRARY_PATH", "")
chrome = "/workspace/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome"
kw = {"headless": True, "env": env}
if os.path.exists(chrome):
    kw["executable_path"] = chrome

with sync_playwright() as p:
    b = p.chromium.launch(**kw)
    ctx = b.new_context(viewport={"width": 1440, "height": 1100}, device_scale_factor=2, locale="ko-KR")
    page = ctx.new_page()
    errs = []
    page.on("console", lambda m: errs.append(f"[{m.type}] {m.text}") if m.type == "error" else None)
    page.on("pageerror", lambda e: errs.append(f"[pageerror] {e}"))
    page.goto(BASE + "#map", wait_until="networkidle")
    page.wait_for_timeout(3000)
    print("url:", page.url)
    print("viewMap:", page.locator("#viewMap").is_visible(), "| hash:", page.evaluate("location.hash"))
    print("markers:", page.locator("#mapCanvas .map-pin").count(), "clusters:", page.locator("#mapCanvas .map-cluster").count())
    print("tiles:", page.locator("#mapCanvas .leaflet-tile-loaded").count())
    print("total/exact/approx/places:", page.inner_text("#mapTotal"), page.inner_text("#mapExact"),
          page.inner_text("#mapApprox"), page.inner_text("#mapPlaces"))
    print("list:", page.inner_text("#mapCount"), "cards:", page.locator("#mapJobList .job").count())
    print("stamp:", page.inner_text("#mapStamp"))
    print("errors:", errs[:5])

    # 지도 + 목록이 함께 보이게 스크롤 후 스크린샷
    page.locator("#mapCanvas").scroll_into_view_if_needed()
    page.wait_for_timeout(1200)
    page.evaluate("window.scrollBy(0, -120)")
    page.wait_for_timeout(800)
    page.screenshot(path="/workspace/downloads/nonghyup_jobs_map_desktop.png")

    # 마커 클릭 → 팝업 (여러 건이 모인 지점을 고른다)
    page.locator("#mapCanvas .map-cluster").first.click()
    page.wait_for_timeout(1600)
    counts = page.locator("#mapCanvas .map-pin").count()
    print("after zoom pins:", counts)
    target = None
    for i in range(min(counts, 20)):
        page.locator("#mapCanvas .map-pin").nth(i).click()
        page.wait_for_timeout(700)
        if page.locator(".pop-job").count() > 1:
            target = i
            break
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)
    print("popup:", page.locator(".leaflet-popup").is_visible(), "pop jobs:", page.locator(".pop-job").count(),
          "place:", page.inner_text(".leaflet-popup .pop-place") if page.locator(".leaflet-popup").count() else "-")
    print("selected scope:", page.inner_text("#mapScope"))
    page.screenshot(path="/workspace/downloads/nonghyup_jobs_map_detail.png")

    # 팝업 공고 → 상세 시트
    title = page.locator(".pop-job .pop-t").first.inner_text().strip()
    page.locator(".pop-job").first.click()
    page.wait_for_timeout(900)
    print("sheet:", page.locator("#sheet").is_visible(), "| title match:", page.inner_text("#sheetTitle").strip() == title)
    print("hash:", page.evaluate("location.hash"))
    page.locator("#sheetClose").click()
    page.wait_for_timeout(700)
    print("after close:", page.evaluate("location.hash"), page.locator("#viewMap").is_visible())

    # 목록 → 상세
    page.locator("#mapJobList .job-hit").first.click()
    page.wait_for_timeout(800)
    print("list->sheet:", page.locator("#sheet").is_visible(), "| apply:", page.get_attribute("#sheetApply", "href")[:60] if page.get_attribute("#sheetApply", "href") else None)
    page.keyboard.press("Escape")
    page.wait_for_timeout(400)

    # 지도 탭에서 필터 (법인)
    page.locator('#groupSeg button[data-group="finance"]').click()
    page.wait_for_timeout(1500)
    print("finance total:", page.inner_text("#mapTotal"), "list:", page.inner_text("#mapCount"),
          "pins+clusters:", page.locator("#mapCanvas .map-pin").count() + page.locator("#mapCanvas .map-cluster").count())
    page.locator('#groupSeg button[data-group="all"]').click()
    page.wait_for_timeout(900)

    # 모바일 실서버
    m = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=3, is_mobile=True,
                      has_touch=True, locale="ko-KR")
    mp = m.new_page()
    merrs = []
    mp.on("console", lambda x: merrs.append(x.text) if x.type == "error" else None)
    mp.on("pageerror", lambda e: merrs.append(str(e)))
    mp.goto(BASE + "#map", wait_until="networkidle")
    mp.wait_for_timeout(2800)
    print("mobile:", mp.locator("#viewMap").is_visible(),
          "markers:", mp.locator("#mapCanvas .map-pin").count() + mp.locator("#mapCanvas .map-cluster").count(),
          "overflow:", mp.evaluate("document.documentElement.scrollWidth + '/' + window.innerWidth"),
          "list:", mp.inner_text("#mapCount"), "errors:", merrs[:3])
    mp.locator("#mapCanvas").scroll_into_view_if_needed()
    mp.wait_for_timeout(900)
    mp.screenshot(path="/workspace/downloads/nonghyup_jobs_map_mobile.png")
    print("final errors:", errs[:5])
    b.close()
