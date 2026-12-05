"""数据模型与配置定义，输出扁平化 Clay / n8n / MCP 友好的审计记录。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass(slots=True)
class AuditConfig:
    """单次播客 RSS 审计任务配置。"""

    outreach_persona: str = "podcast_sponsor_buyer"
    episodes_to_analyze: int = 10
    check_email_mx: bool = True
    only_active_shows: bool = False
    only_with_verified_email: bool = False
    min_outreach_score: int = 0
    max_shows: int = 500
    max_concurrency: int = 10
    request_timeout_secs: float = 15.0
    itunes_results_per_query: int = 10
    itunes_country: str = "US"


@dataclass(slots=True)
class PodcastTarget:
    """规范化后的待审计播客目标。"""

    feed_url: str
    source: str = "rss_url"
    itunes_id: str | None = None
    itunes_track_name: str = ""
    itunes_artist_name: str = ""
    itunes_genre: str = ""
    itunes_url: str = ""


@dataclass(slots=True)
class EpisodeInfo:
    """RSS 单集解析结果。"""

    title: str = ""
    pub_date: datetime | None = None
    duration_secs: int | None = None
    description_html: str = ""
    description_text: str = ""
    enclosure_url: str = ""
    link: str = ""
    extracted_urls: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ParsedFeed:
    """RSS 频道级与活跃度解析结果。"""

    title: str = ""
    website_url: str = ""
    description: str = ""
    author: str = ""
    owner_name: str = ""
    owner_email: str = ""
    categories: list[str] = field(default_factory=list)
    language: str = ""
    explicit: bool | None = None
    generator: str = ""
    hosting_provider: str = "Unknown"
    podcast_type: str = ""
    funding_urls: list[str] = field(default_factory=list)
    total_episodes: int = 0
    last_episode_date: str = ""
    days_since_last_episode: int | None = None
    episodes_last_30_days: int = 0
    episodes_last_90_days: int = 0
    avg_cadence_days: float | None = None
    avg_duration_minutes: float | None = None
    activity_status: str = "PODFADED_INACTIVE"
    recent_episodes: list[EpisodeInfo] = field(default_factory=list)
    all_enclosure_urls: list[str] = field(default_factory=list)


@dataclass(slots=True)
class SponsorAnalysis:
    """赞助商、优惠码与动态广告插播分析结果。"""

    analyzed_episodes_count: int = 0
    sponsored_episodes_count: int = 0
    sponsored_episodes_ratio_pct: float = 0.0
    sponsor_domains: list[str] = field(default_factory=list)
    promo_codes: list[str] = field(default_factory=list)
    ad_networks_detected: list[str] = field(default_factory=list)
    tracking_prefixes_detected: list[str] = field(default_factory=list)
    has_dynamic_ad_insertion: bool = False
    monetization_maturity: str = "UNMONETIZED_ORGANIC"
    sponsor_pitch_snippets: list[str] = field(default_factory=list)


@dataclass(slots=True)
class EmailVerification:
    """主理人邮箱清洗、占位过滤与 DNS MX 核验结果。"""

    raw_email: str = ""
    owner_email: str = ""
    email_domain: str = ""
    is_placeholder_email: bool = False
    placeholder_reason: str = ""
    has_mx_record: bool | None = None
    email_verified: bool = False
    mx_hosts: list[str] = field(default_factory=list)


@dataclass(slots=True)
class PodcastAuditResult:
    """单档播客的完整审计记录。"""

    feed_url: str
    final_feed_url: str
    source: str
    status: str = "ok"
    error_message: str = ""
    outreach_persona: str = "podcast_sponsor_buyer"
    itunes_id: str | None = None
    itunes_url: str = ""
    feed: ParsedFeed = field(default_factory=ParsedFeed)
    sponsors: SponsorAnalysis = field(default_factory=SponsorAnalysis)
    email: EmailVerification = field(default_factory=EmailVerification)
    outreach_score: int = 0
    outreach_tier: str = "COLD"
    monetization_signals: list[str] = field(default_factory=list)
    outreach_hook: str = ""
    audited_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    )

    def to_dataset_item(self) -> dict[str, Any]:
        """转换为扁平化、Clay / n8n / MCP 即开即用的 JSON 字典。"""
        primary_category = self.feed.categories[0] if self.feed.categories else ""
        return {
            "showTitle": self.feed.title,
            "feedUrl": self.feed_url,
            "finalFeedUrl": self.final_feed_url,
            "websiteUrl": self.feed.website_url,
            "source": self.source,
            "status": self.status,
            "errorMessage": self.error_message,
            "outreachPersona": self.outreach_persona,
            "outreachScore": self.outreach_score,
            "outreachTier": self.outreach_tier,
            "outreachHook": self.outreach_hook,
            "monetizationSignals": self.monetization_signals,
            "activityStatus": self.feed.activity_status,
            "totalEpisodes": self.feed.total_episodes,
            "lastEpisodeDate": self.feed.last_episode_date,
            "daysSinceLastEpisode": self.feed.days_since_last_episode,
            "episodesLast30Days": self.feed.episodes_last_30_days,
            "episodesLast90Days": self.feed.episodes_last_90_days,
            "avgCadenceDays": self.feed.avg_cadence_days,
            "avgDurationMinutes": self.feed.avg_duration_minutes,
            "ownerEmail": self.email.owner_email,
            "rawOwnerEmail": self.email.raw_email,
            "ownerName": self.feed.owner_name,
            "author": self.feed.author,
            "emailDomain": self.email.email_domain,
            "emailVerified": self.email.email_verified,
            "hasMxRecord": self.email.has_mx_record,
            "isPlaceholderEmail": self.email.is_placeholder_email,
            "placeholderReason": self.email.placeholder_reason,
            "hostingProvider": self.feed.hosting_provider,
            "generator": self.feed.generator,
            "primaryCategory": primary_category,
            "categories": self.feed.categories,
            "language": self.feed.language,
            "explicit": self.feed.explicit,
            "monetizationMaturity": self.sponsors.monetization_maturity,
            "analyzedEpisodesCount": self.sponsors.analyzed_episodes_count,
            "sponsoredEpisodesCount": self.sponsors.sponsored_episodes_count,
            "sponsoredEpisodesRatioPct": self.sponsors.sponsored_episodes_ratio_pct,
            "sponsorDomains": self.sponsors.sponsor_domains,
            "promoCodes": self.sponsors.promo_codes,
            "hasDynamicAdInsertion": self.sponsors.has_dynamic_ad_insertion,
            "adNetworksDetected": self.sponsors.ad_networks_detected,
            "trackingPrefixesDetected": self.sponsors.tracking_prefixes_detected,
            "fundingUrls": self.feed.funding_urls,
            "applePodcastId": self.itunes_id or "",
            "applePodcastUrl": self.itunes_url,
            "auditedAt": self.audited_at,
        }
