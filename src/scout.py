#!/usr/bin/env python3
"""스카우트 4개 툴의 실제 로직 (MCP 계층과 분리된 순수 파이썬).

  1) get_trending_keywords   실시간·일간 급상승 키워드
  2) get_popular_products    카테고리별 인기 상품
  3) get_related_products    키워드 기반 연관 검색어·연관 상품·뉴스
  4) suggest_content_angles  스레드·콘텐츠 소재 앵글 제안
"""

from __future__ import annotations

import re
import urllib.parse

import angles as angle_rules
import cache
import config
import sources

_PARTICLE_RE = re.compile(r"(에서는|으로는|으로|에서|에게|까지|부터|보다|처럼|하고|이란|은|는|이|가|을|를|의|에|와|과|도|로|만)$")
_SPLIT_RE = re.compile(r"[\s,./·|+()\[\]{}'\"]+")


# --- 공통 ----------------------------------------------------------------------

def _now() -> str:
    return cache.now_iso()


def _tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for raw in _SPLIT_RE.split((text or "").strip().lower()):
        token = raw.strip()
        if not token:
            continue
        stripped = _PARTICLE_RE.sub("", token) or token
        for candidate in (token, stripped):
            if len(candidate) >= 2 and candidate not in tokens:
                tokens.append(candidate)
    return tokens


def _aggregate_meta(sources_meta: list[dict], notices: list[str] | None = None) -> dict:
    origins = {item.get("origin") for item in sources_meta if item}
    if not sources_meta:
        origin = "none"
    elif len(origins) == 1:
        origin = next(iter(origins))
    else:
        origin = "mixed"
    notes = [item.get("note") for item in sources_meta if item.get("note")]
    for notice in notices or []:
        if notice and notice not in notes:
            notes.append(notice)
    return {
        "origin": origin,
        "offline": config.offline(),
        "stale": any(bool(item.get("stale")) for item in sources_meta),
        "sources": sources_meta,
        "notice": " / ".join(notes) if notes else None,
    }


def _result_meta(result: cache.ScoutResult) -> dict:
    return result.meta()


# --- 1) 급상승 키워드 ----------------------------------------------------------

def get_trending_keywords(geo: str = "KR", limit: int = 10, include_news: bool = True,
                          *, force_refresh: bool = False) -> dict:
    geo_code = (geo or "KR").strip().upper()
    if not re.fullmatch(r"[A-Z]{2}", geo_code):
        raise ValueError("geo는 KR, US, JP 처럼 2자리 국가 코드여야 합니다.")
    limit = max(1, min(int(limit), 25))

    result = sources.get_trending(geo_code, force_refresh=force_refresh)
    payload = result.payload
    raw_items = payload.get("keywords", [])[:limit]
    keywords = []
    for item in raw_items:
        entry = {
            "rank": item.get("rank"),
            "keyword": item.get("keyword"),
            "approx_traffic": item.get("approx_traffic"),
            "published_at": item.get("published_at"),
            "news_count": len(item.get("news") or []),
        }
        if include_news:
            entry["news"] = item.get("news") or []
        keywords.append(entry)

    return {
        "tool": "get_trending_keywords",
        "generated_at": _now(),
        "geo": geo_code,
        "feed_title": payload.get("feed_title"),
        "updated_at": payload.get("updated_at"),
        "limit": limit,
        "keywords": keywords,
        "meta": _aggregate_meta([_result_meta(result)]),
    }


# --- 2) 카테고리별 인기 상품 ----------------------------------------------------

def get_popular_products(category: str = "beauty", limit: int = 10, *,
                         force_refresh: bool = False) -> dict:
    key = sources.normalize_category(category)
    limit = max(1, min(int(limit), 50))
    result = sources.get_catalog(key, force_refresh=force_refresh)
    payload = result.payload
    products = payload.get("products", [])[:limit]
    meta = sources.CATEGORIES[key]

    return {
        "tool": "get_popular_products",
        "generated_at": _now(),
        "category": key,
        "category_label": meta["label"],
        "rating_scale": payload.get("rating_scale"),
        "updated_at": payload.get("updated_at"),
        "available_categories": [
            {"key": c, "label": sources.CATEGORIES[c]["label"]}
            for c in sources.CATEGORY_ORDER
        ],
        "limit": limit,
        "products": products,
        "meta": _aggregate_meta([_result_meta(result)]),
    }


# --- 3) 연관 검색어·연관 상품 ---------------------------------------------------

def _match_products(
    keyword: str,
    related_terms: list[str],
    category_key: str | None,
    limit: int,
) -> tuple[list[dict], list[dict], list[str]]:
    """카탈로그에서 키워드·연관 검색어가 걸리는 상품을 찾는다."""
    q = keyword.strip().lower()
    tokens = _tokenize(keyword)
    related_lower = [term.strip().lower() for term in related_terms if term.strip()]

    keys = [category_key] if category_key else list(sources.CATEGORY_ORDER)
    matched: list[dict] = []
    metas: list[dict] = []
    notices: list[str] = []
    seen: set[tuple[str, str]] = set()

    for key in keys:
        try:
            result = sources.get_catalog(key)
        except cache.SourceUnavailable as exc:
            notices.append(f"{sources.CATEGORIES[key]['label']} 카탈로그를 불러오지 못했습니다. ({exc})")
            continue
        metas.append(_result_meta(result))
        label = sources.CATEGORIES[key]["label"]
        for product in result.payload.get("products", []):
            name = str(product.get("name") or "")
            name_l = name.lower()
            brand_l = str(product.get("brand") or "").lower()
            tags_l = " ".join(str(t) for t in (product.get("tags") or [])).lower()
            desc_l = str(product.get("description") or "").lower()

            score = 0
            reasons: list[str] = []
            if q and q in name_l:
                score += 10
                reasons.append(f"이름에 '{keyword.strip()}' 포함")
            else:
                hits = [t for t in tokens if t in name_l]
                if hits:
                    score += 5 * len(hits)
                    reasons.append("이름에 '" + ", ".join(hits) + "' 포함")
            if q and (q in tags_l or q in brand_l or q in desc_l):
                score += 4
                where = "태그" if q in tags_l else ("브랜드" if q in brand_l else "설명")
                reasons.append(f"{where}에 '{keyword.strip()}' 포함")
            for term in related_lower:
                if term in name_l or term in tags_l or term in brand_l:
                    score += 3
                    reasons.append(f"연관 검색어 '{term}' 일치")
                    break
            if score <= 0:
                continue
            dedupe_key = (key, str(product.get("url") or name))
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            entry = dict(product)
            entry["category"] = key
            entry["category_label"] = label
            entry["match_score"] = score
            entry["match_reason"] = ", ".join(reasons)
            matched.append(entry)
            if len(matched) >= limit * 4:
                break

    order = {key: i for i, key in enumerate(sources.CATEGORY_ORDER)}
    matched.sort(key=lambda p: (-p["match_score"], order.get(p["category"], 99), p.get("rank") or 99))
    return matched[:limit], metas, notices


def _search_links(keyword: str) -> dict:
    q = urllib.parse.quote(keyword)
    return {
        "naver_search": f"https://search.naver.com/search.naver?query={q}",
        "naver_shopping": f"https://search.shopping.naver.com/search/all?query={q}",
        "google_trends": f"https://trends.google.com/trends/explore?q={q}&geo=KR",
        "hwahae_search": f"https://www.hwahae.co.kr/search?q={q}",
    }


def _collect_related(
    keyword: str,
    *,
    category: str = "auto",
    limit: int = 10,
    include_news: bool = True,
    force_refresh: bool = False,
) -> dict:
    keyword = (keyword or "").strip()
    if not keyword:
        raise ValueError("keyword는 비어 있을 수 없습니다.")

    category_key: str | None
    if (category or "auto").strip().lower() == "auto":
        category_key = None
    else:
        category_key = sources.normalize_category(category)

    metas: list[dict] = []
    notices: list[str] = []

    # 3-1) 연관 검색어 (네이버 자동완성)
    related_keywords: list[str] = []
    try:
        result = sources.get_naver_suggest(keyword, force_refresh=force_refresh)
        related_keywords = [k for k in result.payload.get("suggestions", []) if k != keyword][:15]
        metas.append(_result_meta(result))
    except cache.SourceUnavailable as exc:
        notices.append(f"연관 검색어를 불러오지 못했습니다. ({exc})")

    # 3-2) 연관 상품 (보유 카탈로그 매칭)
    related_products, catalog_metas, catalog_notices = _match_products(
        keyword, related_keywords, category_key, limit
    )
    metas.extend(catalog_metas)
    notices.extend(catalog_notices)

    # 3-3) 관련 뉴스 (Google 뉴스 검색 RSS)
    related_news: list[dict] = []
    if include_news:
        try:
            news_result = sources.get_news(keyword, limit=5, force_refresh=force_refresh)
            related_news = news_result.payload.get("items", [])[:5]
            metas.append(_result_meta(news_result))
        except cache.SourceUnavailable as exc:
            notices.append(f"관련 뉴스를 불러오지 못했습니다. ({exc})")

    return {
        "keyword": keyword,
        "category": category_key or "auto",
        "related_keywords": related_keywords,
        "related_products": related_products,
        "related_news": related_news,
        "search_links": _search_links(keyword),
        "meta": _aggregate_meta(metas, notices),
    }


def get_related_products(keyword: str, category: str = "auto", limit: int = 10,
                         include_news: bool = True, *, force_refresh: bool = False) -> dict:
    limit = max(1, min(int(limit), 30))
    collected = _collect_related(
        keyword, category=category, limit=limit, include_news=include_news,
        force_refresh=force_refresh,
    )
    return {
        "tool": "get_related_products",
        "generated_at": _now(),
        **collected,
    }


# --- 4) 콘텐츠 앵글 제안 --------------------------------------------------------

def suggest_content_angles(keyword: str = "", channel: str = "auto", limit: int = 5,
                           geo: str = "KR", *, force_refresh: bool = False) -> dict:
    channel_label = angle_rules.normalize_channel(channel)
    limit = max(1, min(int(limit), 10))
    keyword = (keyword or "").strip()
    geo_code = (geo or "KR").strip().upper()
    if not re.fullmatch(r"[A-Z]{2}", geo_code):
        raise ValueError("geo는 KR, US, JP 처럼 2자리 국가 코드여야 합니다.")

    if not keyword:
        result = sources.get_trending(geo_code, force_refresh=force_refresh)
        trends = result.payload.get("keywords", [])[:max(limit, 3)]
        angles = angle_rules.trending_angles(
            trends, geo=geo_code, channel_label=channel_label, limit=limit
        )
        return {
            "tool": "suggest_content_angles",
            "generated_at": _now(),
            "mode": "trending",
            "keyword": None,
            "geo": geo_code,
            "channel": channel_label,
            "angles": angles,
            "seed": {
                "trending": [
                    {"rank": t.get("rank"), "keyword": t.get("keyword"),
                     "approx_traffic": t.get("approx_traffic")}
                    for t in trends
                ],
            },
            "meta": _aggregate_meta([_result_meta(result)]),
        }

    collected = _collect_related(
        keyword, category="auto", limit=6, include_news=True,
        force_refresh=force_refresh,
    )
    angles = angle_rules.keyword_angles(
        keyword,
        related_keywords=collected["related_keywords"],
        products=collected["related_products"],
        news=collected["related_news"],
        channel_label=channel_label,
        limit=limit,
    )
    return {
        "tool": "suggest_content_angles",
        "generated_at": _now(),
        "mode": "keyword",
        "keyword": keyword,
        "geo": None,
        "channel": channel_label,
        "angles": angles,
        "seed": {
            "related_keywords": collected["related_keywords"][:8],
            "related_products": [
                {"category": p["category"], "rank": p.get("rank"), "name": p.get("name")}
                for p in collected["related_products"][:5]
            ],
            "related_news": [
                {"title": n.get("title"), "source": n.get("source")}
                for n in collected["related_news"][:3]
            ],
        },
        "meta": collected["meta"],
    }
