#!/usr/bin/env python3
"""조회 결과를 스레드·릴스·블로그 소재 앵글로 바꾸는 규칙 모음.

외부 LLM 호출 없이, 실제 조회 데이터(연관 검색어·랭킹 상품·뉴스)를 근거로
결정적인 문장 템플릿을 채운다. 같은 입력이면 항상 같은 결과가 나온다.
"""

from __future__ import annotations

CHANNEL_MAP = {
    "threads": "스레드",
    "스레드": "스레드",
    "reels": "릴스",
    "릴스": "릴스",
    "blog": "블로그",
    "블로그": "블로그",
    "cardnews": "카드뉴스",
    "카드뉴스": "카드뉴스",
    "auto": "auto",
}
ROTATION = ["스레드", "릴스", "블로그", "카드뉴스", "스레드"]
VALID_CHANNELS = ", ".join(["auto", "threads", "reels", "blog", "cardnews"])


def normalize_channel(channel: str | None) -> str:
    raw = (channel or "auto").strip().lower()
    if raw not in CHANNEL_MAP:
        raise ValueError(f"알 수 없는 채널 '{channel}'입니다. 사용 가능: {VALID_CHANNELS}")
    return CHANNEL_MAP[raw]


def _format_for(channel_label: str, index: int) -> str:
    if channel_label == "auto":
        return ROTATION[index % len(ROTATION)]
    return channel_label


def _won(value) -> str | None:
    if isinstance(value, (int, float)) and value > 0:
        return f"{int(value):,}원"
    return None


def _has_batchim(text: str) -> bool:
    if not text:
        return False
    ch = text[-1]
    if "가" <= ch <= "힣":
        return (ord(ch) - 0xAC00) % 28 != 0
    return False


def _josa(text: str, pair: str) -> str:
    """'이/가', '을/를' 처럼 받침에 맞는 조사를 붙인다."""
    after, before = pair.split("/")
    return text + (after if _has_batchim(text) else before)


def _qj(word: str, pair: str) -> str:
    """따옴표로 감싼 단어 뒤에 조사를 붙인다. 예: '사업'이"""
    after, before = pair.split("/")
    josa = after if _has_batchim(word) else before
    return f"'{word}'{josa}"


def _hashtags(keyword: str, extra: list[str] | None = None, limit: int = 4) -> list[str]:
    tags = []
    base = keyword.replace(" ", "")
    if base:
        tags.append(f"#{base}")
    for item in extra or []:
        tag = "#" + str(item).replace(" ", "")
        if tag not in tags and tag != "#":
            tags.append(tag)
        if len(tags) >= limit:
            break
    return tags


def _product_line(product: dict) -> str:
    bits = [f"{product.get('rank', '?')}위", str(product.get("name", "")).strip()]
    brand = product.get("brand")
    if brand:
        bits.append(str(brand))
    price = _won(product.get("price"))
    if price:
        bits.append(price)
    discount = product.get("discount_rate")
    if isinstance(discount, (int, float)) and discount > 0:
        bits.append(f"{int(discount)}% 할인")
    rating = product.get("rating")
    reviews = product.get("review_count")
    if rating is not None and reviews is not None:
        bits.append(f"평점 {rating} · 리뷰 {int(reviews):,}건")
    return " / ".join(bits)


def keyword_angles(
    keyword: str,
    *,
    related_keywords: list[str] | None = None,
    products: list[dict] | None = None,
    news: list[dict] | None = None,
    channel_label: str = "auto",
    limit: int = 5,
) -> list[dict]:
    """키워드 + 조회 근거로 앵글 후보를 만든다."""
    kw = keyword.strip()
    related_keywords = [k for k in (related_keywords or []) if k and k != kw]
    products = list(products or [])
    news = list(news or [])

    angles: list[dict] = []

    if related_keywords:
        shown = ", ".join(related_keywords[:6])
        angles.append({
            "type": "search_terms",
            "title": f"'{kw}' 검색하다 같이 나오는 검색어 {len(related_keywords)}개",
            "hook": f"{kw} 찾다가 자동완성에 {_qj(related_keywords[0], '이/가')} 떴습니다. 여기서 소재가 나옵니다.",
            "outline": [
                "자동완성에 함께 뜬 검색어를 3개만 골라 한 줄씩 해석",
                "그중 가장 궁금한 것 하나를 내 경험과 붙이기",
                "독자에게 '당신은 어느 쪽?' 하고 질문 던지기",
            ],
            "evidence": [f"네이버 자동완성 연관 검색어: {shown}"],
            "hashtags": _hashtags(kw, related_keywords[:2]),
        })

    if products:
        top = products[0]
        price = _won(top.get("price"))
        discount = top.get("discount_rate")
        price_bits = " · ".join(b for b in [
            price,
            f"{int(discount)}% 할인" if isinstance(discount, (int, float)) and discount > 0 else None,
        ] if b)
        hook = f"랭킹 상위에 {_qj(str(top.get('name')), '이/가')} 보입니다."
        if price_bits:
            hook += f" 가격은 {price_bits}."
        outline = [
            "1위 상품의 이름·가격·리뷰 수를 한 줄로 정리",
        ]
        tags = top.get("tags") or []
        if tags:
            outline.append(f"리뷰 키워드({', '.join(tags[:3])})로 장점과 아쉬운 점 나누기")
        else:
            outline.append("상품 설명에서 장점 하나와 아쉬운 점 하나 뽑기")
        outline.append("비슷한 가격대 대안을 하나만 비교해 마무리")
        angles.append({
            "type": "ranking_pick",
            "title": f"{kw} 관련 랭킹에서 먼저 볼 상품: {top.get('name')}",
            "hook": hook,
            "outline": outline,
            "evidence": [_product_line(p) for p in products[:3]],
            "hashtags": _hashtags(kw, [str(top.get("brand"))] if top.get("brand") else []),
        })

    if news:
        lead = news[0]
        angles.append({
            "type": "news_hook",
            "title": f"오늘 뉴스가 {_qj(kw, '을/를')} 말하는 이유",
            "hook": lead.get("title") or f"오늘 '{kw}' 관련 기사가 올라왔습니다.",
            "outline": [
                "기사 제목을 한 줄로 요약",
                "기사에서 빠진 '내 경험' 또는 '내 의견' 한 줄 붙이기",
                "이 이슈가 나와 어떤 관계인지 질문으로 마무리",
            ],
            "evidence": [
                f"{item.get('source') or '언론사'} · {item.get('title')}"
                for item in news[:3]
            ],
            "hashtags": _hashtags(kw, [str(lead.get("source"))] if lead.get("source") else []),
        })

    # 체크리스트 앵글: 리뷰 태그·연관 검색어를 재료로 쓴다.
    tag_pool: list[str] = []
    for product in products:
        for tag in product.get("tags") or []:
            text = str(tag).strip()
            if text and text not in tag_pool:
                tag_pool.append(text)
    checklist_items = (tag_pool[:3] + related_keywords[:3])[:4]
    if not checklist_items:
        checklist_items = [f"{kw} 가격", f"{kw} 후기", f"{kw} 대안"]
    angles.append({
        "type": "checklist",
        "title": f"{_qj(kw, '을/를')} 고를 때 후회 없는 체크리스트 {len(checklist_items)}가지",
        "hook": f"{kw} 검색창에 치기 전에 이 {len(checklist_items)}개만 확인하세요.",
        "outline": [
            f"기준 {i + 1}. {item} 한 줄로 판단법 적기" for i, item in enumerate(checklist_items)
        ],
        "evidence": [
            f"리뷰 키워드: {', '.join(tag_pool[:5])}" if tag_pool else "연관 검색어 기준",
            f"연관 검색어: {', '.join(related_keywords[:4])}" if related_keywords else None,
        ],
        "hashtags": _hashtags(kw),
    })

    priced = [p for p in products if isinstance(p.get("price"), (int, float)) and p["price"] > 0]
    if len(priced) >= 2:
        cheap = min(priced, key=lambda p: p["price"])
        dear = max(priced, key=lambda p: p["price"])
        angles.append({
            "type": "price_guide",
            "title": f"'{kw}' 가격대별 선택 가이드",
            "hook": f"들어오는 가격이 {_won(cheap['price'])}부터 {_won(dear['price'])}까지입니다.",
            "outline": [
                f"가성비: {cheap.get('name')} ({_won(cheap['price'])})",
                f"고가: {dear.get('name')} ({_won(dear['price'])})",
                "중간 가격대에서 하나를 골라 '누구에게 맞는지' 한 줄로 정리",
            ],
            "evidence": [
                f"최저 {_won(cheap['price'])} · 최고 {_won(dear['price'])}",
                _product_line(cheap),
                _product_line(dear),
            ],
            "hashtags": _hashtags(kw, ["가격비교"]),
        })

    angles.append({
        "type": "question",
        "title": f"'{kw}' 고민하는 사람에게 던지는 질문 하나",
        "hook": f"{_josa(kw, '을/를')} 지금 검색하고 있다면, 가장 고민인 건 무엇인가요?",
        "outline": [
            "흔한 고민 2개를 먼저 대신 말해 주기",
            "내 경험에서 답을 하나만 제시",
            "댓글로 다른 사람 선택을 받아 마무리",
        ],
        "evidence": [
            f"연관 검색어 {len(related_keywords)}개" if related_keywords else None,
            f"관련 상품 {len(products)}개" if products else None,
        ],
        "hashtags": _hashtags(kw, ["질문"]),
    })

    result = []
    for index, angle in enumerate(angles[:limit]):
        angle = dict(angle)
        angle["id"] = index + 1
        angle["format"] = _format_for(channel_label, index)
        angle["evidence"] = [e for e in angle.get("evidence") or [] if e]
        result.append({
            "id": angle["id"],
            "type": angle["type"],
            "title": angle["title"],
            "hook": angle["hook"],
            "outline": angle["outline"],
            "format": angle["format"],
            "evidence": angle["evidence"],
            "hashtags": angle["hashtags"],
        })
    return result


def trending_angles(
    trends: list[dict],
    *,
    geo: str = "KR",
    channel_label: str = "auto",
    limit: int = 5,
) -> list[dict]:
    """급상승 키워드 목록만으로 만드는 앵글."""
    angles: list[dict] = []
    for trend in trends:
        keyword = trend.get("keyword")
        if not keyword:
            continue
        news = trend.get("news") or []
        traffic = trend.get("approx_traffic")
        rank = trend.get("rank")
        evidence = [f"구글 트렌드 {geo} {rank}위 급상승"]
        if traffic:
            evidence.append(f"추정 검색량 {traffic}")
        if news:
            lead = news[0]
            evidence.append(f"{lead.get('source') or '언론사'} · {lead.get('title')}")
            angles.append({
                "type": "trend_news",
                "title": f"오늘 {_qj(keyword, '이/가')} 검색 급상승한 이유",
                "hook": lead.get("title") or f"구글 트렌드 {geo}에 {_qj(keyword, '이/가')} 올랐습니다.",
                "outline": [
                    "기사 제목을 한 줄로 요약",
                    "내 경험·의견을 한 줄로 붙이기",
                    "이 이슈를 모르는 사람에게 설명하듯 마무리",
                ],
                "evidence": evidence,
                "hashtags": _hashtags(keyword, [str(lead.get("source"))] if lead.get("source") else []),
            })
        else:
            angles.append({
                "type": "trend_question",
                "title": f"지금 {_qj(keyword, '이/가')} 검색 상위에 오른 까닭",
                "hook": f"구글 트렌드 {geo} 급상승에 {_qj(keyword, '이/가')} 올랐습니다. 무슨 일일까요?",
                "outline": [
                    "검색량 숫자를 첫 줄에 쓰기",
                    "추측과 근거를 한 줄씩 적기",
                    "아는 사람에게 확인 질문 던지기",
                ],
                "evidence": evidence,
                "hashtags": _hashtags(keyword),
            })
        if len(angles) >= limit:
            break

    result = []
    for index, angle in enumerate(angles[:limit]):
        result.append({
            "id": index + 1,
            "type": angle["type"],
            "title": angle["title"],
            "hook": angle["hook"],
            "outline": angle["outline"],
            "format": _format_for(channel_label, index),
            "evidence": angle["evidence"],
            "hashtags": angle["hashtags"],
        })
    return result
