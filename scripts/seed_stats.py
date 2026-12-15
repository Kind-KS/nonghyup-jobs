#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""data/stats.json 초기 시드 생성.

이미 받아 둔 data/jobs.json(상세 포함분)과 data/.list_cache.json(목록 캐시)에서
농협중앙회·NH농협은행 공고를 모아 채용통계 누적 파일을 만든다.
GitHub Actions 의 전체 페이지 수집이 돌기 전에도 통계 탭이 바로 뜨게 하는 용도이며,
이후 수집기는 이 파일에 id 기준으로 계속 병합한다(기존 기록은 지우지 않는다).

사용:
    python3 scripts/seed_stats.py
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from scrape_nh_jobs import (  # noqa: E402
    DATA_PATH, KST, LIST_CACHE_PATH, STATS_CORPS, load_stats, merge_stats, save_stats,
)


def read_json(path: str):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def main() -> int:
    today = dt.datetime.now(KST).date()
    rows: list[dict] = []
    seen: set[str] = set()

    for src in (read_json(DATA_PATH) or {}, read_json(LIST_CACHE_PATH) or {}):
        for r in src.get("jobs") or src.get("rows") or []:
            if (r.get("corp") or "") not in STATS_CORPS:
                continue
            rid = str(r.get("id") or "")
            if not rid or rid in seen:
                continue
            seen.add(rid)
            rows.append({
                "id": rid,
                "corp": r.get("corp", ""),
                "title": r.get("title", ""),
                "category": r.get("category", ""),
                "region": r.get("region", ""),
                "office": r.get("office", ""),
                "start": r.get("start", ""),
                "end": r.get("end", ""),
                "period": r.get("period", ""),
            })

    pages_total = (read_json(LIST_CACHE_PATH) or {}).get("pages_total", 0)
    stats_old = load_stats()
    # 이미 누적된 기록도 같은 규칙으로 부서명을 다시 뽑아 둔다(분류 규칙을 고쳤을 때 반영)
    for r in stats_old.get("jobs") or []:
        rid = str(r.get("id") or "")
        if not rid or rid in seen:
            continue
        seen.add(rid)
        rows.append({k: r.get(k, "") for k in
                     ("corp", "title", "category", "region", "office", "start", "end", "period")} | {"id": rid})
    jobs, added, updated = merge_stats(stats_old, rows, today)
    payload = save_stats(jobs, pages_total)
    st = payload["stats"]
    print(f"시드 {len(rows)}건 → 누적 {st['jobs']}건 (신규 {added}·갱신 {updated})")
    print(f"  부서 집힌 공고 {st['with_dept']}건 · 부서 {st['departments']}곳 "
          f"(본부 {st['by_dept_scope'].get('hq', 0)} / 지부·영업부 {st['by_dept_scope'].get('branch', 0)})")
    print(f"  기간 {st['first_start']} ~ {st['last_start']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
