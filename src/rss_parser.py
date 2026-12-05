"""深度播客 RSS XML 解析、20+ 托管商识别与活跃度统计模块。"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

from bs4 import BeautifulSoup
from lxml import etree

from .models import EpisodeInfo, ParsedFeed

NS = {
    "itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd",
    "content": "http://purl.org/rss/1.0/modules/content/",
    "podcast": "https://podcastindex.org/namespace/1.0",
    "atom": "http://www.w3.org/2005/Atom",
}

_URL_IN_TEXT_RE = re.compile(r"https?://[^\s<>\"'()\[\]{}]+", re.IGNORECASE)

# 20+ 主流播客托管商指纹：(标准名称, 匹配关键字列表，用于 generator / feedUrl / enclosureUrl)
HOSTING_SIGNATURES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Buzzsprout", ("buzzsprout.com", "buzzsprout")),
    ("Transistor", ("transistor.fm", "transistor")),
    ("Libsyn", ("libsyn.com", "libsynpro.com", "traffic.libsyn.com", "libsyn")),
    ("Megaphone", ("megaphone.fm", "traffic.megaphone.fm", "megaphone")),
    ("Podbean", ("podbean.com", "podbean")),
    ("Captivate", ("captivate.fm", "captivate")),
    ("Simplecast", ("simplecast.com", "simplecast.fm", "simplecast")),
    (
        "Spotify for Podcasters",
        ("anchor.fm", "podcasters.spotify.com", "spotify for podcasters", "anchor"),
    ),
    ("Acast", ("acast.com", "feeds.acast.com", "sphinx.acast.com", "acast")),
    ("Omny Studio", ("omny.fm", "omnystudio.com", "omny studio", "omnycontent")),
    ("ART19", ("art19.com", "art19")),
    ("RedCircle", ("redcircle.com", "redcircle")),
    ("Fireside", ("fireside.fm", "fireside")),
    ("Castos", ("castos.com", "seriously simple podcasting", "castos")),
    ("Blubrry", ("blubrry.com", "blubrry.net", "powerpress", "blubrry")),
    ("Podigee", ("podigee.io", "podigee.com", "podigee")),
    ("Podomatic", ("podomatic.com", "podomatic")),
    ("Spreaker", ("spreaker.com", "spreaker")),
    ("SoundCloud", ("soundcloud.com", "soundcloud")),
    ("Substack", ("substack.com", "substack")),
    ("RSS.com", ("rss.com", "media.rss.com")),
    ("Audioboom", ("audioboom.com", "audioboom")),
    ("PodServe", ("podserve.fm", "podserve")),
    ("Squarespace", ("squarespace.com", "squarespace")),
    ("Sounder", ("sounder.fm", "sounder")),
)


def detect_hosting_provider(
    generator: str,
    feed_url: str,
    enclosure_urls: list[str],
) -> str:
    """结合 <generator>、Feed URL 和音频 Enclosure URL 精准识别 20+ 播客托管商。"""
    # 优先级 1：Feed URL 域名匹配（最准确，不易被追踪前缀干扰）
    feed_lower = (feed_url or "").lower()
    for provider, tokens in HOSTING_SIGNATURES:
        if any(tok in feed_lower for tok in tokens if "." in tok):
            return provider

    # 优先级 2：<generator> 文本匹配
    gen_lower = (generator or "").lower()
    if gen_lower:
        for provider, tokens in HOSTING_SIGNATURES:
            if any(tok in gen_lower for tok in tokens):
                return provider

    # 优先级 3：音频 Enclosure URL 匹配
    sample_enclosures = " ".join(enclosure_urls[:5]).lower()
    if sample_enclosures:
        for provider, tokens in HOSTING_SIGNATURES:
            if any(tok in sample_enclosures for tok in tokens if "." in tok):
                return provider

    return "Unknown"


def parse_pub_date(raw_date: str | None) -> datetime | None:
    """解析 RFC 2822 或 ISO 8601 格式的发布日期，统一转换为 UTC aware datetime。"""
    if not raw_date:
        return None
    text = raw_date.strip()
    if not text:
        return None
    try:
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        pass

    try:
        iso_text = text.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso_text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def parse_duration_seconds(raw_duration: str | None) -> int | None:
    """解析 itunes:duration（支持 HH:MM:SS、MM:SS 或纯秒数）。"""
    if not raw_duration:
        return None
    text = raw_duration.strip()
    if not text:
        return None

    if text.isdigit():
        val = int(text)
        return val if 0 < val < 86400 else None

    # 处理浮点秒数如 "1823.4"
    if re.fullmatch(r"\d+\.\d+", text):
        val = int(float(text))
        return val if 0 < val < 86400 else None

    parts = text.split(":")
    if len(parts) in (2, 3) and all(p.strip().isdigit() for p in parts):
        nums = [int(p.strip()) for p in parts]
        if len(nums) == 2:
            total = nums[0] * 60 + nums[1]
        else:
            total = nums[0] * 3600 + nums[1] * 60 + nums[2]
        return total if 0 < total < 86400 else None

    return None


def classify_activity_status(
    days_since_last: int | None,
    episodes_last_30: int,
    episodes_last_90: int,
    avg_cadence_days: float | None,
) -> str:
    """根据最近更新距今天数与更新频率将播客活跃度分为 4 档。"""
    if days_since_last is None:
        return "PODFADED_INACTIVE"
    if days_since_last <= 14 and (
        episodes_last_30 >= 3
        or (avg_cadence_days is not None and avg_cadence_days <= 9.5)
    ):
        return "ACTIVE_WEEKLY"
    if days_since_last <= 45 and (
        episodes_last_90 >= 2
        or (avg_cadence_days is not None and avg_cadence_days <= 35.0)
    ):
        return "ACTIVE_MONTHLY"
    if days_since_last <= 90:
        return "SLOWING"
    return "PODFADED_INACTIVE"


def _extract_html_text_and_urls(html_content: str) -> tuple[str, list[str]]:
    """从 Show Notes HTML 中提取干净纯文本及去重外链。"""
    if not html_content:
        return "", []
    urls: list[str] = []
    seen: set[str] = set()

    if "<" in html_content and ">" in html_content:
        soup = BeautifulSoup(html_content, "lxml")
        for a_tag in soup.find_all("a", href=True):
            href = str(a_tag.get("href") or "").strip()
            if href.lower().startswith(("http://", "https://")) and href not in seen:
                seen.add(href)
                urls.append(href)
        text = soup.get_text(separator="\n", strip=True)
    else:
        text = html_content.strip()

    for match in _URL_IN_TEXT_RE.findall(text):
        cleaned = match.rstrip(".,;:!?)")
        if cleaned not in seen:
            seen.add(cleaned)
            urls.append(cleaned)

    return text, urls


def _first_text(element: etree._Element, xpath_expr: str) -> str:
    """安全提取首个 XPath 匹配节点的文本。"""
    try:
        nodes = element.xpath(xpath_expr, namespaces=NS)
    except Exception:
        return ""
    for node in nodes:
        if isinstance(node, str):
            val = node.strip()
            if val:
                return val
        elif hasattr(node, "text") and node.text:
            val = node.text.strip()
            if val:
                return val
    return ""


def parse_explicit_flag(raw_value: str) -> bool | None:
    """解析 itunes:explicit 布尔值。"""
    val = (raw_value or "").strip().lower()
    if val in ("yes", "true", "explicit"):
        return True
    if val in ("no", "false", "clean"):
        return False
    return None


def parse_rss_feed(
    xml_bytes: bytes,
    feed_url: str,
    episodes_to_analyze: int = 10,
    now_utc: datetime | None = None,
) -> ParsedFeed:
    """解析播客 RSS XML 字节流，返回频道元数据、活跃度统计和最近 N 集详情。"""
    now = now_utc or datetime.now(timezone.utc)
    parser = etree.XMLParser(recover=True, resolve_entities=False, no_network=True)
    root = etree.fromstring(xml_bytes, parser=parser)
    if root is None:
        raise ValueError("Empty or unreadable RSS XML document")

    channel = root.find("channel")
    if channel is None:
        channels = root.xpath("//*[local-name()='channel']")
        if not channels:
            raise ValueError("Missing <channel> element in RSS feed")
        channel = channels[0]

    title = _first_text(channel, "title")
    website_url = _first_text(channel, "link")
    description = _first_text(channel, "description") or _first_text(
        channel, "itunes:summary"
    )
    author = _first_text(channel, "itunes:author") or _first_text(
        channel, "managingEditor"
    )
    owner_name = _first_text(channel, "itunes:owner/itunes:name")
    owner_email = _first_text(channel, "itunes:owner/itunes:email")
    if not owner_email:
        # 少数老旧 RSS 仅在 managingEditor 中写邮箱
        managing_editor = _first_text(channel, "managingEditor")
        if "@" in managing_editor:
            email_match = re.search(
                r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", managing_editor
            )
            if email_match:
                owner_email = email_match.group(0)

    language = _first_text(channel, "language")
    generator = _first_text(channel, "generator")
    explicit = parse_explicit_flag(_first_text(channel, "itunes:explicit"))
    podcast_type = _first_text(channel, "itunes:type")

    # 提取分类（含子分类，去重保序）
    categories: list[str] = []
    seen_cats: set[str] = set()
    for cat_node in channel.xpath(".//itunes:category", namespaces=NS):
        cat_text = str(cat_node.get("text") or "").strip()
        if cat_text and cat_text not in seen_cats:
            seen_cats.add(cat_text)
            categories.append(cat_text)
    if not categories:
        for cat_node in channel.findall("category"):
            cat_text = (cat_node.text or "").strip()
            if cat_text and cat_text not in seen_cats:
                seen_cats.add(cat_text)
                categories.append(cat_text)

    # 提取 Podcasting 2.0 <podcast:funding> 链接（如 Patreon/Supercast/Memberful）
    funding_urls: list[str] = []
    for fund_node in channel.xpath("podcast:funding", namespaces=NS):
        f_url = str(fund_node.get("url") or "").strip()
        if f_url.lower().startswith(("http://", "https://")) and f_url not in funding_urls:
            funding_urls.append(f_url)

    # 遍历全部 <item> 计算总集数与活跃度指标
    items = channel.findall("item")
    total_episodes = len(items)

    parsed_dates: list[datetime] = []
    durations_secs: list[int] = []
    enclosure_urls: list[str] = []
    raw_episode_records: list[tuple[datetime | None, etree._Element, str]] = []

    for item in items:
        pub_dt = parse_pub_date(_first_text(item, "pubDate"))
        if pub_dt is not None:
            parsed_dates.append(pub_dt)

        dur = parse_duration_seconds(_first_text(item, "itunes:duration"))
        if dur is not None:
            durations_secs.append(dur)

        enc_node = item.find("enclosure")
        enc_url = str(enc_node.get("url") or "").strip() if enc_node is not None else ""
        if enc_url:
            enclosure_urls.append(enc_url)

        raw_episode_records.append((pub_dt, item, enc_url))

    # 按发布时间降序排序，确保即使 RSS 顺序非严格倒序也能取到最新集数
    raw_episode_records.sort(
        key=lambda rec: rec[0] or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    parsed_dates.sort(reverse=True)

    last_episode_date = ""
    days_since_last: int | None = None
    episodes_last_30 = 0
    episodes_last_90 = 0
    avg_cadence_days: float | None = None

    if parsed_dates:
        latest_dt = parsed_dates[0]
        last_episode_date = latest_dt.date().isoformat()
        delta_days = (now - latest_dt).total_seconds() / 86400.0
        days_since_last = max(0, int(delta_days))

        for dt in parsed_dates:
            age_days = (now - dt).total_seconds() / 86400.0
            if age_days <= 30.0:
                episodes_last_30 += 1
            if age_days <= 90.0:
                episodes_last_90 += 1

        # 计算最近 10 集的平均更新间隔
        recent_dates = parsed_dates[:10]
        if len(recent_dates) >= 2:
            gaps: list[float] = []
            for idx in range(len(recent_dates) - 1):
                gap = (recent_dates[idx] - recent_dates[idx + 1]).total_seconds() / 86400.0
                if gap >= 0:
                    gaps.append(gap)
            if gaps:
                avg_cadence_days = round(sum(gaps) / len(gaps), 1)

    avg_duration_minutes: float | None = None
    if durations_secs:
        # 优先使用最近 20 集的时长均值，反映节目当前形态
        sample_durs = durations_secs[:20]
        avg_duration_minutes = round((sum(sample_durs) / len(sample_durs)) / 60.0, 1)

    activity_status = classify_activity_status(
        days_since_last=days_since_last,
        episodes_last_30=episodes_last_30,
        episodes_last_90=episodes_last_90,
        avg_cadence_days=avg_cadence_days,
    )

    # 仅深度解析最新 N 集的 Show Notes（控制 CPU 与内存开销）
    recent_episodes: list[EpisodeInfo] = []
    for pub_dt, item, enc_url in raw_episode_records[: max(1, episodes_to_analyze)]:
        ep_title = _first_text(item, "title")
        ep_link = _first_text(item, "link")
        ep_dur = parse_duration_seconds(_first_text(item, "itunes:duration"))

        content_encoded = _first_text(item, "content:encoded")
        desc_raw = _first_text(item, "description")
        summary_raw = _first_text(item, "itunes:summary")
        # 合并最完整的 Show Notes HTML
        combined_html = "\n".join(
            part for part in (content_encoded, desc_raw, summary_raw) if part
        )
        desc_text, urls = _extract_html_text_and_urls(combined_html)

        recent_episodes.append(
            EpisodeInfo(
                title=ep_title,
                pub_date=pub_dt,
                duration_secs=ep_dur,
                description_html=combined_html[:15000],
                description_text=desc_text[:10000],
                enclosure_url=enc_url,
                link=ep_link,
                extracted_urls=urls,
            )
        )

    hosting_provider = detect_hosting_provider(
        generator=generator,
        feed_url=feed_url,
        enclosure_urls=enclosure_urls,
    )

    # 如果 website_url 缺失，尝试从 atom:link 或 feed_url 推演
    if website_url and not website_url.lower().startswith(("http://", "https://")):
        website_url = f"https://{website_url.lstrip('/')}"
    if website_url:
        parsed_web = urlparse(website_url)
        if not parsed_web.netloc:
            website_url = ""

    return ParsedFeed(
        title=title,
        website_url=website_url,
        description=description[:600],
        author=author,
        owner_name=owner_name,
        owner_email=owner_email,
        categories=categories,
        language=language,
        explicit=explicit,
        generator=generator,
        hosting_provider=hosting_provider,
        podcast_type=podcast_type,
        funding_urls=funding_urls,
        total_episodes=total_episodes,
        last_episode_date=last_episode_date,
        days_since_last_episode=days_since_last,
        episodes_last_30_days=episodes_last_30,
        episodes_last_90_days=episodes_last_90,
        avg_cadence_days=avg_cadence_days,
        avg_duration_minutes=avg_duration_minutes,
        activity_status=activity_status,
        recent_episodes=recent_episodes,
        all_enclosure_urls=enclosure_urls[:15],
    )
