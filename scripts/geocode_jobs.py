#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""공고에 지도 좌표를 붙인다 (API 키 불필요).

원본 공고에는 위도·경도가 없다. 그래서 아래 순서로 좌표를 정하고,
결정된 좌표는 (지역, 사무소) 조합을 키로 data/geo_cache.json 에 영구 캐시한다.
같은 조합은 다시 조회하지 않으므로 매일 수집에서도 새로 들어온 공고만 네트워크를 쓴다.

  1) exact    — 본문에 적힌 도로명 주소를 OSM Nominatim 으로 조회, 또는
                고유 기관·지점명(사무소명)을 지역과 함께 조회해 확인된 좌표
  2) sigungu  — data/sigungu_coords.json 의 시·군·구 대표 좌표
                (동 이름·지점 애칭처럼 시·군·구가 아닌 표기는 '시·도 + 표기'로 조회)
  3) sido     — 시·도 전체/도 전역 표기는 시·도 대표 좌표
  4) hq       — '본부 …'·'다수 지역'·본부 부서는 농협중앙회 본관(서울 중구 통일로 120)

Nominatim 은 무료 공개 API 라 사용 정책을 지킨다(요청 사이 1초 이상, 전용 User-Agent).

사용:
    python3 scripts/geocode_jobs.py                 # data/jobs.json 전체에 geo 붙이고 저장
    python3 scripts/geocode_jobs.py --limit 5       # 점검용
    python3 scripts/geocode_jobs.py --no-network    # 캐시·표만으로 계산
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JOBS_PATH = os.path.join(ROOT, "data", "jobs.json")
GEO_PATH = os.path.join(ROOT, "data", "geo_cache.json")
SIGUNGU_PATH = os.path.join(ROOT, "data", "sigungu_coords.json")
KST = dt.timezone(dt.timedelta(hours=9))
UA = ("nonghyup-jobs-map/1.0 (job map viewer; "
      "+https://github.com/Kind-KS/nonghyup-jobs)")
NOMINATIM = "https://nominatim.openstreetmap.org/search"

# 농협중앙회 본관 — '본부'·'다수 지역' 공고의 대표 위치
HQ = {"lat": 37.5658, "lng": 126.9676, "label": "농협중앙회 본관 · 서울 중구 통일로 120",
      "query": "서울특별시 중구 통일로 120"}
GEO_SOURCE = "OpenStreetMap Nominatim + 통계청 시·군·구 경계(data/sigungu_coords.json)"

SIDO_FULL = {
    "서울": ("서울특별시",), "부산": ("부산광역시",), "대구": ("대구광역시",),
    "인천": ("인천광역시",), "광주": ("광주광역시", "전남광주통합특별시"),
    "대전": ("대전광역시",), "울산": ("울산광역시",), "세종": ("세종특별자치시",),
    "경기": ("경기도",), "강원": ("강원특별자치도", "강원도"),
    "충북": ("충청북도",), "충남": ("충청남도",),
    "전북": ("전북특별자치도", "전라북도"),
    "전남": ("전라남도", "전남광주통합특별시"),
    "경북": ("경상북도",), "경남": ("경상남도",), "제주": ("제주특별자치도",),
}

# 도로명 주소: 시·도 표기로 시작해 '…로/길' + 번지
SIDO_ALT = "|".join(SIDO_FULL)
ADDR_RE = re.compile(
    r"(?:%s)(?:특별시|광역시|특별자치시|특별자치도|도)?\s*"
    r"[가-힣A-Za-z0-9·\s]{2,30}?(?:로|길)\s*\d+(?:-\d+)?" % SIDO_ALT
)
# '근무지'·'주소' 표기 뒤에 오는 주소를 우선 고른다
ADDR_HINT_RE = re.compile(r"(?:주\s*소|근\s*무\s*지|소재지)\s*[:：]?\s*(.+)")


def now_iso() -> str:
    return dt.datetime.now(KST).isoformat(timespec="seconds")


def load_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


# ── 지역 파싱 (scripts/scrape_nh_jobs.py 의 split_region 과 같은 규칙) ──────────
def split_region(region: str) -> tuple[str, str]:
    sid = "|".join(["서울", "경기", "인천", "부산", "대구", "광주", "대전", "울산", "세종",
                    "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주", "전국"])
    raw = re.sub(r"\s+", " ", (region or "").strip())
    flat = raw.replace(" ", "")
    sido = ""
    for name in sid.split("|"):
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


def text_of(job: dict) -> str:
    parts = [job.get("note"), job.get("contact"), job.get("extra"), job.get("etc"),
             job.get("documents")]
    for f in job.get("fields") or []:
        for k in ("workplace", "office", "qual"):
            if f.get(k):
                parts.append(str(f[k]))
    return "\n".join(p for p in parts if p)


def extract_address(job: dict) -> str:
    """공고 본문에서 도로명 주소 하나를 뽑는다(없으면 '')."""
    body = text_of(job)
    cands: list[str] = []
    for line in body.split("\n"):
        m = ADDR_HINT_RE.search(line)
        if m:
            cands.extend(ADDR_RE.findall(line))
    cands.extend(ADDR_RE.findall(body))
    for raw in cands:
        a = re.sub(r"\s+", " ", raw).strip(" .,)]}")
        # '경기도 성남시 분당구 성남대로 43' 처럼 번지까지 온 것만 쓴다
        if re.search(r"(?:로|길)\s*\d", a) and len(a) >= 10:
            return a
    return ""


# ── Nominatim ────────────────────────────────────────────────────────────────
class Geocoder:
    def __init__(self, allow_network: bool = True, interval: float = 1.1):
        self.allow_network = allow_network
        self.interval = interval
        self._last = 0.0
        self.calls = 0

    def search(self, query: str, limit: int = 3) -> list[dict]:
        if not self.allow_network or not query:
            return []
        wait = self.interval - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        params = urllib.parse.urlencode({
            "q": query, "format": "jsonv2", "addressdetails": 1,
            "countrycodes": "kr", "limit": limit, "accept-language": "ko",
        })
        req = urllib.request.Request(f"{NOMINATIM}?{params}", headers={"User-Agent": UA})
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = json.loads(r.read().decode("utf-8"))
                self.calls += 1
                self._last = time.time()
                return data if isinstance(data, list) else []
            except Exception as e:  # noqa: BLE001
                self._last = time.time()
                if attempt == 2:
                    print(f"  ! Nominatim 실패({e}) — {query}", file=sys.stderr, flush=True)
                    return []
                time.sleep(2.5 * (attempt + 1))
        return []


def place_ok(hit: dict, sido: str, sigungu: str) -> bool:
    """조회 결과가 공고의 시·도(와 시·군·구) 안에 있는지 확인한다."""
    addr = hit.get("address") or {}
    text = " ".join([hit.get("display_name") or "", " ".join(str(v) for v in addr.values())])
    flat = text.replace(" ", "")
    if sido and sido != "본부":
        names = SIDO_FULL.get(sido, ())
        if names and not any(n.replace(" ", "") in flat for n in names):
            return False
    if sigungu:
        base = sigungu.replace(" ", "")
        if base and base not in flat:
            return False
    try:
        lat, lng = float(hit["lat"]), float(hit["lon"])
    except (KeyError, TypeError, ValueError):
        return False
    return 32 < lat < 39.6 and 124 < lng < 132.5


def hit_to_geo(hit: dict, precision: str, method: str, label: str = "") -> dict:
    return {
        "lat": round(float(hit["lat"]), 5),
        "lng": round(float(hit["lon"]), 5),
        "precision": precision,
        "method": method,
        "label": label or (hit.get("display_name") or "")[:120],
        "resolved_at": now_iso(),
    }


class Resolver:
    def __init__(self, table: dict, cache: dict, geocoder: Geocoder):
        self.table = table
        self.cache = cache
        self.geo = geocoder
        self.sido_items = table.get("sido") or {}
        self.items = table.get("items") or {}

    # ── 표·캐시 조회 ───────────────────────────────────────────
    def table_hit(self, sido: str, sub: str) -> dict | None:
        if not sub:
            return None
        return self.items.get(f"{sido}|{sub}")

    def sido_hit(self, sido: str) -> dict | None:
        it = self.sido_items.get(sido)
        return it if it else None

    def resolve(self, job: dict) -> dict:
        region = job.get("region") or ""
        sido, sub = split_region(region)
        office = (job.get("office") or "").strip()
        key = f"{region}|{office}"
        if key in self.cache:
            return self.cache[key]

        geo = None
        # 1) 도로명 주소 → 정확 위치
        addr = extract_address(job)
        if addr:
            for hit in self.geo.search(addr, limit=3):
                if place_ok(hit, sido, sub if sub not in ("본부", f"{sido} 전체") else ""):
                    geo = hit_to_geo(hit, "exact", "address", addr)
                    break
        # 2) 고유 기관·지점명 → 정확 위치
        if geo is None and office and not re.search(r"(전체|다수 지역|본부 전체)$", office):
            q = f"{office} {sido} {sub}".strip() if sido != "본부" else f"{office} 서울"
            for hit in self.geo.search(q, limit=3):
                if place_ok(hit, sido, sub if sub not in ("본부", f"{sido} 전체") else ""):
                    geo = hit_to_geo(hit, "exact", "office", office)
                    break
        # 3) 시·군·구 대표 좌표
        if geo is None:
            it = self.table_hit(sido, sub)
            if it:
                geo = {"lat": it["lat"], "lng": it["lng"], "precision": "sigungu",
                       "method": "sigungu", "label": f"{sido} {sub} 대표 위치",
                       "resolved_at": now_iso()}
        # 4) 시·군·구가 아닌 표기(동·지점 애칭) → '시·도 + 표기' 조회
        if geo is None and sido not in ("본부",) and sub and sub != f"{sido} 전체" \
                and "본부" not in sub:
            for hit in self.geo.search(f"{sido} {sub}", limit=3):
                if place_ok(hit, sido, ""):
                    geo = hit_to_geo(hit, "sigungu", "sub-search", f"{sido} {sub}")
                    break
        # 5) 시·도 대표 좌표
        if geo is None and sido not in ("본부",) and sido != "전국":
            it = self.sido_hit(sido)
            if it:
                geo = {"lat": it["lat"], "lng": it["lng"], "precision": "sido",
                       "method": "sido", "label": f"{sido} 대표 위치",
                       "resolved_at": now_iso()}
        # 6) 본부·다수 지역 → 농협중앙회 본관
        if geo is None:
            geo = {"lat": HQ["lat"], "lng": HQ["lng"], "precision": "hq", "method": "hq",
                   "label": HQ["label"], "resolved_at": now_iso()}

        geo["key"] = key
        self.cache[key] = geo
        return geo


def attach_geo(jobs: list[dict], *, allow_network: bool = True, verbose: bool = False,
               cache: dict | None = None, progress=None) -> tuple[list[dict], dict]:
    """공고 목록에 geo 를 붙이고 (목록, 캐시) 를 돌려준다.

    progress: 20건마다 호출되는 콜백(store) — 중간에 끊겨도 캐시를 남기려고 쓴다.
    """
    table = load_json(SIGUNGU_PATH, {})
    if not table.get("items"):
        raise SystemExit("data/sigungu_coords.json 이 없습니다. "
                         "scripts/build_sigungu_coords.py 를 먼저 실행하세요.")
    store = cache if cache is not None else load_json(GEO_PATH, {})
    if not isinstance(store.get("entries"), dict):
        store = {"version": 1, "entries": {}}
    resolver = Resolver(table, store["entries"], Geocoder(allow_network))
    before = len(store["entries"])
    for i, job in enumerate(jobs, 1):
        geo = resolver.resolve(job)
        job["geo"] = {k: geo[k] for k in ("lat", "lng", "precision", "method", "label")}
        if progress and i % 20 == 0:
            store["version"] = 1
            store["source"] = GEO_SOURCE
            store["generated_at"] = now_iso()
            progress(store)
    store["version"] = 1
    store["source"] = GEO_SOURCE
    store["generated_at"] = now_iso()
    if verbose:
        from collections import Counter
        c = Counter(j["geo"]["precision"] for j in jobs)
        print(f"  지도 좌표: 정확 {c.get('exact', 0)} · 시·군·구 {c.get('sigungu', 0)}"
              f" · 시·도 {c.get('sido', 0)} · 본부 {c.get('hq', 0)}"
              f" (캐시 {before}→{len(store['entries'])}, 조회 {resolver.geo.calls}회)", flush=True)
    return jobs, store


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="점검용: 앞에서 N건만")
    ap.add_argument("--no-network", action="store_true", help="Nominatim 조회 없이 계산")
    ap.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 결과만 출력")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    payload = load_json(JOBS_PATH, None)
    if not payload:
        raise SystemExit("data/jobs.json 이 없습니다. 먼저 수집기를 실행하세요.")
    jobs = payload.get("jobs") or []
    if args.limit:
        jobs = jobs[: args.limit]
    jobs, store = attach_geo(jobs, allow_network=not args.no_network,
                             verbose=not args.quiet,
                             progress=None if args.dry_run else (lambda s: save_json(GEO_PATH, s)))

    if not args.dry_run:
        if not args.limit:
            payload["jobs"] = jobs
            payload["geo"] = {
                "cached": len(store["entries"]),
                "generated_at": store["generated_at"],
            }
            save_json(JOBS_PATH, payload)
        save_json(GEO_PATH, store)

    if not args.quiet:
        from collections import Counter
        c = Counter(j["geo"]["precision"] for j in jobs)
        print(f"공고 {len(jobs)}건 → 정확 {c.get('exact', 0)} · 시·군·구 {c.get('sigungu', 0)}"
              f" · 시·도 {c.get('sido', 0)} · 본부 {c.get('hq', 0)}")
        print(f"캐시 {len(store['entries'])}건 → {GEO_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
