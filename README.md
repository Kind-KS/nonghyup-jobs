# 범농협 채용공고 한눈에 (nonghyup-jobs)

농협중앙회·NH농협금융지주·NH농협은행·NH농협생명·NH농협손해보험·경제지주·계열사·농·축협의
채용공고를 **진행중인 것만 마감임박순으로** 모아 보는 정적 웹앱입니다.

> ⚠️ **비공식 오픈소스 프로젝트**
> 이 사이트는 NH농협 및 범농협 채용시스템(`with.nonghyup.com`)과 **아무런 관련이 없는** 개인 프로젝트입니다.
> 공고의 원문 확인과 입사지원 접수는 모두 공식 [범농협 채용시스템](https://with.nonghyup.com/jbnf/jbnfLst.do)에서만 진행됩니다.
> 이 사이트는 지원서를 받지 않으며, 어떠한 대리 접수·수정도 하지 않습니다.

## 무엇을 하나요

| 기능 | 설명 |
| --- | --- |
| 진행중 공고 기본 노출 | 마감된 공고는 숨기고, 필요할 때 `마감 공고 포함` 토글로 확인 |
| D-Day 배지 | `오늘마감`(레드) · `D-3` 이내(오렌지) · 그 외(블루) · `마감`(그레이) |
| 정렬 | 마감임박순(기본) / 최신순 |
| 법인 세그먼트 | 전체 · 중앙회·금융 · 경제·유통·계열사 · 농·축협 |
| 필터 | 채용구분, 지역(시·도, 본부) — 각 칩에 현재 건수 표시 |
| 검색 | 공고명·법인·사무소·직무·참고사항·문의처 실시간 검색 |
| 상세 | 모집분야 표, 참고사항(직무·급여·근무지 원문 보존), 지원자격·우대사항, 전형절차, 발표·접수 방법, 제출서류, 문의처, 원문 바로가기 |

모바일에서는 상세가 **바텀시트**로, 데스크톱에서는 **중앙 모달**로 열립니다.
`#job=91927` 형태의 해시 링크로 특정 공고를 바로 공유할 수 있습니다.

## 구조

```
index.html          토스 UI 화면 (Pretendard, #3182F6, #F2F4F6)
styles.css          디자인 시스템
app.js              data/jobs.json 렌더 · 필터 · 검색 · 상세
data/jobs.json      수집 결과 (진행중 전량 + 최근 14일 마감)
scripts/
  scrape_nh_jobs.py 목록·상세 수집기 (urllib + CookieJar)
  make_icons.py     favicon/PNG 아이콘 생성
tests/verify.py     Playwright 렌더링·동작 검증 (데스크톱·모바일)
.github/workflows/scrape.yml  매일 07:30·13:30·19:30 KST 자동 수집 → 커밋
```

## 수집 방식

- 목록: `POST https://with.nonghyup.com/jbnf/jbnfLst.do` (`pageIndex`, 10건/페이지)
- 상세: `GET  https://with.nonghyup.com/jbnf/jbnfDtl.do?jbnfSqno=<번호>`
- `http.cookiejar.CookieJar` 로 세션 쿠키를 유지해야 조회됩니다. 요청 간 0.12초 대기.
- 전체 1,600여 건을 모두 긁지 않고, **접수 마감일이 오래된 페이지가 3장 연속 나오면 조기 종료**합니다
  (현재 진행중 전량 + 최근 14일 마감 공고만 수집).
- 이미 수집한 마감 공고의 상세는 `data/jobs.json` 에서 재사용하고, 같은 날 재실행 시에는
  `data/.detail_cache.json` 을 써서 실행 시간을 줄입니다.

```bash
python3 scripts/scrape_nh_jobs.py                 # 증분 수집
python3 scripts/scrape_nh_jobs.py --days 30       # 최근 마감 30일까지
python3 scripts/scrape_nh_jobs.py --max-pages 3   # 목록만 3페이지 (점검)
```

## 로컬에서 보기

```bash
python3 -m http.server 8791        # 저장소 루트에서
# http://127.0.0.1:8791/
```

`fetch('data/jobs.json')` 를 쓰므로 `file://` 로 열면 동작하지 않습니다.

## 검증

```bash
python3 tests/verify.py            # 로컬 서버를 직접 띄워 Playwright 로 확인
```

데스크톱·모바일에서 콘솔 에러 0건, 진행중 건수, 정렬, 세그먼트·칩·검색 필터, 마감 포함 토글,
상세 시트 열기/닫기, 해시 딥링크, 바텀시트 위치, 빈 결과 상태, 가로 스크롤 없음을 확인합니다.

## 배포

- GitHub: `Kind-KS/nonghyup-jobs`
- Vercel: 정적 사이트로 배포 (빌드 없음, `data/jobs.json` 만 자동 갱신)
- 자동 수집: GitHub Actions `scrape.yml` (KST 07:30 · 13:30 · 19:30). 예약 실행은 GitHub 사정에 따라
  몇 분~수십 분 늦게 뜰 수 있습니다.

## 데이터·저작권

채용공고의 내용은 범농협 채용시스템이 공개한 정보이며, 이 저장소는 이를 정리해 보여 주는 뷰어입니다.
공고문의 권리는 각 법인에 있습니다. 수집기·화면 코드는 MIT 라이선스입니다.
