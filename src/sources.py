#!/usr/bin/env python3
"""공개 소스 어댑터.

각 소스는 (1) URL·파라미터 조립, (2) HTTP GET, (3) 파서 호출만 담당하고
캐시·폴백은 cache.get_or_fetch 에 맡긴다. API 키는 쓰지 않는다.
"""

from __future__ import annotations

import urllib.parse

import cache
import config
import http_client
import parsers

# --- 소스 메타 -----------------------------------------------------------------

TRENDING_NAME = "Google Trends 일간 급상승 (RSS)"

CATEGORIES: dict[str, dict] = {
    "beauty": {
        "label": "뷰티",
        "aliases": ["뷰티", "화장품", "beauty", "cosmetics"],
        "source_name": "화해 실시간 뷰티 랭킹",
        "snapshot_key": "beauty_hwahae",
        "url": lambda: config.endpoint("hwahae"),
        "fetcher": lambda: parsers.parse_hwahae_rankings(http_client.fetch_text(config.endpoint("hwahae"))),
    },
    "books": {
        "label": "도서",
        "aliases": ["도서", "책", "books", "book"],
        "source_name": "YES24 베스트셀러",
        "snapshot_key": "books_yes24",
        "url": lambda: config.endpoint("yes24"),
        "fetcher": lambda: parsers.parse_yes24_bestsellers(http_client.fetch_text(config.endpoint("yes24"))),
    },
    "snack": {
        "label": "간식",
        "aliases": ["간식", "식품", "먹거리", "snack", "food", "grocery"],
        "source_name": "오아시스마켓 간식 카테고리 인기순",
        "snapshot_key": "snack_oasis",
        "category_id": "119",
        "url": lambda: _oasis_url("119"),
        "fetcher": lambda: _fetch_oasis("119", "간식"),
    },
    "living": {
        "label": "생필품",
        "aliases": ["생필품", "생활용품", "주방", "living", "household"],
        "source_name": "오아시스마켓 생활/주방 카테고리 인기순",
        "snapshot_key": "living_oasis",
        "category_id": "218",
        "url": lambda: _oasis_url("218"),
        "fetcher": lambda: _fetch_oasis("218", "생필품"),
    },
    "popular": {
        "label": "인기",
        "aliases": ["인기", "인기상품", "popular"],
        "source_name": "오아시스마켓 인기 카테고리",
        "snapshot_key": "popular_oasis",
        "category_id": "111",
        "url": lambda: _oasis_url("111"),
        "fetcher": lambda: _fetch_oasis("111", "인기"),
    },
}

CATEGORY_ORDER = ["beauty", "books", "snack", "living", "popular"]


# --- Google Trends -------------------------------------------------------------

def trending_url(geo: str) -> str:
    template = config.endpoint("trending")
    if "{geo}" in template:
        return template.replace("{geo}", urllib.parse.quote(geo.upper()))
    sep = "&" if "?" in template else "?"
    return f"{template}{sep}geo={urllib.parse.quote(geo.upper())}"


def fetch_trending(geo: str = "KR") -> dict:
    geo = geo.upper()
    xml_text = http_client.fetch_text(trending_url(geo))
    return parsers.parse_google_trends_rss(xml_text, geo)


def get_trending(geo: str = "KR", *, force_refresh: bool = False) -> cache.ScoutResult:
    geo = geo.upper()
    return cache.get_or_fetch(
        f"trending_{geo}",
        fetcher=lambda: fetch_trending(geo),
        source_name=TRENDING_NAME,
        source_url=trending_url(geo),
        ttl=config.ttl_seconds("trending"),
        snapshot_key=f"trending_{geo}",
        force_refresh=force_refresh,
    )


# --- 카테고리별 인기 상품 -------------------------------------------------------

def _oasis_url(category_id: str) -> str:
    base = config.endpoint("oasis")
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}categoryId={category_id}&page=1&sort=priority&direction=desc&rows=60"


def _fetch_oasis(category_id: str, label: str) -> dict:
    html_text = http_client.fetch_text(_oasis_url(category_id))
    payload = parsers.parse_oasis_products(html_text, category_id, label)
    payload["category"] = next(
        (key for key, meta in CATEGORIES.items() if meta.get("category_id") == category_id), label
    )
    return payload


def normalize_category(name: str | None) -> str:
    raw = (name or "").strip().lower()
    if not raw:
        return "beauty"
    for key in CATEGORY_ORDER:
        meta = CATEGORIES[key]
        if raw == key or raw in meta["aliases"]:
            return key
    valid = ", ".join(f"{key}({CATEGORIES[key]['label']})" for key in CATEGORY_ORDER)
    raise ValueError(f"알 수 없는 카테고리 '{name}'입니다. 사용 가능: {valid}")


def get_catalog(category: str, *, force_refresh: bool = False) -> cache.ScoutResult:
    key = normalize_category(category)
    meta = CATEGORIES[key]
    source_url = meta["url"]()
    return cache.get_or_fetch(
        f"catalog_{key}",
        fetcher=meta["fetcher"],
        source_name=meta["source_name"],
        source_url=source_url,
        ttl=config.ttl_seconds("catalog"),
        snapshot_key=meta["snapshot_key"],
        force_refresh=force_refresh,
    )


# --- 네이버 자동완성 (연관 검색어) ------------------------------------------------

def _naver_ac_url(query: str) -> str:
    params = {
        "q": query,
        "con": "1",
        "frm": "nv",
        "ans": "2",
        "r_format": "json",
        "r_enc": "UTF-8",
        "r_unicode": "0",
        "t_koreng": "1",
        "run": "2",
        "rev": "4",
        "q_enc": "UTF-8",
        "st": "100",
    }
    base = config.endpoint("naver_ac")
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}{urllib.parse.urlencode(params)}"


def fetch_naver_suggest(keyword: str) -> dict:
    variants = [keyword]
    trimmed = keyword.strip()
    if not trimmed.endswith("추천") and len(trimmed) <= 20:
        variants.append(f"{trimmed} 추천")
    suggestions: list[str] = []
    queries: list[str] = []
    last_error: Exception | None = None
    for query in variants:
        try:
            text = http_client.fetch_text(_naver_ac_url(query))
            parsed = parsers.parse_naver_autocomplete(text, keyword)
            queries.append(query)
            for item in parsed:
                if item not in suggestions:
                    suggestions.append(item)
        except Exception as exc:  # noqa: BLE001 - 한 변형이 실패해도 나머지를 쓴다
            last_error = exc
    if not queries and last_error is not None:
        raise last_error
    return {"keyword": keyword, "queries": queries, "suggestions": suggestions[:20]}


def get_naver_suggest(keyword: str, *, force_refresh: bool = False) -> cache.ScoutResult:
    key_text = f"naver_suggest_{keyword.strip()}"
    return cache.get_or_fetch(
        f"suggest_{config.stable_hash(key_text, 10)}",
        fetcher=lambda: fetch_naver_suggest(keyword),
        source_name="네이버 검색 자동완성",
        source_url=_naver_ac_url(keyword),
        ttl=config.ttl_seconds("suggest"),
        snapshot_key=f"suggest_{config.stable_hash(key_text, 10)}",
        force_refresh=force_refresh,
    )


# --- Google 뉴스 검색 (콘텐츠 맥락) ----------------------------------------------

def _gnews_url(keyword: str) -> str:
    base = config.endpoint("gnews_search")
    params = {"q": keyword, "hl": "ko", "gl": "KR", "ceid": "KR:ko"}
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}{urllib.parse.urlencode(params)}"


def fetch_news(keyword: str, limit: int = 5) -> dict:
    xml_text = http_client.fetch_text(_gnews_url(keyword))
    payload = parsers.parse_google_news_rss(xml_text, keyword, limit=limit)
    if not payload["items"]:
        raise parsers.ParseError("Google 뉴스 검색 결과가 비어 있습니다.")
    return payload


def get_news(keyword: str, limit: int = 5, *, force_refresh: bool = False) -> cache.ScoutResult:
    key_text = f"gnews_{keyword.strip()}_{limit}"
    return cache.get_or_fetch(
        f"news_{config.stable_hash(key_text, 10)}",
        fetcher=lambda: fetch_news(keyword, limit=limit),
        source_name="Google 뉴스 검색 RSS",
        source_url=_gnews_url(keyword),
        ttl=config.ttl_seconds("news"),
        snapshot_key=f"news_{config.stable_hash(key_text, 10)}",
        force_refresh=force_refresh,
    )


# --- 스냅샷 갱신용 목록 ----------------------------------------------------------

def snapshot_jobs() -> list[dict]:
    """scripts/refresh_snapshots.py 가 순회하는 스냅샷 정의."""
    jobs = [{
        "key": "trending_KR",
        "source_name": TRENDING_NAME,
        "source_url": trending_url("KR"),
        "fetcher": lambda: fetch_trending("KR"),
    }]
    for key in CATEGORY_ORDER:
        meta = CATEGORIES[key]
        jobs.append({
            "key": meta["snapshot_key"],
            "source_name": meta["source_name"],
            "source_url": meta["url"](),
            "fetcher": meta["fetcher"],
        })
    return jobs
