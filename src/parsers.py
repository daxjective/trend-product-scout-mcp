#!/usr/bin/env python3
"""공개 소스 응답을 서비스 공통 형태로 바꾸는 순수 파서 모음.

- Google Trends 일간 급상승 RSS (XML)
- 네이버 검색 자동완성 (JSON)
- Google 뉴스 검색 RSS (XML)
- 화해 실시간 뷰티 랭킹 (HTML 안의 __NEXT_DATA__ JSON)
- YES24 베스트셀러 (HTML)
- 오아시스마켓 카테고리 상품 목록 (HTML)

모든 파서는 네트워크를 타지 않으며, 입력이 비었거나 형식이 다르면 ParseError 를
던진다. 상위(scout)는 이 오류를 잡아 캐시·스냅샷 폴백으로 넘어간다.
"""

from __future__ import annotations

import html as html_lib
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

KST = timezone(timedelta(hours=9))
TRENDS_NS = "https://trends.google.com/trending/rss"

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


class ParseError(ValueError):
    """응답 형식이 예상과 다를 때."""


def _clean(text: str | None) -> str:
    if not text:
        return ""
    value = _TAG_RE.sub(" ", text)
    value = html_lib.unescape(value)
    return _WS_RE.sub(" ", value).strip()


def _to_int(text: str | None) -> int | None:
    if not text:
        return None
    digits = re.sub(r"[^\d]", "", text)
    return int(digits) if digits else None


def _to_float(text: str | None) -> float | None:
    if not text:
        return None
    try:
        return float(re.sub(r"[^\d.]", "", text))
    except ValueError:
        return None


def _iso_kst(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST).replace(microsecond=0).isoformat()


def _parse_rss_date(raw: str | None) -> str | None:
    if not raw:
        return None
    try:
        return _iso_kst(parsedate_to_datetime(raw.strip()))
    except (TypeError, ValueError):
        return None


# --- Google Trends RSS ---------------------------------------------------------

def parse_google_trends_rss(xml_text: str, geo: str) -> dict:
    if not xml_text or "<rss" not in xml_text:
        raise ParseError("Google Trends RSS 응답이 아닙니다.")
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ParseError(f"Google Trends RSS XML 파싱 실패: {exc}") from exc
    channel = root.find("channel")
    if channel is None:
        raise ParseError("Google Trends RSS에 channel이 없습니다.")

    items = []
    ht = f"{{{TRENDS_NS}}}"
    for index, item in enumerate(channel.findall("item"), start=1):
        keyword = _clean(item.findtext("title"))
        if not keyword:
            continue
        news = []
        for node in item.findall(f"{ht}news_item"):
            title = _clean(node.findtext(f"{ht}news_item_title"))
            url = (node.findtext(f"{ht}news_item_url") or "").strip()
            if title or url:
                news.append({
                    "title": title,
                    "source": _clean(node.findtext(f"{ht}news_item_source")) or None,
                    "url": url or None,
                })
        items.append({
            "rank": index,
            "keyword": keyword,
            "approx_traffic": _clean(item.findtext(f"{ht}approx_traffic")) or None,
            "published_at": _parse_rss_date(item.findtext("pubDate")),
            "news": news,
        })
    if not items:
        raise ParseError("Google Trends RSS에 급상승 항목이 없습니다.")

    return {
        "geo": geo.upper(),
        "feed_title": _clean(channel.findtext("title")) or "Daily Search Trends",
        "updated_at": items[0]["published_at"],
        "keywords": items,
    }


# --- 네이버 자동완성 -----------------------------------------------------------

def parse_naver_autocomplete(json_text: str, keyword: str) -> list[str]:
    try:
        data = json.loads(json_text)
    except json.JSONDecodeError as exc:
        raise ParseError(f"네이버 자동완성 JSON 파싱 실패: {exc}") from exc
    blocks = data.get("items") or []
    suggestions: list[str] = []
    seed = keyword.strip().lower()
    for block in blocks:
        for entry in block or []:
            if not entry:
                continue
            value = str(entry[0]).strip()
            if value and value.lower() != seed and value not in suggestions:
                suggestions.append(value)
    return suggestions


# --- Google 뉴스 RSS -----------------------------------------------------------

def parse_google_news_rss(xml_text: str, keyword: str, limit: int = 5) -> dict:
    if not xml_text or "<rss" not in xml_text:
        raise ParseError("Google 뉴스 RSS 응답이 아닙니다.")
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ParseError(f"Google 뉴스 RSS XML 파싱 실패: {exc}") from exc
    channel = root.find("channel")
    if channel is None:
        raise ParseError("Google 뉴스 RSS에 channel이 없습니다.")
    items = []
    for item in channel.findall("item"):
        title = _clean(item.findtext("title"))
        link = (item.findtext("link") or "").strip()
        if not title:
            continue
        source_node = item.find("source")
        items.append({
            "title": title,
            "source": _clean(source_node.text if source_node is not None else "") or None,
            "url": link or None,
            "published_at": _parse_rss_date(item.findtext("pubDate")),
        })
        if len(items) >= limit:
            break
    return {"keyword": keyword, "items": items}


# --- 화해 실시간 랭킹 ----------------------------------------------------------

_HWAHAE_NEXT_RE = re.compile(
    r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S
)


def _hwahae_iso(raw: str | None) -> str | None:
    if not raw:
        return None
    text = raw.strip().replace(" ", "T")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return raw
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.isoformat()


def parse_hwahae_rankings(html_text: str, limit: int | None = None) -> dict:
    match = _HWAHAE_NEXT_RE.search(html_text)
    if not match:
        raise ParseError("화해 페이지에서 __NEXT_DATA__를 찾지 못했습니다.")
    try:
        page = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise ParseError(f"화해 __NEXT_DATA__ 파싱 실패: {exc}") from exc

    page_props = page.get("props", {}).get("pageProps", {})
    ranking = page_props.get("rankingProducts") or {}
    body = ranking.get("data") if isinstance(ranking, dict) else None
    details = (body or {}).get("details") if isinstance(body, dict) else None
    if not details:
        raise ParseError("화해 랭킹 상품 목록이 비어 있습니다.")

    products = []
    for index, detail in enumerate(details, start=1):
        product = detail.get("product") or {}
        goods = detail.get("goods") or {}
        brand = detail.get("brand") or {}
        name = (product.get("name") or goods.get("name") or "").strip()
        if not name:
            continue
        topics = []
        for topic in product.get("product_topics") or []:
            label = ((topic or {}).get("review_topic") or {}).get("name")
            if label and label not in topics:
                topics.append(label)
        price = goods.get("price") if goods.get("price") is not None else product.get("price")
        products.append({
            "rank": index,
            "name": name,
            "brand": (brand.get("name") or "").strip() or None,
            "price": int(price) if isinstance(price, (int, float)) else None,
            "original_price": None,
            "discount_rate": goods.get("discount_rate"),
            "rating": product.get("review_rating"),
            "review_count": product.get("review_count"),
            "tags": topics[:5],
            "url": f"https://www.hwahae.co.kr/products/{product.get('id')}" if product.get("id") else None,
            "rank_delta": detail.get("rank_delta"),
            "is_new": bool(detail.get("is_rank_new")),
            "description": (goods.get("name") or None),
        })
        if limit and len(products) >= limit:
            break

    meta = body.get("meta") or {}
    return {
        "category": "beauty",
        "label": "뷰티",
        "rating_scale": 5.0,
        "updated_at": _hwahae_iso(meta.get("last_updated_at")),
        "updated_text": meta.get("last_updated_at_description"),
        "products": products,
    }


# --- YES24 베스트셀러 ----------------------------------------------------------

_YES24_ITEM_RE = re.compile(
    r'<a class="gd_name"\s+href="([^"]+)"[^>]*>(.*?)</a>', re.S
)


def parse_yes24_bestsellers(html_text: str, limit: int | None = None) -> dict:
    matches = list(_YES24_ITEM_RE.finditer(html_text))
    if not matches:
        raise ParseError("YES24 페이지에서 베스트셀러 항목을 찾지 못했습니다.")

    products = []
    for index, match in enumerate(matches):
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else min(len(html_text), start + 20000)
        chunk = html_text[start:end]
        title = _clean(match.group(2))
        if not title:
            continue
        href = match.group(1).strip()
        url = href if href.startswith("http") else f"https://www.yes24.com{href}"

        subtitle_m = re.search(r'<span class="gd_nameE">(.*?)</span>', chunk, re.S)
        author_m = re.search(r'<span class="[^"]*info_auth[^"]*"[^>]*>(.*?)</span>', chunk, re.S)
        pub_m = re.search(r'<span class="[^"]*info_pub"[^>]*>(.*?)</span>', chunk, re.S)
        discount_m = re.search(r'class="txt_sale"[^>]*>(.*?)</span>', chunk, re.S)
        sale_m = re.search(r'class="txt_num"[^>]*>\s*<em class="yes_b">(.*?)</em>', chunk, re.S)
        list_m = re.search(r'class="txt_num dash"[^>]*>.*?<em class="yes_m">(.*?)</em>', chunk, re.S)
        rating_m = re.search(r'rating_grade.*?<em class="yes_b">([\d.]+)</em>', chunk, re.S)
        reviews_m = re.search(r'rating_rvCount.*?txC_blue">([\d,]+)<', chunk, re.S)
        kind_m = re.search(r'<span class="gd_res">\[(.*?)\]</span>', chunk, re.S)

        author = _clean(author_m.group(1)) if author_m else ""
        author = re.sub(r"\s*(저|지음|엮음|감수)$", "", author).strip() or None
        discount_rate = _to_float(discount_m.group(1)) if discount_m else None
        if discount_rate is not None:
            discount_rate = int(discount_rate)

        products.append({
            "rank": len(products) + 1,
            "name": title,
            "brand": _clean(pub_m.group(1)) if pub_m else None,
            "author": author,
            "subtitle": _clean(subtitle_m.group(1)) if subtitle_m else None,
            "price": _to_int(sale_m.group(1)) if sale_m else None,
            "original_price": _to_int(list_m.group(1)) if list_m else None,
            "discount_rate": discount_rate,
            "rating": _to_float(rating_m.group(1)) if rating_m else None,
            "review_count": _to_int(reviews_m.group(1)) if reviews_m else None,
            "tags": [t for t in [_clean(kind_m.group(1)) if kind_m else None] if t],
            "url": url,
            "description": _clean(subtitle_m.group(1)) if subtitle_m else None,
        })
        if limit and len(products) >= limit:
            break

    if not products:
        raise ParseError("YES24 베스트셀러 항목을 해석하지 못했습니다.")
    return {
        "category": "books",
        "label": "도서",
        "rating_scale": 10.0,
        "updated_at": None,
        "products": products,
    }


# --- 오아시스마켓 카테고리 상품 -------------------------------------------------

_OASIS_ITEM_RE = re.compile(
    r'<li class="swiper-slide pListItem[^"]*"[^>]*data-productid="(\d+)"', re.S
)


def parse_oasis_products(html_text: str, category_id: str, label: str,
                         limit: int | None = None) -> dict:
    matches = list(_OASIS_ITEM_RE.finditer(html_text))
    if not matches:
        raise ParseError(f"오아시스 카테고리({category_id})에서 상품 항목을 찾지 못했습니다.")

    products = []
    for index, match in enumerate(matches):
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(html_text)
        chunk = html_text[start:end]

        name_m = re.search(
            r'<a href="(/product/detail/[^"]+)"[^>]*class="listTit"[^>]*>(.*?)</a>',
            chunk, re.S,
        )
        if not name_m:
            continue
        name = _clean(name_m.group(2))
        if not name:
            continue
        href = name_m.group(1).strip()

        discount_m = re.search(r'class="price_discountRate[^"]*"[^>]*>\s*(\d+)%', chunk)
        price_m = re.search(r'class="price_discount"[^>]*>\s*<b>([\d,]+)</b>', chunk)
        original_m = re.search(r'class="price_original[^"]*"[^>]*>\s*<b>([\d,]+)</b>', chunk)
        rating_m = re.search(r'class="info_reviewLike[^"]*"[^>]*>(.*?)</a>', chunk, re.S)
        reviews_m = re.search(r'class="info_reviewNumber"[^>]*>\s*([\d,]+)', chunk)
        desc_m = re.search(r'class="info_subscriptT">(.*?)</div>', chunk, re.S)
        desc2_m = re.search(r'class="info_subscript">(.*?)</div>', chunk, re.S)
        tags = [_clean(t) for t in re.findall(r'class="badge_keyword[^"]*"[^>]*>([^<]+)</span>', chunk)]
        tags = [t for t in dict.fromkeys(tags) if t and t != "상세참고"]

        price = _to_int(price_m.group(1)) if price_m else None
        original = _to_int(original_m.group(1)) if original_m else None
        rating = None
        if rating_m:
            rating_m2 = re.search(r"(\d+(?:\.\d+)?)", _clean(rating_m.group(1)))
            rating = _to_float(rating_m2.group(1)) if rating_m2 else None

        description = _clean(desc_m.group(1)) if desc_m else None
        if not description and desc2_m:
            description = _clean(desc2_m.group(1)) or None

        products.append({
            "rank": len(products) + 1,
            "name": name,
            "brand": None,
            "price": price,
            "original_price": original,
            "discount_rate": int(discount_m.group(1)) if discount_m else None,
            "rating": rating,
            "review_count": _to_int(reviews_m.group(1)) if reviews_m else None,
            "tags": tags,
            "url": f"https://www.oasis.co.kr{href}",
            "description": description,
        })
        if limit and len(products) >= limit:
            break

    if not products:
        raise ParseError(f"오아시스 카테고리({category_id}) 상품을 해석하지 못했습니다.")
    return {
        "category": label,
        "label": label,
        "category_id": category_id,
        "rating_scale": 5.0,
        "updated_at": None,
        "products": products,
    }
