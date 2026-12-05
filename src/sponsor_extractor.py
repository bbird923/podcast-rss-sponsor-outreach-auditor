"""播客赞助商、优惠码、动态插播广告网络与商业化成熟度提取引擎。"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from .models import ParsedFeed, SponsorAnalysis

# 广告与赞助插入语关键词正则
SPONSOR_PHRASE_RE = re.compile(
    r"\b("
    r"sponsored\s+by|"
    r"brought\s+to\s+you\s+by|"
    r"partnered\s+with|"
    r"in\s+partnership\s+with|"
    r"supported\s+by|"
    r"thanks\s+to\s+our\s+sponsors?|"
    r"today['’]?s\s+sponsors?|"
    r"this\s+episode\s+is\s+(?:sponsored|brought|supported)\s+by|"
    r"our\s+sponsors?|"
    r"use\s+(?:promo\s+|discount\s+|offer\s+|coupon\s+)?code|"
    r"promo\s+code|"
    r"discount\s+code|"
    r"offer\s+code|"
    r"coupon\s+code|"
    r"get\s+\d{1,2}%\s+off"
    r")\b",
    re.IGNORECASE,
)

# 优惠码提取正则（匹配紧跟在 code / promo code 后的 3-20 位大写字母数字代码）
PROMO_CODE_RE = re.compile(
    r"\b(?:use\s+(?:the\s+)?(?:promo|discount|offer|coupon)?\s*code|"
    r"(?:promo|discount|offer|coupon)\s+code|"
    r"enter\s+code|"
    r"with\s+code)\s*[:#]?\s*[\"“'‘]?([A-Z0-9][A-Z0-9_-]{2,19})[\"”'’]?\b",
    re.IGNORECASE,
)

# 常见的非真实优惠码英文停用词
PROMO_STOPWORDS: frozenset[str] = frozenset(
    {
        "THE",
        "FOR",
        "YOUR",
        "OUR",
        "AND",
        "WITH",
        "FROM",
        "THAT",
        "THIS",
        "HERE",
        "BELOW",
        "LINK",
        "FREE",
        "OFF",
        "NOW",
        "TODAY",
        "GET",
        "SAVE",
        "CHECKOUT",
        "AT",
        "TO",
        "IN",
        "ON",
        "OF",
        "BY",
        "ALL",
        "NEW",
        "FIRST",
        "ORDER",
        "MONTH",
        "YEAR",
        "TRIAL",
        "DISCOUNT",
        "PROMO",
        "CODE",
        "OFFER",
        "COUPON",
        "DEAL",
        "HTTP",
        "HTTPS",
        "WWW",
        "COM",
        "ORG",
        "NET",
    }
)

# 动态插播广告网络（DAI）与第三方归因追踪前缀指纹
AD_NETWORK_SIGNATURES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    # (名称, 类型: ad_network / tracking_prefix, URL 匹配片段)
    ("Megaphone DAI", "ad_network", ("traffic.megaphone.fm", "megaphone.fm/ad")),
    ("ART19 DAI", "ad_network", ("rss.art19.com", "art19.com/episodes")),
    ("Acast DAI", "ad_network", ("sphinx.acast.com", "stitcher.acast.com")),
    ("Omny Studio DAI", "ad_network", ("traffic.omny.fm", "omny.fm/shows")),
    ("Simplecast / AdsWizz", "ad_network", ("cdn.simplecast.com", "adswizz.com")),
    ("Spotify Ad Network", "ad_network", ("prfx.byspotify.com", "passthrough.byspotify.com")),
    ("RedCircle DAI", "ad_network", ("stream.redcircle.com",)),
    ("Triton Digital", "ad_network", ("tritondigital.com", "omnycontent.com")),
    ("Podtrac", "tracking_prefix", ("dts.podtrac.com", "podtrac.com")),
    ("Chartable", "tracking_prefix", ("chtbl.com", "chartable.com")),
    ("Claritas", "tracking_prefix", ("claritaspod.com", "claritas.com")),
    ("Podsights", "tracking_prefix", ("pdst.fm", "podsights.com")),
    ("Magellan AI", "tracking_prefix", ("mgln.ai", "magellan.ai")),
    ("Podscribe", "tracking_prefix", ("pscrb.fm", "podscribe.com")),
    ("OP3", "tracking_prefix", ("op3.dev",)),
    ("Swap.fm", "tracking_prefix", ("swap.fm",)),
    ("Barometer", "tracking_prefix", ("barometer.fm",)),
)

# 非赞助商常见社交/播客目录/通用平台域名黑名单
NON_SPONSOR_DOMAINS: frozenset[str] = frozenset(
    {
        "apple.com",
        "podcasts.apple.com",
        "spotify.com",
        "open.spotify.com",
        "youtube.com",
        "youtu.be",
        "twitter.com",
        "x.com",
        "instagram.com",
        "facebook.com",
        "fb.com",
        "linkedin.com",
        "tiktok.com",
        "threads.net",
        "reddit.com",
        "pinterest.com",
        "discord.gg",
        "discord.com",
        "t.me",
        "telegram.me",
        "twitch.tv",
        "medium.com",
        "substack.com",
        "patreon.com",
        "linktr.ee",
        "beacons.ai",
        "bit.ly",
        "tinyurl.com",
        "ow.ly",
        "t.co",
        "goo.gl",
        "amazon.com",
        "amzn.to",
        "wikipedia.org",
        "en.wikipedia.org",
        "google.com",
        "docs.google.com",
        "forms.gle",
        "drive.google.com",
        "podcasts.google.com",
        "overcast.fm",
        "pocketcasts.com",
        "pca.st",
        "castbox.fm",
        "stitcher.com",
        "iheart.com",
        "tunein.com",
        "pandora.com",
        "audible.com",
        "megaphone.fm",
        "simplecast.com",
        "transistor.fm",
        "buzzsprout.com",
        "libsyn.com",
        "podbean.com",
        "captivate.fm",
        "acast.com",
        "art19.com",
        "omny.fm",
        "redcircle.com",
        "anchor.fm",
        "fireside.fm",
        "blubrry.com",
        "spreaker.com",
        "rss.com",
        "podtrac.com",
        "chtbl.com",
        "pdst.fm",
        "pscrb.fm",
        "mgln.ai",
        "op3.dev",
        "claritaspod.com",
        "github.com",
        "vimeo.com",
        "nytimes.com",
        "wsj.com",
        "forbes.com",
        "bloomberg.com",
        "techcrunch.com",
        "theverge.com",
        "wired.com",
        "bbc.com",
        "cnn.com",
        "reuters.com",
        "nature.com",
        "pubmed.ncbi.nlm.nih.gov",
        "ncbi.nlm.nih.gov",
        "doi.org",
        "arxiv.org",
        "sciencedirect.com",
        "springer.com",
        "wiley.com",
        "nih.gov",
        "cdc.gov",
        "who.int",
        "privacychoices.com",
        "adchoices.com",
        "youradchoices.com",
        "podchoices.com",
        "art19.com",
        "simplecast.com",
        "megaphone.fm",
    }
)

# 已知播客广告隐私披露页关键词，避免把隐私条款域名误判为赞助商
PRIVACY_URL_HINTS: tuple[str, ...] = (
    "privacy",
    "adchoices",
    "terms",
    "optout",
    "cookie",
    "legal",
    "policy",
)


def _normalize_root_domain(url_or_host: str) -> str:
    """将 URL 或主机名规范化为小写去 www 的域名。"""
    raw = (url_or_host or "").strip().lower()
    if not raw:
        return ""
    if "://" in raw:
        host = urlparse(raw).hostname or ""
    else:
        host = raw.split("/")[0].split(":")[0]
    host = host.strip(".")
    if host.startswith("www."):
        host = host[4:]
    return host


def _is_same_or_subdomain(domain: str, base_domain: str) -> bool:
    if not domain or not base_domain:
        return False
    return domain == base_domain or domain.endswith(f".{base_domain}")


def _is_non_sponsor_domain(domain: str, show_own_domains: set[str]) -> bool:
    if not domain or "." not in domain:
        return True
    for own in show_own_domains:
        if _is_same_or_subdomain(domain, own):
            return True
    for blocked in NON_SPONSOR_DOMAINS:
        if _is_same_or_subdomain(domain, blocked):
            return True
    return False


def _extract_sponsor_domains_from_episode(
    text: str,
    urls: list[str],
    show_own_domains: set[str],
) -> tuple[bool, list[str], list[str]]:
    """分析单集 Show Notes，返回 (是否含赞助商, 赞助商域名列表, 优惠码列表)。"""
    has_sponsor_phrase = bool(SPONSOR_PHRASE_RE.search(text))
    promo_codes: list[str] = []
    seen_codes: set[str] = set()

    for match in PROMO_CODE_RE.finditer(text):
        code = match.group(1).strip().upper()
        if (
            3 <= len(code) <= 20
            and code not in PROMO_STOPWORDS
            and not code.isdigit()
            and code not in seen_codes
        ):
            seen_codes.add(code)
            promo_codes.append(code)

    sponsor_domains: list[str] = []
    seen_domains: set[str] = set()

    # 将 Show Notes 按行/段落切分，优先从包含赞助语境的段落中提取赞助商域名
    sponsor_context_urls: list[str] = []
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for idx, line in enumerate(lines):
        if SPONSOR_PHRASE_RE.search(line) or "sponsor" in line.lower():
            # 扫描当前行及紧随其后的 2 行（许多播客把 "Sponsors:" 作为标题，下方列赞助商链接）
            window = "\n".join(lines[idx : idx + 4])
            for url_match in re.findall(r"https?://[^\s<>\"'()\[\]{}]+", window, re.IGNORECASE):
                sponsor_context_urls.append(url_match.rstrip(".,;:!?)"))

    # 检查带有典型播客归因路径的 URL（如 brand.com/show 或 brand.com/promo 或带 utm_medium=podcast）
    candidate_urls = list(sponsor_context_urls)
    for url in urls:
        lower_u = url.lower()
        if any(hint in lower_u for hint in PRIVACY_URL_HINTS):
            continue
        parsed = urlparse(url)
        path_segments = [seg for seg in parsed.path.split("/") if seg]
        # 典型播客赞助短路径：单段路径（如 /huberman, /mfm, /tim）或显式 podcast/promo UTM 参数
        if (
            "utm_medium=podcast" in lower_u
            or "utm_source=podcast" in lower_u
            or "promo" in lower_u
            or "discount" in lower_u
            or (has_sponsor_phrase and len(path_segments) == 1 and len(path_segments[0]) <= 24)
        ):
            candidate_urls.append(url)

    for url in candidate_urls:
        lower_u = url.lower()
        if any(hint in lower_u for hint in PRIVACY_URL_HINTS):
            continue
        domain = _normalize_root_domain(url)
        if _is_non_sponsor_domain(domain, show_own_domains):
            continue
        if domain not in seen_domains:
            seen_domains.add(domain)
            sponsor_domains.append(domain)

    is_sponsored = has_sponsor_phrase or bool(promo_codes) or bool(sponsor_domains)
    return is_sponsored, sponsor_domains, promo_codes


def detect_ad_networks_and_trackers(
    feed_url: str,
    enclosure_urls: list[str],
) -> tuple[list[str], list[str]]:
    """从 Feed URL 与音频 Enclosure URL 中识别动态插播广告网络与追踪前缀。"""
    corpus = " ".join([feed_url or ""] + enclosure_urls[:10]).lower()
    ad_networks: list[str] = []
    tracking_prefixes: list[str] = []

    for name, kind, tokens in AD_NETWORK_SIGNATURES:
        if any(tok in corpus for tok in tokens):
            if kind == "ad_network" and name not in ad_networks:
                ad_networks.append(name)
            elif kind == "tracking_prefix" and name not in tracking_prefixes:
                tracking_prefixes.append(name)

    return ad_networks, tracking_prefixes


def analyze_sponsors(parsed_feed: ParsedFeed, feed_url: str) -> SponsorAnalysis:
    """对最近 N 集 Show Notes 与音频链接执行赞助商挖掘和商业化成熟度评估。"""
    show_own_domains: set[str] = set()
    if parsed_feed.website_url:
        own = _normalize_root_domain(parsed_feed.website_url)
        if own:
            show_own_domains.add(own)
    if parsed_feed.owner_email and "@" in parsed_feed.owner_email:
        email_dom = parsed_feed.owner_email.split("@", 1)[1].strip().lower()
        if email_dom and email_dom not in {"gmail.com", "yahoo.com", "outlook.com", "icloud.com", "protonmail.com", "hotmail.com"}:
            show_own_domains.add(email_dom)

    ad_networks, tracking_prefixes = detect_ad_networks_and_trackers(
        feed_url=feed_url,
        enclosure_urls=parsed_feed.all_enclosure_urls,
    )
    has_dai = len(ad_networks) > 0

    analyzed_count = len(parsed_feed.recent_episodes)
    sponsored_count = 0
    all_sponsor_domains: list[str] = []
    seen_domains: set[str] = set()
    all_promo_codes: list[str] = []
    seen_codes: set[str] = set()

    for ep in parsed_feed.recent_episodes:
        is_sponsored, ep_domains, ep_codes = _extract_sponsor_domains_from_episode(
            text=ep.description_text,
            urls=ep.extracted_urls,
            show_own_domains=show_own_domains,
        )
        if is_sponsored:
            sponsored_count += 1
        for dom in ep_domains:
            if dom not in seen_domains:
                seen_domains.add(dom)
                all_sponsor_domains.append(dom)
        for code in ep_codes:
            if code not in seen_codes:
                seen_codes.add(code)
                all_promo_codes.append(code)

    ratio_pct = (
        round((sponsored_count / analyzed_count) * 100.0, 1)
        if analyzed_count > 0
        else 0.0
    )

    # 商业化成熟度分级
    if ratio_pct >= 40.0 or len(all_sponsor_domains) >= 2 or len(all_promo_codes) >= 2:
        maturity = "ESTABLISHED_SPONSORS"
    elif ratio_pct > 0.0 or has_dai or len(tracking_prefixes) > 0:
        maturity = "EMERGING_SPONSORS"
    else:
        maturity = "UNMONETIZED_ORGANIC"

    return SponsorAnalysis(
        analyzed_episodes_count=analyzed_count,
        sponsored_episodes_count=sponsored_count,
        sponsored_episodes_ratio_pct=ratio_pct,
        sponsor_domains=all_sponsor_domains[:15],
        promo_codes=all_promo_codes[:10],
        ad_networks_detected=ad_networks,
        tracking_prefixes_detected=tracking_prefixes,
        has_dynamic_ad_insertion=has_dai,
        monetization_maturity=maturity,
    )
