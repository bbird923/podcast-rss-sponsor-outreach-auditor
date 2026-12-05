"""Apify Actor 主入口：多模态输入发现、高并发异步 RSS 审计与 Pay-Per-Event (podcast-audited) 精准计费。"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
from apify import Actor

from .auditor import PodcastRssAuditor
from .email_verifier import AsyncMxEmailVerifier
from .itunes_discovery import lookup_itunes_podcasts, search_itunes_podcasts
from .models import AuditConfig, PodcastTarget
from .scoring import VALID_PERSONAS

PPE_EVENT_NAME = "podcast-audited"
MAX_SHOWS_HARD_LIMIT = 1000
ACTIVE_STATUSES = frozenset({"ACTIVE_WEEKLY", "ACTIVE_MONTHLY"})


def _split_string_items(value: str) -> list[str]:
    parts: list[str] = []
    for line in value.replace(",", "\n").splitlines():
        item = line.strip()
        if item:
            parts.append(item)
    return parts


def _normalize_feed_key(url: str) -> str:
    cleaned = url.strip().lower()
    if cleaned.endswith("/"):
        cleaned = cleaned[:-1]
    return cleaned


def extract_direct_rss_targets(actor_input: dict[str, Any]) -> list[PodcastTarget]:
    """解析 rssUrls / startUrls 输入为 PodcastTarget 列表。"""
    raw_urls: list[str] = []
    for field_name in ("rssUrls", "startUrls"):
        field_val = actor_input.get(field_name)
        if isinstance(field_val, list):
            for entry in field_val:
                if isinstance(entry, str):
                    raw_urls.extend(_split_string_items(entry))
                elif isinstance(entry, dict) and entry.get("url"):
                    raw_urls.append(str(entry["url"]).strip())
        elif isinstance(field_val, str):
            raw_urls.extend(_split_string_items(field_val))

    targets: list[PodcastTarget] = []
    for raw in raw_urls:
        url = raw.strip()
        if url.lower().startswith(("http://", "https://")):
            targets.append(PodcastTarget(feed_url=url, source="rss_url"))
    return targets


def _extract_string_list(actor_input: dict[str, Any], field_name: str) -> list[str]:
    val = actor_input.get(field_name)
    items: list[str] = []
    if isinstance(val, list):
        for entry in val:
            if isinstance(entry, str) and entry.strip():
                items.append(entry.strip())
            elif isinstance(entry, (int, float)):
                items.append(str(int(entry)))
    elif isinstance(val, str):
        items.extend(_split_string_items(val))
    return items


def build_audit_config(actor_input: dict[str, Any]) -> AuditConfig:
    """将用户输入解析并约束在安全边界内的 AuditConfig。"""
    persona = str(actor_input.get("outreachPersona") or "podcast_sponsor_buyer").strip()
    if persona not in VALID_PERSONAS:
        persona = "podcast_sponsor_buyer"

    episodes_to_analyze = max(1, min(30, int(actor_input.get("episodesToAnalyze") or 10)))
    max_concurrency = max(1, min(25, int(actor_input.get("maxConcurrency") or 10)))
    timeout_secs = max(5.0, min(45.0, float(actor_input.get("requestTimeoutSecs") or 15)))
    min_score = max(0, min(100, int(actor_input.get("minOutreachScore") or 0)))
    max_shows = max(1, min(MAX_SHOWS_HARD_LIMIT, int(actor_input.get("maxShows") or 200)))
    itunes_limit = max(1, min(100, int(actor_input.get("itunesResultsPerQuery") or 10)))
    itunes_country = str(actor_input.get("itunesCountry") or "US").strip().upper()[:2] or "US"

    return AuditConfig(
        outreach_persona=persona,
        episodes_to_analyze=episodes_to_analyze,
        check_email_mx=bool(actor_input.get("checkEmailMx", True)),
        only_active_shows=bool(actor_input.get("onlyActiveShows", False)),
        only_with_verified_email=bool(actor_input.get("onlyWithVerifiedEmail", False)),
        min_outreach_score=min_score,
        max_shows=max_shows,
        max_concurrency=max_concurrency,
        request_timeout_secs=timeout_secs,
        itunes_results_per_query=itunes_limit,
        itunes_country=itunes_country,
    )


async def discover_all_targets(
    actor_input: dict[str, Any],
    client: httpx.AsyncClient,
    config: AuditConfig,
) -> list[PodcastTarget]:
    """融合 rssUrls、searchQueries（Apple iTunes Search）与 applePodcastIds（iTunes Lookup）并按 feedUrl 去重。"""
    collected: list[PodcastTarget] = extract_direct_rss_targets(actor_input)

    search_queries = _extract_string_list(actor_input, "searchQueries")
    apple_ids = _extract_string_list(actor_input, "applePodcastIds")

    if search_queries:
        for query in search_queries:
            try:
                found = await search_itunes_podcasts(
                    client=client,
                    query=query,
                    limit=config.itunes_results_per_query,
                    country=config.itunes_country,
                    timeout_secs=config.request_timeout_secs,
                )
                Actor.log.info(f"iTunes Search '{query}' returned {len(found)} podcast feed(s).")
                collected.extend(found)
            except Exception as exc:
                Actor.log.warning(f"iTunes Search failed for '{query}': {exc}")

    if apple_ids:
        try:
            found = await lookup_itunes_podcasts(
                client=client,
                raw_ids=apple_ids,
                timeout_secs=config.request_timeout_secs,
            )
            Actor.log.info(
                f"iTunes Lookup for {len(apple_ids)} ID(s) returned {len(found)} podcast feed(s)."
            )
            collected.extend(found)
        except Exception as exc:
            Actor.log.warning(f"iTunes Lookup failed: {exc}")

    deduped: list[PodcastTarget] = []
    seen_keys: set[str] = set()
    for target in collected:
        key = _normalize_feed_key(target.feed_url)
        if not key or key in seen_keys:
            continue
        seen_keys.add(key)
        deduped.append(target)

    if len(deduped) > config.max_shows:
        Actor.log.info(
            f"Truncating discovered podcasts from {len(deduped)} to maxShows={config.max_shows}."
        )
        deduped = deduped[: config.max_shows]

    return deduped


async def run_audit_batch(
    actor_input: dict[str, Any],
    client: httpx.AsyncClient | None = None,
    email_verifier: AsyncMxEmailVerifier | None = None,
) -> dict[str, Any]:
    """执行整批播客 RSS 审计并按 podcast-audited 事件精准计费，返回运行汇总。"""
    started_at = time.monotonic()
    config = build_audit_config(actor_input)

    owns_client = client is None
    if client is None:
        limits = httpx.Limits(
            max_connections=config.max_concurrency * 3,
            max_keepalive_connections=config.max_concurrency * 2,
        )
        client = httpx.AsyncClient(limits=limits, http2=True, verify=True)

    verifier = email_verifier or AsyncMxEmailVerifier(timeout_secs=3.5)

    try:
        targets = await discover_all_targets(actor_input, client=client, config=config)

        if not targets:
            Actor.log.warning(
                "No valid rssUrls, searchQueries, or applePodcastIds resolved to RSS feeds."
            )
            summary = {
                "totalTargets": 0,
                "processedCount": 0,
                "pushedCount": 0,
                "chargedCount": 0,
                "skippedByFilterCount": 0,
                "activeShowsCount": 0,
                "verifiedEmailsCount": 0,
                "sponsoredShowsCount": 0,
                "hotProspectsCount": 0,
                "failedCount": 0,
                "chargeLimitReached": False,
                "durationSecs": round(time.monotonic() - started_at, 2),
            }
            await Actor.set_value("SUMMARY", summary)
            return summary

        Actor.log.info(
            f"Starting Podcast RSS Sponsor & Activity Audit for {len(targets)} show(s) "
            f"[persona={config.outreach_persona}, episodes={config.episodes_to_analyze}, "
            f"concurrency={config.max_concurrency}]."
        )

        auditor = PodcastRssAuditor(client=client, email_verifier=verifier, config=config)
        semaphore = asyncio.Semaphore(config.max_concurrency)
        push_lock = asyncio.Lock()
        stop_event = asyncio.Event()

        stats: dict[str, Any] = {
            "totalTargets": len(targets),
            "processedCount": 0,
            "pushedCount": 0,
            "chargedCount": 0,
            "skippedByFilterCount": 0,
            "activeShowsCount": 0,
            "verifiedEmailsCount": 0,
            "sponsoredShowsCount": 0,
            "hotProspectsCount": 0,
            "failedCount": 0,
            "chargeLimitReached": False,
        }

        async def _worker(target: PodcastTarget) -> None:
            if stop_event.is_set():
                return
            async with semaphore:
                if stop_event.is_set():
                    return
                result = await auditor.audit_target(target)

            async with push_lock:
                if stop_event.is_set():
                    return
                stats["processedCount"] += 1

                if result.status != "ok":
                    stats["failedCount"] += 1
                    # 抓取或解析失败的节目不计费，直接跳过过滤或仅记录错误不扣费
                    return

                if result.feed.activity_status in ACTIVE_STATUSES:
                    stats["activeShowsCount"] += 1
                if result.email.email_verified and result.email.owner_email:
                    stats["verifiedEmailsCount"] += 1
                if (
                    result.sponsors.sponsored_episodes_count > 0
                    or result.sponsors.has_dynamic_ad_insertion
                ):
                    stats["sponsoredShowsCount"] += 1
                if result.outreach_score >= 75:
                    stats["hotProspectsCount"] += 1

                # 按用户过滤条件决定是否输出与计费：未通过过滤的不写入数据集也不计费
                if config.only_active_shows and result.feed.activity_status not in ACTIVE_STATUSES:
                    stats["skippedByFilterCount"] += 1
                    return
                if config.only_with_verified_email and not (
                    result.email.email_verified and result.email.owner_email
                ):
                    stats["skippedByFilterCount"] += 1
                    return
                if result.outreach_score < config.min_outreach_score:
                    stats["skippedByFilterCount"] += 1
                    return

                item = result.to_dataset_item()
                charge_result = await Actor.push_data(
                    item,
                    charged_event_name=PPE_EVENT_NAME,
                )
                stats["pushedCount"] += 1
                stats["chargedCount"] += 1
                if getattr(charge_result, "event_charge_limit_reached", False):
                    stats["chargeLimitReached"] = True
                    stop_event.set()
                    Actor.log.info(
                        "User spending limit (maxTotalChargeUsd) reached. Stopping gracefully."
                    )

        tasks = [asyncio.create_task(_worker(t)) for t in targets]
        await asyncio.gather(*tasks)
    finally:
        if owns_client:
            await client.aclose()

    stats["durationSecs"] = round(time.monotonic() - started_at, 2)
    await Actor.set_value("SUMMARY", stats)
    Actor.log.info(
        f"Audit completed in {stats['durationSecs']}s: "
        f"processed={stats['processedCount']}, pushed={stats['pushedCount']}, "
        f"active={stats['activeShowsCount']}, verifiedEmails={stats['verifiedEmailsCount']}, "
        f"sponsored={stats['sponsoredShowsCount']}, hot={stats['hotProspectsCount']}."
    )
    return stats


async def main() -> None:
    """Apify Actor 标准异步生命周期入口。"""
    async with Actor:
        actor_input = await Actor.get_input() or {}
        await run_audit_batch(actor_input)
