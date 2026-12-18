#!/usr/bin/env python3
"""트렌드·인기 상품 스카우트 MCP 서버 (stdio).

MCP 클라이언트(Claude Desktop / VS Code / Cursor)가 이 파일을 서브프로세스로 띄우고
stdin/stdout으로 JSON-RPC 2.0 메시지를 주고받는다. API 키·유료 서비스 없이
공개 RSS·공개 페이지·자동완성 엔드포인트만 사용한다.

제공 툴
  1. get_trending_keywords    실시간·일간 급상승 키워드 (Google Trends RSS)
  2. get_popular_products     카테고리별 인기 상품 (뷰티·도서·간식·생필품·인기)
  3. get_related_products     키워드 기반 연관 검색어·연관 상품·관련 뉴스
  4. suggest_content_angles   스레드·릴스·블로그 소재 앵글 제안

실행:
  python src/server.py            # MCP stdio 서버 (클라이언트가 실행)
  python src/server.py --check    # 연결 전 자가 점검(사람이 읽는 출력)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# 이 파일을 직접 실행(`python src/server.py`)해도 src 패키지를 찾을 수 있게 한다.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import cache  # noqa: E402
import config  # noqa: E402
import scout  # noqa: E402
import sources  # noqa: E402

SERVER_NAME = "trend-product-scout-mcp"
SERVER_VERSION = "0.1.0"

INSTRUCTIONS = """\
공개 웹(RSS·공개 랭킹 페이지·자동완성)만으로 실시간 인기 키워드와 연관 상품을 찾아
스레드·콘텐츠 소재로 연결해 주는 스카우트 서버입니다. API 키는 필요 없습니다.

- 급상승 키워드는 get_trending_keywords, 카테고리별 인기 상품은 get_popular_products 를 쓰세요.
  카테고리: beauty(뷰티), books(도서), snack(간식), living(생필품), popular(인기).
- 특정 키워드의 연관 검색어·연관 상품·관련 뉴스는 get_related_products 로 모은 뒤,
  suggest_content_angles 로 스레드·릴스·블로그 앵글 초안을 받으세요.
- 네트워크가 실패하면 최근 캐시, 그다음 내장 스냅샷으로 자동 폴백합니다.
  응답의 meta.origin(live/cache/stale_cache/snapshot)과 meta.notice 로 데이터 신선도를 확인하세요.
- 모바일 앱·쇼핑몰 로그인이 필요한 데이터는 다루지 않으며, 공개 페이지만 읽습니다.
"""

# --- MCP Python SDK 호환 계층 -------------------------------------------------
# mcp 2.x:  from mcp.server.mcpserver import MCPServer
# mcp 1.x:  from mcp.server.fastmcp import FastMCP   (2.x에서 이름이 MCPServer로 변경)
try:  # pragma: no cover - 설치된 SDK 버전에 따라 갈린다
    from mcp.server.mcpserver import MCPServer as _MCPServer  # type: ignore

    _SDK_MAJOR = 2
except ModuleNotFoundError:  # pragma: no cover
    from mcp.server.fastmcp import FastMCP as _MCPServer  # type: ignore

    _SDK_MAJOR = 1

try:  # ToolAnnotations 는 2.x에서 mcp_types 로 분리되었다.
    from mcp_types import ToolAnnotations  # type: ignore
except ModuleNotFoundError:  # pragma: no cover
    from mcp.types import ToolAnnotations  # type: ignore

# ToolError 로 던진 메시지는 그대로 모델에게 전달된다(그 밖의 예외는 프로토콜 오류로 가려짐).
try:  # pragma: no cover - SDK 버전에 따라 경로가 다르다
    from mcp.server.mcpserver.exceptions import ToolError  # type: ignore
except ModuleNotFoundError:
    from mcp.server.fastmcp.exceptions import ToolError  # type: ignore

if _SDK_MAJOR >= 2:
    server = _MCPServer(
        name=SERVER_NAME,
        version=SERVER_VERSION,
        instructions=INSTRUCTIONS,
    )
    _TOOL_EXTRA = {"structured_output": False}
else:  # pragma: no cover
    server = _MCPServer(name=SERVER_NAME, instructions=INSTRUCTIONS)
    _TOOL_EXTRA = {}

# 공개 웹을 읽기만 하는 툴이다(쓰기·결제 없음).
READ_ONLY_OPEN_WORLD = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)


def _as_json(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _tool(name: str, description: str):
    return server.tool(name=name, description=description,
                       annotations=READ_ONLY_OPEN_WORLD, **_TOOL_EXTRA)


# --- 툴 1: 급상승 키워드 -------------------------------------------------------
@_tool(
    "get_trending_keywords",
    "실시간·일간 급상승 검색어를 조회합니다(기본 geo=KR, Google Trends 일간 RSS). "
    "각 키워드의 순위·추정 검색량·발행 시각·관련 뉴스 제목/링크를 돌려줍니다. "
    "limit(1~25)으로 개수, include_news=false로 뉴스 생략이 가능합니다.",
)
def get_trending_keywords(geo: str = "KR", limit: int = 10,
                          include_news: bool = True) -> str:
    try:
        payload = scout.get_trending_keywords(geo=geo, limit=limit, include_news=include_news)
    except (ValueError, cache.SourceUnavailable) as exc:
        raise ToolError(str(exc)) from exc
    return _as_json(payload)


# --- 툴 2: 카테고리별 인기 상품 -------------------------------------------------
@_tool(
    "get_popular_products",
    "카테고리별 인기 상품 목록을 조회합니다. 카테고리: beauty(뷰티, 화해 실시간 랭킹), "
    "books(도서, YES24 베스트셀러), snack(간식, 오아시스마켓), living(생필품, 오아시스마켓), "
    "popular(오아시스마켓 인기). 순위·이름·브랜드·가격·할인율·평점·리뷰 수·태그·링크를 돌려줍니다.",
)
def get_popular_products(category: str = "beauty", limit: int = 10) -> str:
    try:
        payload = scout.get_popular_products(category=category, limit=limit)
    except (ValueError, cache.SourceUnavailable) as exc:
        raise ToolError(str(exc)) from exc
    return _as_json(payload)


# --- 툴 3: 연관 검색어·연관 상품 -------------------------------------------------
@_tool(
    "get_related_products",
    "키워드나 상품명을 넣으면 (1) 네이버 자동완성 기반 연관 검색어, (2) 보유 카탈로그"
    "(뷰티·도서·간식·생필품)에서 매칭한 연관 상품, (3) Google 뉴스 검색 RSS 기반 관련 뉴스, "
    "(4) 검색 링크를 함께 돌려줍니다. category='auto'면 전체 카테고리에서 찾습니다.",
)
def get_related_products(keyword: str, category: str = "auto", limit: int = 10,
                         include_news: bool = True) -> str:
    try:
        payload = scout.get_related_products(
            keyword=keyword, category=category, limit=limit, include_news=include_news
        )
    except (ValueError, cache.SourceUnavailable) as exc:
        raise ToolError(str(exc)) from exc
    return _as_json(payload)


# --- 툴 4: 콘텐츠 앵글 제안 ------------------------------------------------------
@_tool(
    "suggest_content_angles",
    "조회 결과를 바탕으로 스레드·릴스·블로그·카드뉴스 소재 앵글을 제안합니다. "
    "keyword를 주면 연관 검색어·연관 상품·관련 뉴스를 근거로, 비우면 오늘의 급상승 키워드로 "
    "앵글을 만듭니다. 각 앵글에는 제목·첫 문장(hook)·구성(outline)·근거(evidence)·해시태그가 있습니다. "
    "channel: auto, threads, reels, blog, cardnews.",
)
def suggest_content_angles(keyword: str = "", channel: str = "auto",
                           limit: int = 5, geo: str = "KR") -> str:
    try:
        payload = scout.suggest_content_angles(
            keyword=keyword, channel=channel, limit=limit, geo=geo
        )
    except (ValueError, cache.SourceUnavailable) as exc:
        raise ToolError(str(exc)) from exc
    return _as_json(payload)


# --- 진입점 -------------------------------------------------------------------
TOOL_NAMES = {
    "get_trending_keywords",
    "get_popular_products",
    "get_related_products",
    "suggest_content_angles",
}


def _self_check() -> int:
    """서버를 띄우기 전에 오프라인 스냅샷·SDK·툴 목록을 사람이 읽는 형태로 점검한다."""
    print(f"[check] 오프라인 모드: {config.offline()}")
    print(f"[check] 캐시 폴더: {config.cache_dir()}")
    print(f"[check] 스냅샷 폴더: {config.snapshot_dir()}")
    snap_keys = ["trending_KR", "beauty_hwahae", "books_yes24", "snack_oasis",
                 "living_oasis", "popular_oasis"]
    present = []
    for key in snap_keys:
        snap = cache.load_snapshot(key)
        if snap:
            payload = snap["payload"]
            count = len(payload.get("keywords") or payload.get("products") or [])
            present.append(f"{key}({count}개, {snap.get('captured_at')})")
        else:
            print(f"[check] 스냅샷 없음: {key}")
    print(f"[check] 스냅샷: {', '.join(present) if present else '없음'}")
    print(f"[check] 카테고리: {', '.join(sources.CATEGORY_ORDER)}")
    print(f"[check] MCP SDK: {'mcp 2.x (MCPServer)' if _SDK_MAJOR >= 2 else 'mcp 1.x (FastMCP)'}")
    print(f"[check] 툴: {', '.join(sorted(TOOL_NAMES))}")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--check" in argv:
        return _self_check()
    if "--version" in argv:
        print(f"{SERVER_NAME} {SERVER_VERSION} (python {sys.version.split()[0]}, mcp {_SDK_MAJOR}.x)")
        return 0

    print(f"[{SERVER_NAME}] stdio 서버 시작 (offline={config.offline()}, "
          f"cache={config.cache_dir()})", file=sys.stderr)
    try:
        server.run("stdio")
    except KeyboardInterrupt:  # pragma: no cover
        print(f"[{SERVER_NAME}] 종료", file=sys.stderr)
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
