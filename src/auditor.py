"""单档播客 RSS 异步抓取、解析、赞助商挖掘、邮箱核验与评分编排器。"""

from __future__ import annotations

import httpx

from .email_verifier import AsyncMxEmailVerifier
from .models import AuditConfig, PodcastAuditResult, PodcastTarget
from .rss_parser import parse_rss_feed
from .scoring import score_podcast_outreach
from .sponsor_extractor import analyze_sponsors

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; PodcastSponsorAuditor/1.0; "
        "+https://apify.com)"
    ),
    "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
}

MAX_RSS_BYTES = 25 * 1024 * 1024  # 25 MB 防御上限，防止极端超大 RSS 撑爆 512MB 容器内存


class PodcastRssAuditor:
    """无浏览器、低内存的单档播客全链路审计器。"""

    def __init__(
        self,
        client: httpx.AsyncClient,
        email_verifier: AsyncMxEmailVerifier,
        config: AuditConfig,
    ) -> None:
        self.client = client
        self.email_verifier = email_verifier
        self.config = config

    async def audit_target(self, target: PodcastTarget) -> PodcastAuditResult:
        """抓取并深度审计单个播客 RSS Feed。"""
        feed_url = target.feed_url.strip()
        try:
            response = await self.client.get(
                feed_url,
                headers=DEFAULT_HEADERS,
                timeout=self.config.request_timeout_secs,
                follow_redirects=True,
            )
        except httpx.TimeoutException:
            return PodcastAuditResult(
                feed_url=feed_url,
                final_feed_url=feed_url,
                source=target.source,
                status="error",
                error_message="Request timed out while fetching RSS feed",
                outreach_persona=self.config.outreach_persona,
                itunes_id=target.itunes_id,
                itunes_url=target.itunes_url,
            )
        except httpx.HTTPError as exc:
            return PodcastAuditResult(
                feed_url=feed_url,
                final_feed_url=feed_url,
                source=target.source,
                status="error",
                error_message=f"HTTP fetch error: {type(exc).__name__}",
                outreach_persona=self.config.outreach_persona,
                itunes_id=target.itunes_id,
                itunes_url=target.itunes_url,
            )

        final_url = str(response.url)
        if response.status_code != 200:
            return PodcastAuditResult(
                feed_url=feed_url,
                final_feed_url=final_url,
                source=target.source,
                status="error",
                error_message=f"Unexpected HTTP status {response.status_code}",
                outreach_persona=self.config.outreach_persona,
                itunes_id=target.itunes_id,
                itunes_url=target.itunes_url,
            )

        xml_bytes = response.content
        if not xml_bytes:
            return PodcastAuditResult(
                feed_url=feed_url,
                final_feed_url=final_url,
                source=target.source,
                status="error",
                error_message="Empty RSS response body",
                outreach_persona=self.config.outreach_persona,
                itunes_id=target.itunes_id,
                itunes_url=target.itunes_url,
            )
        if len(xml_bytes) > MAX_RSS_BYTES:
            xml_bytes = xml_bytes[:MAX_RSS_BYTES]

        try:
            parsed_feed = parse_rss_feed(
                xml_bytes=xml_bytes,
                feed_url=final_url,
                episodes_to_analyze=self.config.episodes_to_analyze,
            )
        except Exception as exc:
            return PodcastAuditResult(
                feed_url=feed_url,
                final_feed_url=final_url,
                source=target.source,
                status="error",
                error_message=f"RSS XML parse error: {exc}",
                outreach_persona=self.config.outreach_persona,
                itunes_id=target.itunes_id,
                itunes_url=target.itunes_url,
            )

        # 用 iTunes 元数据补齐可能缺失的标题/作者/分类
        if not parsed_feed.title and target.itunes_track_name:
            parsed_feed.title = target.itunes_track_name
        if not parsed_feed.author and target.itunes_artist_name:
            parsed_feed.author = target.itunes_artist_name
        if not parsed_feed.categories and target.itunes_genre:
            parsed_feed.categories = [target.itunes_genre]

        sponsors = analyze_sponsors(parsed_feed, feed_url=final_url)
        email_ver = await self.email_verifier.verify_email(
            parsed_feed.owner_email,
            check_mx=self.config.check_email_mx,
        )

        score, tier, signals, hook = score_podcast_outreach(
            persona=self.config.outreach_persona,
            feed=parsed_feed,
            sponsors=sponsors,
            email=email_ver,
        )

        return PodcastAuditResult(
            feed_url=feed_url,
            final_feed_url=final_url,
            source=target.source,
            status="ok",
            error_message="",
            outreach_persona=self.config.outreach_persona,
            itunes_id=target.itunes_id,
            itunes_url=target.itunes_url,
            feed=parsed_feed,
            sponsors=sponsors,
            email=email_ver,
            outreach_score=score,
            outreach_tier=tier,
            monetization_signals=signals,
            outreach_hook=hook,
        )
