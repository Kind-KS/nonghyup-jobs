#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""시·군·구 대표 좌표 테이블(data/sigungu_coords.json)을 만든다.

지도 탭은 API 키가 필요 없는 방식만 쓰므로, 시·군·구 이름 → 좌표 변환은
아래 두 가지를 쓴다.

1) 이 스크립트가 만드는 정적 테이블 — 통계청 기준 시·군·구 경계(GeoJSON)의
   무게중심. 250여 개 시·군·구를 한 번에 담아 두어 네트워크 없이도 모든 공고가
   해당 시·군·구에 표시된다.
2) 정밀 좌표가 필요한 공고(도로명 주소가 있는 경우)는 scripts/geocode_jobs.py 가
   OSM Nominatim 으로 한 번만 조회해 data/geo_cache.json 에 영구 캐시한다.

사용:
    python3 scripts/build_sigungu_coords.py            # 내려받아 다시 계산
    python3 scripts/build_sigungu_coords.py --offline  # data/skorea_municipalities.json 사용
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_PATH = os.path.join(ROOT, "data", "sigungu_coords.json")
GEO_PATH = os.path.join(ROOT, "data", "skorea_municipalities.json")
GEO_URL = ("https://raw.githubusercontent.com/southkorea/southkorea-maps/master/"
           "kostat/2013/json/skorea_municipalities_geo_simple.json")
KST = dt.timezone(dt.timedelta(hours=9))
UA = "nonghyup-jobs-map/1.0 (+https://github.com/Kind-KS/nonghyup-jobs)"

# 통계청 시·도 코드 앞 두 자리 → 앱이 쓰는 시·도 짧은 이름
SIDO_BY_CODE = {
    "11": "서울", "21": "부산", "22": "대구", "23": "인천", "24": "광주",
    "25": "대전", "26": "울산", "29": "세종", "31": "경기", "32": "강원",
    "33": "충북", "34": "충남", "35": "전북", "36": "전남", "37": "경북",
    "38": "경남", "39": "제주",
}
# 이름은 그대로 두되, 시·도만 옮겨 간 곳(2023 군위군 대구 편입 등)을 보정한다
SIDO_OVERRIDE = {"군위군": "대구"}


def fetch_geojson(offline: bool) -> dict:
    if offline:
        with open(GEO_PATH, encoding="utf-8") as f:
            return json.load(f)
    try:
        req = urllib.request.Request(GEO_URL, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=90) as r:
            raw = r.read().decode("utf-8")
        data = json.loads(raw)
        with open(GEO_PATH, "w", encoding="utf-8") as f:
            f.write(raw)
        return data
    except Exception as e:  # noqa: BLE001
        if os.path.exists(GEO_PATH):
            print(f"  ! 내려받기 실패({e}) — 저장된 파일 사용", file=sys.stderr)
            with open(GEO_PATH, encoding="utf-8") as f:
                return json.load(f)
        raise


def ring_centroid(ring: list) -> tuple[float, float, float]:
    """다각형 고리(경도, 위도 목록)의 면적·무게중심."""
    area = cx = cy = 0.0
    for i in range(len(ring) - 1):
        x1, y1 = ring[i][0], ring[i][1]
        x2, y2 = ring[i + 1][0], ring[i + 1][1]
        cross = x1 * y2 - x2 * y1
        area += cross
        cx += (x1 + x2) * cross
        cy += (y1 + y2) * cross
    if area == 0:
        xs = [p[0] for p in ring] or [0]
        ys = [p[1] for p in ring] or [0]
        return sum(xs) / len(xs), sum(ys) / len(ys), 0.0
    return cx / (3 * area), cy / (3 * area), abs(area) / 2


def feature_centroid(geom: dict) -> tuple[float, float, float]:
    """Geometry(면·다면)의 면적 무게중심 → (위도, 경도, 면적)."""
    polys = []
    if geom["type"] == "Polygon":
        polys = [geom["coordinates"]]
    elif geom["type"] == "MultiPolygon":
        polys = geom["coordinates"]
    best = (0.0, 0.0, -1.0)
    for poly in polys:
        if not poly:
            continue
        x, y, a = ring_centroid(poly[0])
        if a > best[2]:
            best = (x, y, a)
    lng, lat, area = best
    return lat, lng, area


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="저장된 GeoJSON 사용")
    args = ap.parse_args()

    data = fetch_geojson(args.offline)
    items: dict[str, dict] = {}
    sido_acc: dict[str, list] = {}
    merged: dict[tuple[str, str], list] = {}

    for f in data["features"]:
        props = f.get("properties") or {}
        code = str(props.get("code") or "")
        name = (props.get("name") or "").strip()
        if len(name) < 2:  # 이름이 잘린 조각(예: '시')은 버린다
            continue
        sido = SIDO_OVERRIDE.get(name) or SIDO_BY_CODE.get(code[:2])
        if not sido:
            continue
        lat, lng, _ = feature_centroid(f["geometry"])
        if not (32 < lat < 39.5 and 124 < lng < 132):
            continue
        items[f"{sido}|{name}"] = {
            "sido": sido, "name": name, "lat": round(lat, 5), "lng": round(lng, 5),
        }
        sido_acc.setdefault(sido, []).append((lat, lng))
        # '창원시성산구'·'청주시상당구' 처럼 구 단위로 쪼개진 시 → 시 단위 이름도 함께 담는다
        m = re.match(r"^(.+?시)[가-힣]+구$", name)
        if m:
            merged.setdefault((sido, m.group(1)), []).append((lat, lng))

    for (sido, base), rows in merged.items():
        key = f"{sido}|{base}"
        if key in items:
            continue
        # 구 단위 무게중심을 평균해 시 전체 대표 좌표로 쓴다
        lats = [r[0] for r in rows]
        lngs = [r[1] for r in rows]
        items[key] = {
            "sido": sido, "name": base,
            "lat": round(sum(lats) / len(lats), 5),
            "lng": round(sum(lngs) / len(lngs), 5),
            "merged_from": len(rows),
        }

    sido_items = {
        s: {"lat": round(sum(p[0] for p in pts) / len(pts), 5),
            "lng": round(sum(p[1] for p in pts) / len(pts), 5),
            "n": len(pts)}
        for s, pts in sido_acc.items()
    }

    payload = {
        "source": GEO_URL,
        "basis": "통계청 시·군·구 경계(2013, 단순화) 면적 무게중심",
        "generated_at": dt.datetime.now(KST).isoformat(timespec="seconds"),
        "count": len(items),
        "sido": sido_items,
        "items": dict(sorted(items.items())),
    }
    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    tmp = OUT_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    os.replace(tmp, OUT_PATH)
    print(f"시·군·구 {len(items)}곳 · 시·도 {len(sido_items)}곳 → {OUT_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
