"""Apple iTunes 官方免费 Search / Lookup API 播客发现与 RSS Feed 提取模块。"""

from __future__ import annotations

import re
from typing import Any

import httpx

from .models import PodcastTarget

ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
ITUNES_LOOKUP_URL = "https://itunes.apple.com/lookup"

_APPLE_ID_IN_URL_RE = re.compile(r"/id(\d{5,15})(?:\b|[/?#])", re.IGNORECASE)
_PURE_DIGITS_RE = re.compile(r"^\d{5,15}$")


def extract_apple_podcast_id(raw_value: str) -> str | None:
    """从纯数字 ID 或 Apple Podcasts URL 中提取规范的播客数字 ID。"""
    cleaned = raw_value.strip()
    if not cleaned:
        return None
    if _PURE_DIGITS_RE.match(cleaned):
        return cleaned
    match = _APPLE_ID_IN_URL_RE.search(cleaned)
    if match:
        return match.group(1)
    return None


def parse_itunes_results(
    payload: dict[str, Any],
    source: str,
) -> list[PodcastTarget]:
    """解析 Apple iTunes Search/Lookup JSON 响应为 PodcastTarget 列表。"""
    results = payload.get("results")
    if not isinstance(results, list):
        return []

    targets: list[PodcastTarget] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        feed_url = str(item.get("feedUrl") or "").strip()
        if not feed_url or not feed_url.lower().startswith(("http://", "https://")):
            continue

        track_id = item.get("collectionId") or item.get("trackId")
        itunes_id = str(track_id) if track_id is not None else None

        targets.append(
            PodcastTarget(
                feed_url=feed_url,
                source=source,
                itunes_id=itunes_id,
                itunes_track_name=str(
                    item.get("collectionName") or item.get("trackName") or ""
                ).strip(),
                itunes_artist_name=str(item.get("artistName") or "").strip(),
                itunes_genre=str(item.get("primaryGenreName") or "").strip(),
                itunes_url=str(
                    item.get("collectionViewUrl") or item.get("trackViewUrl") or ""
                ).strip(),
            )
        )
    return targets


async def search_itunes_podcasts(
    client: httpx.AsyncClient,
    query: str,
    limit: int = 10,
    country: str = "US",
    timeout_secs: float = 12.0,
) -> list[PodcastTarget]:
    """通过 Apple iTunes Search API 按关键词自动发现播客与官方 RSS feedUrl。"""
    cleaned = query.strip()
    if not cleaned:
        return []

    safe_limit = max(1, min(200, int(limit)))
    safe_country = (country or "US").strip().upper()[:2] or "US"

    params = {
        "media": "podcast",
        "entity": "podcast",
        "term": cleaned,
        "limit": str(safe_limit),
        "country": safe_country,
    }
    response = await client.get(
        ITUNES_SEARCH_URL,
        params=params,
        timeout=timeout_secs,
        follow_redirects=True,
    )
    response.raise_for_status()
    payload = response.json()
    return parse_itunes_results(payload, source=f"itunes_search:{cleaned}")


async def lookup_itunes_podcasts(
    client: httpx.AsyncClient,
    raw_ids: list[str],
    timeout_secs: float = 12.0,
) -> list[PodcastTarget]:
    """通过 Apple iTunes Lookup API 批量（每批最多 50 个 ID）精确获取 feedUrl。"""
    extracted_ids: list[str] = []
    seen: set[str] = set()
    for raw in raw_ids:
        pid = extract_apple_podcast_id(str(raw))
        if pid and pid not in seen:
            seen.add(pid)
            extracted_ids.append(pid)

    if not extracted_ids:
        return []

    targets: list[PodcastTarget] = []
    batch_size = 50
    for i in range(0, len(extracted_ids), batch_size):
        batch = extracted_ids[i : i + batch_size]
        response = await client.get(
            ITUNES_LOOKUP_URL,
            params={"id": ",".join(batch), "entity": "podcast"},
            timeout=timeout_secs,
            follow_redirects=True,
        )
        response.raise_for_status()
        payload = response.json()
        targets.extend(parse_itunes_results(payload, source="itunes_lookup"))

    return targets
