"""主理人邮箱清洗、托管商占位邮箱过滤与异步 DNS MX 核验模块。"""

from __future__ import annotations

import asyncio
import re

import dns.asyncresolver
import dns.exception

from .models import EmailVerification

_EMAIL_RE = re.compile(
    r"^[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)+$"
)

# 常见的无回复 / RSS 自动生成 / 托管商占位本地前缀
PLACEHOLDER_LOCAL_PREFIXES: tuple[str, ...] = (
    "noreply",
    "no-reply",
    "no_reply",
    "donotreply",
    "do-not-reply",
    "feeds",
    "feed",
    "rss",
    "rssfeed",
    "podcast-feeds",
    "podcastfeeds",
    "mailer-daemon",
    "postmaster",
    "bounce",
    "bounces",
    "privacy",
    "example",
    "test",
    "null",
    "none",
)

# 已知精准占位邮箱
PLACEHOLDER_EXACT_EMAILS: frozenset[str] = frozenset(
    {
        "podcasts@spotify.com",
        "anchor-support@spotify.com",
        "support@anchor.fm",
        "support@buzzsprout.com",
        "support@transistor.fm",
        "support@libsyn.com",
        "support@podbean.com",
        "support@simplecast.com",
        "support@captivate.fm",
        "support@acast.com",
        "support@megaphone.fm",
        "support@redcircle.com",
        "support@spreaker.com",
        "support@blubrry.com",
        "support@castos.com",
        "support@rss.com",
        "podcasts@apple.com",
        "user@example.com",
    }
)

# 托管商或占位域名（若 <itunes:owner><itunes:email> 落入这些域名，通常为托管商默认隐私占位邮箱）
PLACEHOLDER_HOSTING_DOMAINS: frozenset[str] = frozenset(
    {
        "anchor.fm",
        "spotify.com",
        "buzzsprout.com",
        "megaphone.fm",
        "podbean.com",
        "captivate.fm",
        "simplecast.com",
        "acast.com",
        "omnystudio.com",
        "art19.com",
        "redcircle.com",
        "fireside.fm",
        "castos.com",
        "blubrry.com",
        "podigee.io",
        "podigee.com",
        "podomatic.com",
        "spreaker.com",
        "soundcloud.com",
        "rss.com",
        "audioboom.com",
        "libsyn.com",
        "libsynpro.com",
        "example.com",
        "example.org",
        "example.net",
        "invalid",
        "localhost",
    }
)


def classify_owner_email(raw_email: str) -> tuple[str, str, bool, str]:
    """清洗并校验邮箱格式及托管商占位特征。

    返回: (clean_email, domain, is_placeholder, placeholder_reason)
    """
    cleaned = (raw_email or "").strip().lower()
    if cleaned.startswith("mailto:"):
        cleaned = cleaned[7:].strip()
    # 移除可能附带的尖括号或引号
    cleaned = cleaned.strip("<>\"' ,;")

    if not cleaned or not _EMAIL_RE.match(cleaned):
        return "", "", False, ""

    local_part, _, domain = cleaned.partition("@")
    domain = domain.strip(".")

    if cleaned in PLACEHOLDER_EXACT_EMAILS:
        return "", domain, True, f"known_placeholder_address:{cleaned}"

    if domain in PLACEHOLDER_HOSTING_DOMAINS:
        return "", domain, True, f"hosting_or_placeholder_domain:{domain}"

    # 检查本地部分是否为明显不可回复的占位前缀
    for prefix in PLACEHOLDER_LOCAL_PREFIXES:
        if local_part == prefix or local_part.startswith(f"{prefix}+") or local_part.startswith(f"{prefix}."):
            return "", domain, True, f"placeholder_local_prefix:{prefix}"

    return cleaned, domain, False, ""


class AsyncMxEmailVerifier:
    """带域名级并发缓存的异步 DNS MX 邮箱核验器。"""

    def __init__(self, timeout_secs: float = 3.5) -> None:
        self.timeout_secs = timeout_secs
        self._cache: dict[str, tuple[bool, list[str]]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def lookup_mx(self, domain: str) -> tuple[bool, list[str]]:
        """异步查询域名 MX 记录并缓存结果。"""
        normalized = domain.strip().lower().rstrip(".")
        if not normalized:
            return False, []
        if normalized in self._cache:
            return self._cache[normalized]

        lock = self._locks.setdefault(normalized, asyncio.Lock())
        async with lock:
            if normalized in self._cache:
                return self._cache[normalized]

            resolver = dns.asyncresolver.Resolver()
            resolver.timeout = self.timeout_secs
            resolver.lifetime = self.timeout_secs
            try:
                answers = await resolver.resolve(normalized, "MX")
                hosts = sorted(
                    {
                        str(rdata.exchange).rstrip(".").lower()
                        for rdata in answers
                        if str(rdata.exchange).rstrip(".")
                    }
                )
                result = (len(hosts) > 0, hosts[:5])
            except (
                dns.asyncresolver.NXDOMAIN,
                dns.asyncresolver.NoAnswer,
                dns.asyncresolver.NoNameservers,
                dns.exception.Timeout,
                Exception,
            ):
                result = (False, [])

            self._cache[normalized] = result
            return result

    async def verify_email(
        self,
        raw_email: str,
        check_mx: bool = True,
    ) -> EmailVerification:
        """执行邮箱清洗、占位过滤与可选异步 MX 记录核验。"""
        clean_email, domain, is_placeholder, reason = classify_owner_email(raw_email)
        if not raw_email or not raw_email.strip():
            return EmailVerification()

        if is_placeholder:
            return EmailVerification(
                raw_email=raw_email.strip(),
                owner_email="",
                email_domain=domain,
                is_placeholder_email=True,
                placeholder_reason=reason,
                has_mx_record=None,
                email_verified=False,
            )

        if not clean_email:
            return EmailVerification(
                raw_email=raw_email.strip(),
                owner_email="",
                email_domain="",
                is_placeholder_email=False,
                placeholder_reason="invalid_email_format",
                has_mx_record=None,
                email_verified=False,
            )

        if not check_mx:
            return EmailVerification(
                raw_email=raw_email.strip(),
                owner_email=clean_email,
                email_domain=domain,
                is_placeholder_email=False,
                placeholder_reason="",
                has_mx_record=None,
                email_verified=True,
            )

        has_mx, mx_hosts = await self.lookup_mx(domain)
        return EmailVerification(
            raw_email=raw_email.strip(),
            owner_email=clean_email,
            email_domain=domain,
            is_placeholder_email=False,
            placeholder_reason="",
            has_mx_record=has_mx,
            email_verified=has_mx,
            mx_hosts=mx_hosts,
        )
