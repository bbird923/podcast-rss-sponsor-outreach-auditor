"""播客 RSS 赞助商挖掘、主理人邮箱与活跃度审计器的离线单元测试套件。"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from src.email_verifier import AsyncMxEmailVerifier, classify_owner_email
from src.itunes_discovery import extract_apple_podcast_id, parse_itunes_results
from src.main import PPE_EVENT_NAME, build_audit_config, run_audit_batch
from src.models import EmailVerification, ParsedFeed, SponsorAnalysis
from src.rss_parser import (
    classify_activity_status,
    detect_hosting_provider,
    parse_duration_seconds,
    parse_pub_date,
    parse_rss_feed,
)
from src.scoring import VALID_PERSONAS, score_podcast_outreach
from src.sponsor_extractor import analyze_sponsors, detect_ad_networks_and_trackers

FIXED_NOW = datetime(2026, 12, 5, 12, 0, 0, tzinfo=timezone.utc)


def _fmt_rfc2822(dt: datetime) -> str:
    return dt.strftime("%a, %d %b %Y %H:%M:%S +0000")


def _build_sample_rss(
    title: str = "SaaS Growth Lab",
    website: str = "https://saasgrowthlab.io",
    owner_email: str = "host@saasgrowthlab.io",
    generator: str = "Transistor (https://transistor.fm)",
    enclosure_prefix: str = "https://dts.podtrac.com/redirect.mp3/traffic.megaphone.fm/SGL",
    episode_offsets_days: list[int] | None = None,
    episode_desc: str = (
        "<p>This episode is sponsored by Acme Analytics. Visit https://acmeanalytics.com/saas "
        "and use promo code SAAS20 for 20% off. Also brought to you by https://cloudvault.io/growth "
        "with discount code CLOUD15.</p>"
        "<p>Follow us on https://twitter.com/saasgrowth and https://saasgrowthlab.io/newsletter</p>"
    ),
    duration: str = "42:30",
) -> bytes:
    offsets = episode_offsets_days if episode_offsets_days is not None else [2, 9, 16, 23, 30, 37]
    items_xml = []
    for idx, days_ago in enumerate(offsets, start=1):
        pub_dt = FIXED_NOW - timedelta(days=days_ago)
        items_xml.append(
            f"""
            <item>
                <title>Episode {idx}: Scaling B2B Channels</title>
                <pubDate>{_fmt_rfc2822(pub_dt)}</pubDate>
                <itunes:duration>{duration}</itunes:duration>
                <description><![CDATA[{episode_desc}]]></description>
                <enclosure url="{enclosure_prefix}{idx}.mp3" type="audio/mpeg" length="12345678" />
            </item>
            """
        )

    xml_str = f"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"
         xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"
         xmlns:content="http://purl.org/rss/1.0/modules/content/"
         xmlns:podcast="https://podcastindex.org/namespace/1.0">
        <channel>
            <title>{title}</title>
            <link>{website}</link>
            <language>en-us</language>
            <generator>{generator}</generator>
            <description>Weekly interviews with B2B SaaS operators.</description>
            <itunes:author>Alex Mercer</itunes:author>
            <itunes:explicit>no</itunes:explicit>
            <itunes:owner>
                <itunes:name>Alex Mercer</itunes:name>
                <itunes:email>{owner_email}</itunes:email>
            </itunes:owner>
            <itunes:category text="Business">
                <itunes:category text="Marketing"/>
            </itunes:category>
            <podcast:funding url="https://patreon.com/saasgrowthlab">Support the show</podcast:funding>
            {''.join(items_xml)}
        </channel>
    </rss>
    """
    return xml_str.encode("utf-8")


# ---------------------------------------------------------------------------
# 1. Apple iTunes Discovery 测试
# ---------------------------------------------------------------------------


def test_extract_apple_podcast_id_from_digits() -> None:
    assert extract_apple_podcast_id("1545953110") == "1545953110"


def test_extract_apple_podcast_id_from_apple_url() -> None:
    url = "https://podcasts.apple.com/us/podcast/huberman-lab/id1545953110?i=1000600"
    assert extract_apple_podcast_id(url) == "1545953110"


def test_extract_apple_podcast_id_invalid_returns_none() -> None:
    assert extract_apple_podcast_id("not-an-id") is None
    assert extract_apple_podcast_id("") is None


def test_parse_itunes_results_extracts_valid_targets() -> None:
    payload = {
        "resultCount": 2,
        "results": [
            {
                "collectionId": 1545953110,
                "collectionName": "Huberman Lab",
                "artistName": "Scicomm Media",
                "primaryGenreName": "Health & Fitness",
                "feedUrl": "https://feeds.megaphone.fm/hubermanlab",
                "collectionViewUrl": "https://podcasts.apple.com/us/podcast/huberman-lab/id1545953110",
            },
            {
                "collectionId": 999999,
                "collectionName": "No Feed Show",
                "feedUrl": "",
            },
        ],
    }
    targets = parse_itunes_results(payload, source="itunes_search:health")
    assert len(targets) == 1
    assert targets[0].feed_url == "https://feeds.megaphone.fm/hubermanlab"
    assert targets[0].itunes_id == "1545953110"
    assert targets[0].itunes_genre == "Health & Fitness"


def test_parse_itunes_results_handles_missing_results_key() -> None:
    assert parse_itunes_results({}, source="itunes_lookup") == []


# ---------------------------------------------------------------------------
# 2. RSS XML 解析、托管商识别与活跃度统计测试
# ---------------------------------------------------------------------------


def test_parse_rss_feed_full_metadata_and_activity() -> None:
    xml_bytes = _build_sample_rss()
    parsed = parse_rss_feed(
        xml_bytes,
        feed_url="https://feeds.transistor.fm/saas-growth-lab",
        episodes_to_analyze=5,
        now_utc=FIXED_NOW,
    )
    assert parsed.title == "SaaS Growth Lab"
    assert parsed.website_url == "https://saasgrowthlab.io"
    assert parsed.owner_email == "host@saasgrowthlab.io"
    assert parsed.owner_name == "Alex Mercer"
    assert parsed.author == "Alex Mercer"
    assert parsed.categories == ["Business", "Marketing"]
    assert parsed.explicit is False
    assert parsed.hosting_provider == "Transistor"
    assert parsed.funding_urls == ["https://patreon.com/saasgrowthlab"]
    assert parsed.total_episodes == 6
    assert parsed.days_since_last_episode == 2
    assert parsed.episodes_last_30_days == 5
    assert parsed.episodes_last_90_days == 6
    assert parsed.avg_cadence_days == 7.0
    assert parsed.avg_duration_minutes == 42.5
    assert parsed.activity_status == "ACTIVE_WEEKLY"
    assert len(parsed.recent_episodes) == 5


@pytest.mark.parametrize(
    ("generator", "feed_url", "enclosures", "expected"),
    [
        ("", "https://feeds.buzzsprout.com/12345.rss", [], "Buzzsprout"),
        ("", "https://feeds.simplecast.com/dHoohVNH", [], "Simplecast"),
        ("", "https://feeds.captivate.fm/growth-show/", [], "Captivate"),
        ("Libsyn Web Engine 2.0", "https://custom.domain/feed", [], "Libsyn"),
        ("Seriously Simple Podcasting (Castos)", "https://myblog.com/feed", [], "Castos"),
        ("PowerPress/11.0", "https://myblog.com/feed/podcast", [], "Blubrry"),
        ("Podbean", "https://myshow.com/rss", [], "Podbean"),
        ("", "https://custom.domain/rss", ["https://sphinx.acast.com/p/open/s/123/e/1/media.mp3"], "Acast"),
        ("", "https://custom.domain/rss", ["https://traffic.omny.fm/d/clips/123/audio.mp3"], "Omny Studio"),
        ("", "https://rss.art19.com/my-show", [], "ART19"),
        ("Anchor / Spotify for Podcasters", "https://anchor.fm/s/123/podcast/rss", [], "Spotify for Podcasters"),
    ],
)
def test_detect_hosting_provider_20_plus_hosts(
    generator: str, feed_url: str, enclosures: list[str], expected: str
) -> None:
    assert detect_hosting_provider(generator, feed_url, enclosures) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("01:02:03", 3723),
        ("45:30", 2730),
        ("1800", 1800),
        ("1800.7", 1800),
        ("invalid", None),
        ("", None),
    ],
)
def test_parse_duration_seconds_variants(raw: str, expected: int | None) -> None:
    assert parse_duration_seconds(raw) == expected


def test_parse_pub_date_rfc2822_and_iso8601() -> None:
    dt1 = parse_pub_date("Thu, 03 Dec 2026 10:00:00 +0000")
    dt2 = parse_pub_date("2026-12-03T10:00:00Z")
    assert dt1 is not None and dt2 is not None
    assert dt1 == dt2


def test_classify_activity_status_all_four_buckets() -> None:
    assert classify_activity_status(3, 4, 12, 7.0) == "ACTIVE_WEEKLY"
    assert classify_activity_status(22, 1, 3, 28.0) == "ACTIVE_MONTHLY"
    assert classify_activity_status(65, 0, 1, 50.0) == "SLOWING"
    assert classify_activity_status(150, 0, 0, 90.0) == "PODFADED_INACTIVE"
    assert classify_activity_status(None, 0, 0, None) == "PODFADED_INACTIVE"


def test_parse_rss_feed_missing_channel_raises() -> None:
    with pytest.raises(ValueError, match="Missing <channel>"):
        parse_rss_feed(b"<html><body>Not RSS</body></html>", feed_url="https://example.com/rss")


def test_parse_rss_feed_recovers_minor_xml_malformation() -> None:
    broken = _build_sample_rss(title="Resilient & Fast Show").replace(b"& ", b"& ")
    parsed = parse_rss_feed(broken, feed_url="https://feeds.transistor.fm/test", now_utc=FIXED_NOW)
    assert "Resilient" in parsed.title
    assert parsed.total_episodes == 6


# ---------------------------------------------------------------------------
# 3. 赞助商、优惠码与动态插播广告网络提取测试
# ---------------------------------------------------------------------------


def test_analyze_sponsors_extracts_domains_codes_and_dai() -> None:
    xml_bytes = _build_sample_rss()
    parsed = parse_rss_feed(
        xml_bytes,
        feed_url="https://feeds.megaphone.fm/sgl",
        episodes_to_analyze=6,
        now_utc=FIXED_NOW,
    )
    sponsors = analyze_sponsors(parsed, feed_url="https://feeds.megaphone.fm/sgl")
    assert sponsors.analyzed_episodes_count == 6
    assert sponsors.sponsored_episodes_count == 6
    assert sponsors.sponsored_episodes_ratio_pct == 100.0
    assert "acmeanalytics.com" in sponsors.sponsor_domains
    assert "cloudvault.io" in sponsors.sponsor_domains
    assert "twitter.com" not in sponsors.sponsor_domains
    assert "saasgrowthlab.io" not in sponsors.sponsor_domains
    assert "SAAS20" in sponsors.promo_codes
    assert "CLOUD15" in sponsors.promo_codes
    assert sponsors.has_dynamic_ad_insertion is True
    assert "Megaphone DAI" in sponsors.ad_networks_detected
    assert "Podtrac" in sponsors.tracking_prefixes_detected
    assert sponsors.monetization_maturity == "ESTABLISHED_SPONSORS"


def test_analyze_sponsors_filters_promo_stopwords_and_privacy_urls() -> None:
    desc = (
        "Sponsored by our friends. Use code TODAY at checkout. "
        "Learn more about your ad choices at https://megaphone.fm/adchoices "
        "and https://brandprivacy.com/privacy-policy"
    )
    xml_bytes = _build_sample_rss(episode_desc=desc, enclosure_prefix="https://cdn.myhost.com/ep")
    parsed = parse_rss_feed(xml_bytes, feed_url="https://myhost.com/rss", now_utc=FIXED_NOW)
    sponsors = analyze_sponsors(parsed, feed_url="https://myhost.com/rss")
    assert "TODAY" not in sponsors.promo_codes
    assert "brandprivacy.com" not in sponsors.sponsor_domains
    assert "megaphone.fm" not in sponsors.sponsor_domains


def test_analyze_sponsors_unmonetized_organic_show() -> None:
    desc = "In this episode we discuss product roadmaps and hiring engineers."
    xml_bytes = _build_sample_rss(
        episode_desc=desc,
        enclosure_prefix="https://media.myindiehost.org/ep",
    )
    parsed = parse_rss_feed(xml_bytes, feed_url="https://myindiehost.org/rss", now_utc=FIXED_NOW)
    sponsors = analyze_sponsors(parsed, feed_url="https://myindiehost.org/rss")
    assert sponsors.sponsored_episodes_count == 0
    assert sponsors.sponsored_episodes_ratio_pct == 0.0
    assert sponsors.has_dynamic_ad_insertion is False
    assert sponsors.monetization_maturity == "UNMONETIZED_ORGANIC"


def test_detect_ad_networks_and_trackers_multiple_prefixes() -> None:
    ad_nets, trackers = detect_ad_networks_and_trackers(
        feed_url="https://feeds.acast.com/public/shows/demo",
        enclosure_urls=[
            "https://chtbl.com/track/ABC/prfx.byspotify.com/e/op3.dev/e/sphinx.acast.com/p/open/audio.mp3"
        ],
    )
    assert "Acast DAI" in ad_nets
    assert "Spotify Ad Network" in ad_nets
    assert "Chartable" in trackers
    assert "OP3" in trackers


def test_analyze_sponsors_emerging_maturity_via_dai_only() -> None:
    desc = "Just a clean interview with no sponsor links in show notes."
    xml_bytes = _build_sample_rss(
        episode_desc=desc,
        enclosure_prefix="https://traffic.megaphone.fm/SHOW",
    )
    parsed = parse_rss_feed(xml_bytes, feed_url="https://feeds.megaphone.fm/show", now_utc=FIXED_NOW)
    sponsors = analyze_sponsors(parsed, feed_url="https://feeds.megaphone.fm/show")
    assert sponsors.has_dynamic_ad_insertion is True
    assert sponsors.monetization_maturity == "EMERGING_SPONSORS"


# ---------------------------------------------------------------------------
# 4. 占位邮箱过滤与异步 DNS MX 核验测试
# ---------------------------------------------------------------------------


def test_classify_owner_email_accepts_real_host_email() -> None:
    clean, domain, is_ph, reason = classify_owner_email("  Host@TeamCoco.com ")
    assert clean == "host@teamcoco.com"
    assert domain == "teamcoco.com"
    assert is_ph is False
    assert reason == ""


@pytest.mark.parametrize(
    "placeholder_email",
    [
        "podcasts@spotify.com",
        "show123@anchor.fm",
        "feeds@myshow.com",
        "noreply@myshow.com",
        "no-reply@company.io",
        "user@buzzsprout.com",
        "support@megaphone.fm",
    ],
)
def test_classify_owner_email_rejects_placeholders(placeholder_email: str) -> None:
    clean, _, is_ph, reason = classify_owner_email(placeholder_email)
    assert clean == ""
    assert is_ph is True
    assert reason != ""


def test_async_mx_verifier_caches_and_verifies() -> None:
    verifier = AsyncMxEmailVerifier(timeout_secs=2.0)
    fake_answer = [SimpleNamespace(exchange="aspmx.l.google.com.")]

    with patch("dns.asyncresolver.Resolver.resolve", new=AsyncMock(return_value=fake_answer)) as mock_res:
        res1 = asyncio.run(verifier.verify_email("alex@saasgrowthlab.io", check_mx=True))
        res2 = asyncio.run(verifier.verify_email("team@saasgrowthlab.io", check_mx=True))

    assert res1.email_verified is True
    assert res1.has_mx_record is True
    assert res1.mx_hosts == ["aspmx.l.google.com"]
    assert res2.email_verified is True
    # 同一域名仅查询一次 DNS MX
    assert mock_res.await_count == 1


def test_async_mx_verifier_skips_dns_when_disabled() -> None:
    verifier = AsyncMxEmailVerifier()
    res = asyncio.run(verifier.verify_email("alex@saasgrowthlab.io", check_mx=False))
    assert res.owner_email == "alex@saasgrowthlab.io"
    assert res.email_verified is True
    assert res.has_mx_record is None


def test_async_mx_verifier_marks_placeholder_unverified() -> None:
    verifier = AsyncMxEmailVerifier()
    res = asyncio.run(verifier.verify_email("podcasts@spotify.com", check_mx=True))
    assert res.owner_email == ""
    assert res.is_placeholder_email is True
    assert res.email_verified is False


# ---------------------------------------------------------------------------
# 5. 多 Persona 评分与零幻觉破冰钩子测试
# ---------------------------------------------------------------------------


def test_scoring_sponsor_buyer_hot_prospect() -> None:
    feed = ParsedFeed(
        title="Huberman Lab",
        hosting_provider="Megaphone",
        activity_status="ACTIVE_WEEKLY",
        total_episodes=250,
        episodes_last_30_days=8,
        avg_cadence_days=3.5,
        avg_duration_minutes=95.0,
    )
    sponsors = SponsorAnalysis(
        analyzed_episodes_count=10,
        sponsored_episodes_count=10,
        sponsored_episodes_ratio_pct=100.0,
        sponsor_domains=["drinkag1.com", "eightsleep.com"],
        promo_codes=["HUBERMAN"],
        ad_networks_detected=["Megaphone DAI"],
        has_dynamic_ad_insertion=True,
        monetization_maturity="ESTABLISHED_SPONSORS",
    )
    email = EmailVerification(
        raw_email="biz@scicommedia.com",
        owner_email="biz@scicommedia.com",
        email_domain="scicommedia.com",
        has_mx_record=True,
        email_verified=True,
    )
    score, tier, signals, hook = score_podcast_outreach(
        "podcast_sponsor_buyer", feed, sponsors, email
    )
    assert score == 100
    assert tier == "HOT"
    assert "ESTABLISHED_SPONSOR_INVENTORY" in signals
    assert "VERIFIED_OWNER_EMAIL" in signals
    assert "drinkag1.com" in hook
    assert "—" not in hook


def test_scoring_production_agency_prefers_unmonetized_active_show() -> None:
    feed = ParsedFeed(
        title="Indie Founders Daily",
        hosting_provider="Buzzsprout",
        activity_status="ACTIVE_WEEKLY",
        total_episodes=45,
        episodes_last_90_days=12,
        avg_cadence_days=7.0,
    )
    unmonetized = SponsorAnalysis(monetization_maturity="UNMONETIZED_ORGANIC")
    established = SponsorAnalysis(
        monetization_maturity="ESTABLISHED_SPONSORS",
        has_dynamic_ad_insertion=True,
        ad_networks_detected=["Megaphone DAI"],
    )
    email = EmailVerification(owner_email="founder@indie.io", email_verified=True)

    score_unmon, _, _, hook = score_podcast_outreach(
        "podcast_production_agency", feed, unmonetized, email
    )
    score_est, _, _, _ = score_podcast_outreach(
        "podcast_production_agency", feed, established, email
    )
    assert score_unmon > score_est
    assert "Buzzsprout" in hook
    assert "—" not in hook


def test_scoring_all_personas_have_no_emdash_or_emoji() -> None:
    feed = ParsedFeed(
        title="Tech Operator Show",
        website_url="https://techoperator.fm",
        categories=["Technology"],
        hosting_provider="Transistor",
        activity_status="ACTIVE_MONTHLY",
        total_episodes=35,
        last_episode_date="2026-11-28",
        episodes_last_30_days=2,
        episodes_last_90_days=6,
        avg_cadence_days=14.0,
        avg_duration_minutes=38.0,
    )
    sponsors = SponsorAnalysis(monetization_maturity="UNMONETIZED_ORGANIC")
    email = EmailVerification(owner_email="host@techoperator.fm", email_verified=True)

    for persona in VALID_PERSONAS:
        score, tier, _, hook = score_podcast_outreach(persona, feed, sponsors, email)
        assert 0 <= score <= 100
        assert tier in ("HOT", "WARM", "COLD")
        assert hook
        assert "—" not in hook
        assert all(ord(ch) < 128 for ch in hook)


# ---------------------------------------------------------------------------
# 6. PPE 计费、过滤与预算熔断测试
# ---------------------------------------------------------------------------


def _mock_transport(url_map: dict[str, tuple[int, bytes]]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url in url_map:
            status_code, body = url_map[url]
            return httpx.Response(status_code=status_code, content=body, request=request)
        return httpx.Response(status_code=404, content=b"Not Found", request=request)

    return httpx.MockTransport(handler)


def test_ppe_billing_charges_only_filtered_passing_shows() -> None:
    active_rss = _build_sample_rss(
        title="Active Verified Show",
        owner_email="host@verified.io",
        episode_offsets_days=[1, 8, 15, 22],
    )
    inactive_rss = _build_sample_rss(
        title="Podfaded Show",
        owner_email="host@oldshow.io",
        episode_offsets_days=[200, 230],
    )
    placeholder_rss = _build_sample_rss(
        title="Placeholder Email Show",
        owner_email="podcasts@spotify.com",
        episode_offsets_days=[2, 9, 16],
    )

    url_map = {
        "https://feeds.test/active.xml": (200, active_rss),
        "https://feeds.test/inactive.xml": (200, inactive_rss),
        "https://feeds.test/placeholder.xml": (200, placeholder_rss),
        "https://feeds.test/broken.xml": (404, b"Not Found"),
    }

    pushed_items: list[tuple[dict, str | None]] = []

    async def fake_push_data(item, charged_event_name=None):
        pushed_items.append((item, charged_event_name))
        return SimpleNamespace(event_charge_limit_reached=False)

    fake_verifier = AsyncMxEmailVerifier()
    fake_verifier.lookup_mx = AsyncMock(return_value=(True, ["mx.verified.io"]))  # type: ignore[method-assign]

    async def _run():
        async with httpx.AsyncClient(transport=_mock_transport(url_map)) as client:
            with (
                patch("src.main.Actor.push_data", side_effect=fake_push_data),
                patch("src.main.Actor.set_value", new=AsyncMock()),
            ):
                return await run_audit_batch(
                    {
                        "rssUrls": list(url_map.keys()),
                        "onlyActiveShows": True,
                        "onlyWithVerifiedEmail": True,
                        "maxConcurrency": 2,
                    },
                    client=client,
                    email_verifier=fake_verifier,
                )

    summary = asyncio.run(_run())
    assert summary["totalTargets"] == 4
    assert summary["failedCount"] == 1
    assert summary["skippedByFilterCount"] == 2
    assert summary["pushedCount"] == 1
    assert summary["chargedCount"] == 1
    assert len(pushed_items) == 1
    assert pushed_items[0][0]["showTitle"] == "Active Verified Show"
    assert pushed_items[0][1] == PPE_EVENT_NAME


def test_ppe_charge_limit_reached_stops_gracefully() -> None:
    rss_body = _build_sample_rss(title="Show A", owner_email="host@a.io")
    url_map = {
        "https://feeds.test/1.xml": (200, rss_body),
        "https://feeds.test/2.xml": (200, rss_body),
        "https://feeds.test/3.xml": (200, rss_body),
    }

    push_calls = 0

    async def fake_push_data(item, charged_event_name=None):
        nonlocal push_calls
        push_calls += 1
        return SimpleNamespace(event_charge_limit_reached=True)

    fake_verifier = AsyncMxEmailVerifier()
    fake_verifier.lookup_mx = AsyncMock(return_value=(True, ["mx.a.io"]))  # type: ignore[method-assign]

    async def _run():
        async with httpx.AsyncClient(transport=_mock_transport(url_map)) as client:
            with (
                patch("src.main.Actor.push_data", side_effect=fake_push_data),
                patch("src.main.Actor.set_value", new=AsyncMock()),
            ):
                return await run_audit_batch(
                    {
                        "rssUrls": list(url_map.keys()),
                        "maxConcurrency": 1,
                    },
                    client=client,
                    email_verifier=fake_verifier,
                )

    summary = asyncio.run(_run())
    assert summary["chargeLimitReached"] is True
    assert summary["chargedCount"] == 1
    assert push_calls == 1


def test_empty_input_returns_zero_summary() -> None:
    async def _run():
        with patch("src.main.Actor.set_value", new=AsyncMock()):
            return await run_audit_batch({})

    summary = asyncio.run(_run())
    assert summary["totalTargets"] == 0
    assert summary["chargedCount"] == 0
    assert summary["chargeLimitReached"] is False


def test_build_audit_config_clamps_bounds() -> None:
    cfg = build_audit_config(
        {
            "outreachPersona": "invalid_persona",
            "episodesToAnalyze": 999,
            "maxConcurrency": 100,
            "requestTimeoutSecs": 2,
            "minOutreachScore": 150,
            "maxShows": 50000,
        }
    )
    assert cfg.outreach_persona == "podcast_sponsor_buyer"
    assert cfg.episodes_to_analyze == 30
    assert cfg.max_concurrency == 25
    assert cfg.request_timeout_secs == 5.0
    assert cfg.min_outreach_score == 100
    assert cfg.max_shows == 1000
