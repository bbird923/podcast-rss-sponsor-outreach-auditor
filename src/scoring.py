"""多 Persona 商业化评分与零幻觉英文破冰钩子生成模块。"""

from __future__ import annotations

from .models import EmailVerification, ParsedFeed, SponsorAnalysis

VALID_PERSONAS: tuple[str, ...] = (
    "podcast_sponsor_buyer",
    "podcast_guest_booking",
    "podcast_production_agency",
    "general",
)


def _clamp(score: int) -> int:
    return max(0, min(100, score))


def _tier_for_score(score: int) -> str:
    if score >= 75:
        return "HOT"
    if score >= 50:
        return "WARM"
    return "COLD"


def collect_monetization_signals(
    feed: ParsedFeed,
    sponsors: SponsorAnalysis,
    email: EmailVerification,
) -> list[str]:
    """汇总纯事实商业化与可外联信号标签。"""
    signals: list[str] = []

    if feed.activity_status == "ACTIVE_WEEKLY":
        signals.append("ACTIVE_WEEKLY_PUBLISHING")
    elif feed.activity_status == "ACTIVE_MONTHLY":
        signals.append("ACTIVE_MONTHLY_PUBLISHING")
    elif feed.activity_status == "SLOWING":
        signals.append("SLOWING_CADENCE")
    else:
        signals.append("PODFADED_INACTIVE")

    if email.email_verified and email.owner_email:
        signals.append("VERIFIED_OWNER_EMAIL")
    elif email.is_placeholder_email:
        signals.append("HOSTING_PLACEHOLDER_EMAIL")
    else:
        signals.append("MISSING_OWNER_EMAIL")

    if sponsors.monetization_maturity == "ESTABLISHED_SPONSORS":
        signals.append("ESTABLISHED_SPONSOR_INVENTORY")
    elif sponsors.monetization_maturity == "EMERGING_SPONSORS":
        signals.append("EMERGING_MONETIZATION")
    else:
        signals.append("UNMONETIZED_ORGANIC_SHOW")

    if sponsors.has_dynamic_ad_insertion:
        signals.append("DYNAMIC_AD_INSERTION_ACTIVE")
    if sponsors.tracking_prefixes_detected:
        signals.append("THIRD_PARTY_AD_ATTRIBUTION")
    if sponsors.promo_codes:
        signals.append("PROMO_CODE_SPONSORSHIPS")
    if feed.funding_urls:
        signals.append("LISTENER_FUNDING_ENABLED")
    if feed.total_episodes >= 50:
        signals.append("ESTABLISHED_BACK_CATALOG_50_PLUS")

    return signals


def build_outreach_hook(
    persona: str,
    feed: ParsedFeed,
    sponsors: SponsorAnalysis,
    email: EmailVerification,
) -> str:
    """生成纯事实、零幻觉的英文外联破冰句（禁止长破折号与 emoji）。"""
    show_name = feed.title or "your podcast"
    cadence_text = (
        f"averaging an episode every {feed.avg_cadence_days} days"
        if feed.avg_cadence_days is not None
        else f"with {feed.total_episodes} published episodes"
    )
    duration_text = (
        f" ({feed.avg_duration_minutes} min average)"
        if feed.avg_duration_minutes is not None
        else ""
    )

    if persona == "podcast_sponsor_buyer":
        if sponsors.sponsor_domains:
            sample_brands = ", ".join(sponsors.sponsor_domains[:2])
            return (
                f"Saw that {show_name} is publishing consistently ({feed.episodes_last_30_days} "
                f"episodes in the last 30 days) and recently featured sponsors such as {sample_brands}. "
                f"Are you accepting new host-read sponsorship bookings for next month?"
            )
        if sponsors.has_dynamic_ad_insertion:
            dai_name = sponsors.ad_networks_detected[0]
            return (
                f"Noticed {show_name} is running on {feed.hosting_provider} with {dai_name} "
                f"and {feed.total_episodes} episodes published{duration_text}. "
                f"Do you also offer direct host-read sponsorship packages?"
            )
        return (
            f"Found {show_name} ({feed.total_episodes} episodes, {cadence_text}) and noticed "
            f"no direct sponsors listed in your recent show notes. "
            f"Would you be open to exploring a direct sponsorship test?"
        )

    if persona == "podcast_guest_booking":
        category = feed.categories[0] if feed.categories else "your niche"
        return (
            f"Following {show_name} in {category} ({feed.total_episodes} episodes{duration_text}, "
            f"last updated {feed.last_episode_date or 'recently'}). "
            f"Are you currently booking guests for upcoming episodes?"
        )

    if persona == "podcast_production_agency":
        if sponsors.monetization_maturity == "UNMONETIZED_ORGANIC":
            return (
                f"Saw {show_name} has built a catalog of {feed.total_episodes} episodes on "
                f"{feed.hosting_provider} ({cadence_text}) without sponsor links in recent show notes. "
                f"Are you looking for support with production workflow or sponsor monetization?"
            )
        return (
            f"Noticed {show_name} publishes on {feed.hosting_provider} with {feed.episodes_last_90_days} "
            f"episodes over the last 90 days{duration_text}. "
            f"Do you handle post-production and show notes in-house or work with a production partner?"
        )

    # general persona
    email_note = (
        "with a verified direct contact in the RSS feed"
        if email.email_verified
        else f"hosted on {feed.hosting_provider}"
    )
    return (
        f"Reviewed {show_name} ({feed.total_episodes} episodes, {cadence_text}, {email_note}). "
        f"Would love to connect about a potential collaboration."
    )


def score_podcast_outreach(
    persona: str,
    feed: ParsedFeed,
    sponsors: SponsorAnalysis,
    email: EmailVerification,
) -> tuple[int, str, list[str], str]:
    """根据目标 Persona 计算 0-100 商业化外联分、分层、事实信号和破冰钩子。"""
    active_persona = persona if persona in VALID_PERSONAS else "podcast_sponsor_buyer"
    score = 0

    # 1. 活跃度基础分（所有 Persona 均高度依赖节目是否仍在更新）
    if feed.activity_status == "ACTIVE_WEEKLY":
        score += 30
    elif feed.activity_status == "ACTIVE_MONTHLY":
        score += 20
    elif feed.activity_status == "SLOWING":
        score += 8

    # 2. 主理人邮箱直连可达性（B2B 外联核心价值）
    if email.email_verified and email.owner_email:
        score += 25
    elif email.owner_email and not email.is_placeholder_email:
        score += 10

    # 3. 按 Persona 差异化权重
    if active_persona == "podcast_sponsor_buyer":
        if sponsors.monetization_maturity == "ESTABLISHED_SPONSORS":
            score += 25
        elif sponsors.monetization_maturity == "EMERGING_SPONSORS":
            score += 15
        else:
            score += 5
        if sponsors.has_dynamic_ad_insertion or sponsors.tracking_prefixes_detected:
            score += 8
        if feed.total_episodes >= 50:
            score += 7
        elif feed.total_episodes >= 15:
            score += 4
        if feed.avg_duration_minutes is not None and feed.avg_duration_minutes >= 20.0:
            score += 5

    elif active_persona == "podcast_guest_booking":
        if feed.avg_duration_minutes is not None and feed.avg_duration_minutes >= 25.0:
            score += 18
        elif feed.avg_duration_minutes is not None and feed.avg_duration_minutes >= 15.0:
            score += 10
        if feed.total_episodes >= 30:
            score += 12
        elif feed.total_episodes >= 10:
            score += 6
        if feed.website_url:
            score += 8
        if feed.categories:
            score += 7

    elif active_persona == "podcast_production_agency":
        # 制作/商业化代运营最喜欢活跃、有积累但尚未商业化或未启用 DAI 的独立节目
        if sponsors.monetization_maturity == "UNMONETIZED_ORGANIC":
            score += 22
        elif sponsors.monetization_maturity == "EMERGING_SPONSORS":
            score += 14
        else:
            score += 6
        if not sponsors.has_dynamic_ad_insertion:
            score += 10
        if feed.total_episodes >= 20:
            score += 8
        if feed.episodes_last_90_days >= 6:
            score += 5

    else:  # general
        if sponsors.monetization_maturity == "ESTABLISHED_SPONSORS":
            score += 18
        elif sponsors.monetization_maturity == "EMERGING_SPONSORS":
            score += 12
        else:
            score += 6
        if feed.total_episodes >= 25:
            score += 12
        elif feed.total_episodes >= 10:
            score += 6
        if feed.website_url:
            score += 8
        if sponsors.has_dynamic_ad_insertion:
            score += 7

    final_score = _clamp(score)
    tier = _tier_for_score(final_score)
    signals = collect_monetization_signals(feed, sponsors, email)
    hook = build_outreach_hook(active_persona, feed, sponsors, email)
    return final_score, tier, signals, hook
