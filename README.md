# 트렌드·인기 상품 스카우트 MCP 서버

> 스레드·콘텐츠 소재를 찾을 때 **실시간 급상승 키워드**, **카테고리별 인기 상품**,
> **연관 검색어·연관 상품·관련 뉴스**, **콘텐츠 앵글 초안**을 한 번에 끌어오는 로컬 MCP 서버입니다.
> API 키도, 유료 서비스도, 가입도 필요 없습니다. **0원, 공개 웹·RSS만 사용.**

Claude Desktop(무료 플랜) · VS Code · Cursor 같은 MCP 클라이언트에 붙이면,
"오늘 스레드에 뭐 쓰지?" 같은 질문에 실제 급상승 데이터와 상품 랭킹을 근거로 답합니다.

```
사용자: 오늘 뜨는 키워드 중에 스레드로 쓸 만한 거 있어?
LLM   : (get_trending_keywords 호출 -> suggest_content_angles 호출)
        - 사업: SK스퀘어 지분 매각 보도로 검색 급상승, 관련 뉴스 3건
        - 앵글 1 (스레드): '사업'이 검색 급상승한 이유 -> "SK스퀘어, FSK L&S 지분 768억원에 ..."
        - 앵글 2 (릴스): '로벤'이 검색 상위에 오른 까닭 -> "무슨 일일까요?" 질문형
        ...

사용자: 만두 소재로 뭐 쓸 수 있어?
LLM   : (get_related_products("만두") 호출 -> suggest_content_angles("만두") 호출)
        - 연관 검색어: 만두 추천, 만두 종류, ...
        - 연관 상품: 오아시스마켓 간식 카테고리 1위 우리밀 무항생제 김치 손만두 (9,200원, 48% 할인)
        - 앵글: 랭킹에서 먼저 볼 상품 / 체크리스트 / 가격대별 선택 가이드 ...
```

---

## 1. 왜 만들었나

콘텐츠 소재를 찾을 때마다 사람이 하던 일을 그대로 툴로 옮겼습니다.

| 하던 일 | 이 서버의 대응 |
|---|---|
| 구글 트렌드에 들어가 오늘 급상승을 훑는다 | `get_trending_keywords` 가 키워드·검색량·관련 뉴스까지 반환 |
| 화해·YES24·오아시스마켓 랭킹을 카테고리별로 오간다 | `get_popular_products` 가 5개 카테고리를 같은 형식으로 정리 |
| 검색창에 키워드를 치고 자동완성·연관 상품을 본다 | `get_related_products` 가 연관 검색어·연관 상품·뉴스를 한 번에 |
| 본 데이터를 스레드 글로 바꾼다 | `suggest_content_angles` 가 근거(evidence) 달린 앵글 초안 생성 |

서비스기획·AX·BizOps 이력서에 넣을 수 있도록 **외부 API 키 없이**, **장애 시에도 안전하게**
동작하는 구조(캐시·스냅샷 폴백)를 갖췄습니다.

---

## 2. 핵심 특징

- **MCP 표준 stdio 서버**: `initialize` → `tools/list` → `tools/call` 전 과정을 실제 프로세스로 검증
- **툴 4종**: 급상승 키워드 / 카테고리별 인기 상품 / 연관 검색어·연관 상품 / 콘텐츠 앵글 제안
- **API 키 0개, 비용 0원**: Google Trends RSS, 네이버 자동완성, Google 뉴스 검색 RSS,
  화해·YES24·오아시스마켓 공개 페이지. 표준 라이브러리(urllib, ElementTree)만 사용
- **3중 폴백**: 라이브 조회 → 최근 캐시(15분~6시간 TTL) → 오래된 캐시 → 내장 스냅샷
- **오프라인 모드**: `SCOUT_OFFLINE=1` 이면 네트워크를 전혀 타지 않고 캐시·스냅샷만으로 동작
- **재현 가능한 테스트 31개**: 파서 단위 테스트 + 로컬 목 HTTP 서버 폴백 테스트 +
  stdio JSON-RPC 프로토콜 테스트 + 공식 MCP SDK 클라이언트 상호운용 테스트
- **신선도 표시**: 모든 응답의 `meta.origin`(live/cache/stale_cache/snapshot)과 `meta.notice` 로
  데이터 출처와 실패 원인을 투명하게 노출

---

## 3. 툴 4종

| # | 툴 | 하는 일 | 주요 파라미터 |
|---|---|---|---|
| 1 | `get_trending_keywords` | 실시간·일간 급상승 키워드 + 관련 뉴스 | `geo`(기본 KR), `limit`(1~25), `include_news` |
| 2 | `get_popular_products` | 카테고리별 인기 상품 랭킹 | `category`(beauty/books/snack/living/popular), `limit`(1~50) |
| 3 | `get_related_products` | 연관 검색어 + 연관 상품 + 관련 뉴스 + 검색 링크 | `keyword`(필수), `category`(auto), `limit`, `include_news` |
| 4 | `suggest_content_angles` | 스레드·릴스·블로그·카드뉴스 앵글 초안 | `keyword`(비우면 급상승 기반), `channel`, `limit`, `geo` |

### 3-1. `get_trending_keywords`

Google Trends 일간 급상승 RSS(`trends.google.com/trending/rss?geo=KR`)를 파싱합니다.
각 항목에는 순위, 키워드, 추정 검색량, 발행 시각, 관련 뉴스(제목·출처·링크)가 들어갑니다.

```json
{
  "tool": "get_trending_keywords",
  "geo": "KR",
  "updated_at": "2026-12-18T19:30:00+09:00",
  "keywords": [
    {
      "rank": 1,
      "keyword": "사업",
      "approx_traffic": "500+",
      "published_at": "2026-12-18T19:30:00+09:00",
      "news_count": 3,
      "news": [
        {"title": "SK스퀘어, FSK L&S 지분 768억원에 SK네트웍스 매각", "source": "연합뉴스", "url": "https://www.yna.co.kr/..."}
      ]
    }
  ],
  "meta": {"origin": "live", "stale": false, "offline": false, "sources": ["..."], "notice": null}
}
```

### 3-2. `get_popular_products`

카테고리별 소스와 정렬 기준은 다음과 같습니다. 한글 별칭(`뷰티`, `도서`, `간식`, `생필품`, `인기`)도 됩니다.

| `category` | 라벨 | 소스 | 비고 |
|---|---|---|---|
| `beauty` | 뷰티 | 화해 실시간 랭킹 (`hwahae.co.kr/rankings`) | 20개, 평점 5점 만점, 리뷰 키워드 포함 |
| `books` | 도서 | YES24 베스트셀러 (`yes24.com/Product/Category/BestSeller`) | 24개, 평점 10점 만점, 저자·출판사 포함 |
| `snack` | 간식 | 오아시스마켓 간식 카테고리(119) 인기순 | 60개 |
| `living` | 생필품 | 오아시스마켓 생활/주방 카테고리(218) 인기순 | 60개 |
| `popular` | 인기 | 오아시스마켓 인기 카테고리(111) | 60개 |

상품 공통 필드: `rank`, `name`, `brand`, `price`, `original_price`, `discount_rate`,
`rating`, `review_count`, `tags`, `url`, `description` (소스에 따라 일부 null).

### 3-3. `get_related_products`

`keyword` 하나로 네 가지를 모읍니다.

1. **연관 검색어**: 네이버 검색 자동완성(`ac.search.naver.com`)을 키워드와 `키워드 추천` 두 가지로 조회
2. **연관 상품**: 보유 카탈로그(뷰티·도서·간식·생필품·인기)에서 이름·브랜드·태그·설명을 매칭하고
   `match_reason`(왜 걸렸는지)을 붙여 반환
3. **관련 뉴스**: Google 뉴스 검색 RSS 상위 5건
4. **검색 링크**: 네이버 검색·네이버 쇼핑·Google 트렌드·화해 검색 바로가기

### 3-4. `suggest_content_angles`

- `keyword`를 주면: 연관 검색어·연관 상품·관련 뉴스를 근거로 앵글 후보를 만듭니다.
  유형은 `search_terms`, `ranking_pick`, `news_hook`, `checklist`, `price_guide`, `question`.
- `keyword`를 비우면: 오늘의 급상승 키워드 상위에서 `trend_news` / `trend_question` 앵글을 만듭니다.
- 각 앵글: `title`, `hook`(첫 문장), `outline`(구성 3줄), `format`(스레드/릴스/블로그/카드뉴스),
  `evidence`(실제 조회 데이터), `hashtags`.
- 문장은 규칙 기반 템플릿에 실제 수치(가격·할인율·리뷰 수·검색량·뉴스 제목)를 채워 넣습니다.
  외부 LLM을 호출하지 않으므로 같은 입력이면 항상 같은 결과가 나옵니다.

전체 응답 예시 4종은 [`docs/sample_responses.json`](docs/sample_responses.json)에 있습니다.

---

## 4. 데이터 소스와 폴백·캐시 구조

```
        요청
         │
         ▼
┌──────────────────┐   신선한 캐시 있음    ┌────────────────────┐
│  cache.get_or_   │────────────────────▶│ origin: "cache"     │
│  fetch(key, ttl) │                      └────────────────────┘
└────────┬─────────┘
         │ 캐시 없음/만료 & 온라인
         ▼
┌──────────────────┐   성공                ┌────────────────────┐
│  라이브 조회      │────────────────────▶│ 캐시 저장 후 "live"  │
│  (소스별 fetcher) │                      └────────────────────┘
└────────┬─────────┘
         │ 실패 (타임아웃·HTTP 오류·파싱 오류) 또는 오프라인
         ▼
┌──────────────────┐   있음                ┌────────────────────┐
│  오래된 캐시      │────────────────────▶│ origin: "stale_cache"│
└────────┬─────────┘                      └────────────────────┘
         │ 없음
         ▼
┌──────────────────┐   있음                ┌────────────────────┐
│  내장 스냅샷      │────────────────────▶│ origin: "snapshot"   │
│  data/snapshots/ │                      └────────────────────┘
└────────┬─────────┘
         │ 없음
         ▼
   SourceUnavailable  ->  MCP ToolError (이유를 그대로 모델에 전달)
```

| 데이터 | 캐시 키 | TTL | 스냅샷 |
|---|---|---|---|
| 급상승 키워드 | `trending_<GEO>` | 15분 | `trending_KR.json` (10개) |
| 뷰티 랭킹 | `catalog_beauty` | 1시간 | `beauty_hwahae.json` (20개) |
| 도서 베스트 | `catalog_books` | 1시간 | `books_yes24.json` (24개) |
| 간식 인기 | `catalog_snack` | 1시간 | `snack_oasis.json` (60개) |
| 생필품 인기 | `catalog_living` | 1시간 | `living_oasis.json` (60개) |
| 인기 전체 | `catalog_popular` | 1시간 | `popular_oasis.json` (60개) |
| 네이버 자동완성 | `suggest_<해시>` | 6시간 | 없음(캐시만) |
| Google 뉴스 검색 | `news_<해시>` | 30분 | 없음(캐시만) |

- 캐시는 `data/cache/*.json`(gitignore), 스냅샷은 `data/snapshots/*.json`(커밋)에 저장됩니다.
- 응답마다 `meta.origin`, `meta.stale`, `meta.sources[](key/name/url/origin/fetched_at/age_seconds)`,
  `meta.notice` 가 붙어 지금 데이터가 실시간인지 폴백인지 바로 알 수 있습니다.
- 자동완성·뉴스는 스냅샷이 없으므로 오프라인에서는 빈 목록과 함께 `notice`에 이유가 남습니다.
  이때도 `get_related_products`는 보유 카탈로그 매칭으로 연관 상품을 돌려줍니다.

---

## 5. 아키텍처

```
┌──────────────────────────────────┐
│  MCP 클라이언트                    │  Claude Desktop / VS Code(Copilot) / Cursor
│  (LLM + 툴 호출 UI)               │
└───────────────┬──────────────────┘
                │  JSON-RPC 2.0 over stdio
                │  initialize / tools/list / tools/call
┌───────────────▼──────────────────┐
│  src/server.py                    │  MCP SDK(MCPServer) · 툴 4종 등록 · ToolError 전달
└───────────────┬──────────────────┘
                │  함수 호출 (MCP와 분리된 순수 파이썬)
┌───────────────▼──────────────────┐        ┌───────────────────────────┐
│  src/scout.py                     │───────▶│  src/sources.py            │
│  툴 4종 오케스트레이션·상품 매칭    │        │  소스별 URL·fetcher 정의    │
│  src/angles.py                    │        └─────────────┬─────────────┘
│  콘텐츠 앵글 템플릿                │                      │
└───────────────┬──────────────────┘        ┌─────────────▼─────────────┐
                │                           │  src/http_client.py        │
                │                           │  urllib GET + 오류 정규화   │
                │                           ├───────────────────────────┤
                │                           │  src/parsers.py            │
                │                           │  RSS/JSON/HTML -> 공통 형태  │
                │                           ├───────────────────────────┤
                ▼                           │  src/cache.py              │
┌──────────────────────────────────┐        │  캐시·스냅샷 폴백 체인        │
│  data/cache/ (런타임)             │◀───────│  data/snapshots/ (커밋)     │
└──────────────────────────────────┘        └───────────────────────────┘
```

**설계 포인트**: 파서(`parsers.py`)는 순수 함수라 네트워크 없이 테스트됩니다.
소스 어댑터(`sources.py`)는 URL 조립과 fetcher만 알고, 캐시·폴백은 `cache.py` 한 곳에서 처리합니다.
MCP 계층(`server.py`)은 툴 등록과 입출력 직렬화만 담당합니다.

---

## 6. 프로젝트 구조

```
trend-product-scout-mcp/
├── src/
│   ├── server.py              # MCP stdio 서버 (툴 4종)
│   ├── scout.py               # 툴 4종 오케스트레이션·연관 상품 매칭
│   ├── angles.py              # 콘텐츠 앵글 템플릿(규칙 기반)
│   ├── sources.py             # 소스 어댑터(급상승·카탈로그·자동완성·뉴스)
│   ├── parsers.py             # RSS/JSON/HTML 파서 (순수 함수)
│   ├── cache.py               # 캐시 + 스냅샷 폴백 체인
│   ├── http_client.py         # urllib GET 헬퍼
│   └── config.py              # 환경 변수·엔드포인트 설정
├── scripts/
│   └── refresh_snapshots.py   # 실시간 조회 후 data/snapshots 갱신
├── data/
│   └── snapshots/             # 오프라인 폴백 스냅샷 6종 (커밋)
├── docs/
│   ├── sample_responses.json  # 툴 4종 응답 전문(오프라인 실행 결과)
│   └── portfolio_summary.md   # 이력서·면접용 요약
├── tests/
│   ├── test_mcp.py            # stdio JSON-RPC 프로토콜·툴 테스트 19개
│   ├── test_sources.py        # 파서 6 + 목 서버 폴백 체인·앵글 5개 = 11개
│   ├── test_sdk_client.py     # 공식 MCP SDK 클라이언트 상호운용 1개
│   └── fixtures/              # 파서 테스트용 실제 응답 조각 6종
├── .vscode/mcp.json           # VS Code용 MCP 설정 예시
├── claude_desktop_config.example.json       # Windows 네이티브 예시
├── claude_desktop_config.wsl.example.json   # WSL2 예시
├── cursor_mcp.example.json    # Cursor 예시
├── requirements.txt           # mcp (그 외 의존성 없음)
├── .gitignore
└── README.md
```

---

## 7. 설치와 클라이언트 연결

```bash
cd trend-product-scout-mcp
python -m venv .venv
# Linux / macOS
.venv/bin/pip install -r requirements.txt
# Windows
.venv\Scripts\pip install -r requirements.txt
```

`mcp>=2.0,<3` 하나만 설치하면 됩니다.

**Claude Desktop (Windows)**: `claude_desktop_config.example.json` 내용을
`%APPDATA%\Claude\claude_desktop_config.json` 의 `mcpServers`에 맞춰 붙입니다.
**WSL2**: `claude_desktop_config.wsl.example.json` 처럼 `wsl.exe -e <python 경로> <server.py 경로>`.
**VS Code**: `.vscode/mcp.json` 이 이미 들어 있습니다(워크스페이스 루트 기준 경로).
**Cursor**: `cursor_mcp.example.json` 참고.

경로만 본인 환경에 맞게 바꾸면 되고, 추가 환경 변수는 없어도 됩니다.

---

## 8. 실행 옵션과 환경 변수

```bash
python src/server.py --check     # 연결 전 자가 점검: 오프라인 여부·스냅샷 개수·툴 목록
python src/server.py --version   # 버전 출력
python src/server.py             # MCP stdio 서버 (클라이언트가 실행)
```

| 환경 변수 | 기본값 | 설명 |
|---|---|---|
| `SCOUT_OFFLINE` | 없음 | `1`이면 네트워크를 타지 않고 캐시·스냅샷만 사용 |
| `SCOUT_CACHE_DIR` | `data/cache` | 런타임 캐시 폴더 |
| `SCOUT_SNAPSHOT_DIR` | `data/snapshots` | 폴백 스냅샷 폴더 |
| `SCOUT_TIMEOUT` | `6` | HTTP 타임아웃(초, 1~30) |
| `SCOUT_TTL_TRENDING` | `900` | 급상승 캐시 TTL(초) |
| `SCOUT_TTL_CATALOG` | `3600` | 카탈로그 캐시 TTL(초) |
| `SCOUT_TTL_SUGGEST` | `21600` | 자동완성 캐시 TTL(초) |
| `SCOUT_TTL_NEWS` | `1800` | 뉴스 캐시 TTL(초) |
| `SCOUT_URL_TRENDING` | Google Trends RSS | 소스 URL 교체(테스트용, `{geo}` 치환) |
| `SCOUT_URL_NAVER_AC` | 네이버 자동완성 | 소스 URL 교체(테스트용) |
| `SCOUT_URL_GNEWS_SEARCH` | Google 뉴스 검색 RSS | 소스 URL 교체(테스트용) |
| `SCOUT_URL_HWAHAE` | 화해 랭킹 | 소스 URL 교체(테스트용) |
| `SCOUT_URL_YES24` | YES24 베스트셀러 | 소스 URL 교체(테스트용) |
| `SCOUT_URL_OASIS` | 오아시스 상품 목록 | 소스 URL 교체(테스트용) |

---

## 9. 스냅샷 갱신

스냅샷은 네트워크가 끊겼을 때 마지막으로 보여 줄 데이터입니다. 주기적으로 갱신해 두면 좋습니다.

```bash
python scripts/refresh_snapshots.py                  # 전체 6종 갱신
python scripts/refresh_snapshots.py --only trending_KR
python scripts/refresh_snapshots.py --list           # 대상 목록
python scripts/refresh_snapshots.py --offline-check  # 저장된 스냅샷 요약 확인
```

---

## 10. 테스트

```bash
python tests/test_mcp.py           # stdio JSON-RPC 프로토콜·툴 19개 (오프라인 스냅샷)
python tests/test_sources.py       # 파서 6 + 목 HTTP 서버 폴백 체인·앵글 5 = 11개
python tests/test_sdk_client.py    # 공식 MCP SDK 클라이언트 상호운용 1개
# 또는 한 번에
python -m unittest discover -s tests -p "test_*.py" -v
```

venv를 쓰는 경우 `python` 대신 `.venv/bin/python`(Windows는 `.venv\Scripts\python.exe`)으로 실행합니다.

검증 범위:

- **프로토콜**: `initialize` 협상(서버 이름 `trend-product-scout-mcp`), `ping`, `tools/list` 4종,
  입력 스키마, `readOnlyHint=true`·`destructiveHint=false`·`openWorldHint=true`
- **툴 동작**: 오프라인에서 `meta.origin == "snapshot"`, 카테고리 5종·한글 별칭·limit,
  상품 매칭(`match_reason`), 앵글 형식(채널별)·근거·해시태그, 긴 줄표 미포함
- **오류 처리**: 잘못된 geo, 존재하지 않는 geo(스냅샷 없음), 알 수 없는 카테고리·채널,
  필수 인자 누락, 없는 툴. 오류 뒤에도 서버가 살아 있음을 확인
- **폴백 체인(목 HTTP 서버)**: `live` → `cache`(재요청 없음) → `stale_cache`(서버 500) →
  `snapshot`(캐시 삭제) → `SCOUT_OFFLINE=1` 에서 요청 0건
- **파서**: 실제 응답 조각(6종 fixture)으로 필드·가격·할인율·평점·리뷰 수·태그 검증

---

## 11. 한계와 주의

- 공개 페이지를 읽는 **비공식 스크래퍼**입니다. 화해·YES24·오아시스마켓이 화면 구조를 바꾸면
  해당 파서를 고쳐야 하며, 그동안은 캐시·스냅샷으로 버팁니다.
- 로그인·쿠팡·올리브영·네이버 쇼핑 랭킹처럼 봇 차단(403·418)이 걸린 곳은 쓰지 않았습니다.
- 오아시스마켓 카테고리 정렬은 판매자 지정 `priority` 순이라 "실시간 판매량 1위"와는 다를 수 있습니다.
- 로컬 개인용으로 적은 횟수의 요청만 보냅니다. 대량 수집·배포용으로 쓰지 마세요.
- 네이버 자동완성·Google 뉴스 검색은 오프라인 폴백 스냅샷이 없어, 오프라인에서는 빈 목록과
  안내 문구(`meta.notice`)로 대체됩니다.

---

## 12. 이력서·포트폴리오 한 줄 요약

> API 키 없이 공개 RSS·공개 페이지·자동완성만으로 실시간 급상승 키워드, 카테고리별 인기 상품,
> 연관 상품을 조회하고 콘텐츠 앵글까지 제안하는 로컬 MCP 서버(툴 4종). 캐시·스냅샷 3중 폴백과
> 오프라인 모드, stdio JSON-RPC·SDK 클라이언트·목 서버 기반 테스트 31개를 포함해 0원으로 운영.

자세한 면접용 설명은 [`docs/portfolio_summary.md`](docs/portfolio_summary.md)에 있습니다.
