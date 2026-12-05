# Podcast RSS Sponsor, Owner Email & Activity Auditor

Audit podcast RSS feeds at scale without a headless browser. Pass direct RSS URLs, Apple iTunes search keywords, or Apple Podcast IDs to extract MX-verified owner emails, hosting providers, publishing cadence, active sponsors, promo codes, dynamic ad insertion (DAI) networks, and factual cold-outreach hooks.

Built for media buyers, podcast ad agencies, guest booking teams, and production studios feeding flat JSON rows into Clay, n8n, Make, or MCP workflows.

## What this Actor extracts

- **Multimodal discovery**: Accepts direct `rssUrls`, `searchQueries` (resolved via the free Apple iTunes Search API), and `applePodcastIds` (numeric IDs or `podcasts.apple.com` URLs resolved via iTunes Lookup).
- **Owner email cleaning & async DNS MX verification**: Parses `<itunes:owner><itunes:email>`, strips hosting placeholder addresses (`podcasts@spotify.com`, `feeds@`, `noreply@`, `anchor.fm`, `buzzsprout.com`, etc.), and verifies real MX records asynchronously.
- **25+ hosting providers detected**: Identifies Buzzsprout, Transistor, Libsyn, Megaphone, Podbean, Captivate, Simplecast, Spotify for Podcasters, Acast, Omny Studio, ART19, RedCircle, Fireside, Castos, Blubrry, Podigee, Spreaker, Substack, RSS.com, and more from feed URLs, `<generator>`, and audio enclosures.
- **Activity & podfade classification**: Computes `totalEpisodes`, `lastEpisodeDate`, `daysSinceLastEpisode`, `episodesLast30Days`, `episodesLast90Days`, `avgCadenceDays`, `avgDurationMinutes`, and classifies each show into `ACTIVE_WEEKLY`, `ACTIVE_MONTHLY`, `SLOWING`, or `PODFADED_INACTIVE`.
- **Sponsor, promo code & DAI network mining**: Scans the latest N episodes (default 10) for host-read sponsorship cues, extracts sponsor brand domains and promo codes, detects DAI ad networks and attribution prefixes (Megaphone, ART19, Acast, Podtrac, Chartable, Claritas, Podsights, Magellan AI, Podscribe, OP3), and calculates `sponsoredEpisodesRatioPct` plus `monetizationMaturity`.
- **Persona-based scoring & factual outreach hooks**: Scores every show 0-100 (`HOT` / `WARM` / `COLD`) for `podcast_sponsor_buyer`, `podcast_guest_booking`, `podcast_production_agency`, or `general`, paired with a deterministic English `outreachHook` grounded strictly in observed RSS data.

## Input example

```json
{
    "rssUrls": [
        "https://feeds.megaphone.fm/hubermanlab",
        "https://feeds.simplecast.com/dHoohVNH",
        "https://feeds.megaphone.fm/HS2300184645"
    ],
    "searchQueries": ["B2B SaaS marketing"],
    "applePodcastIds": ["1545953110"],
    "outreachPersona": "podcast_sponsor_buyer",
    "episodesToAnalyze": 10,
    "checkEmailMx": true,
    "onlyActiveShows": false,
    "onlyWithVerifiedEmail": false,
    "minOutreachScore": 0
}
```

## Output record example

```json
{
    "showTitle": "Huberman Lab",
    "feedUrl": "https://feeds.megaphone.fm/hubermanlab",
    "websiteUrl": "https://www.hubermanlab.com",
    "status": "ok",
    "outreachPersona": "podcast_sponsor_buyer",
    "outreachScore": 100,
    "outreachTier": "HOT",
    "activityStatus": "ACTIVE_WEEKLY",
    "totalEpisodes": 395,
    "lastEpisodeDate": "2026-12-03",
    "daysSinceLastEpisode": 2,
    "episodesLast30Days": 8,
    "episodesLast90Days": 26,
    "avgCadenceDays": 3.5,
    "avgDurationMinutes": 112.4,
    "ownerEmail": "podcast-verification@scicommedia.com",
    "emailVerified": true,
    "hasMxRecord": true,
    "isPlaceholderEmail": false,
    "hostingProvider": "Megaphone",
    "monetizationMaturity": "ESTABLISHED_SPONSORS",
    "sponsoredEpisodesRatioPct": 100.0,
    "sponsorDomains": ["drinkag1.com", "eight-sleep.com"],
    "promoCodes": ["HUBERMAN"],
    "hasDynamicAdInsertion": true,
    "adNetworksDetected": ["Megaphone DAI"],
    "trackingPrefixesDetected": ["Podtrac"],
    "outreachHook": "Saw that Huberman Lab is publishing consistently (8 episodes in the last 30 days) and recently featured sponsors such as drinkag1.com, eight-sleep.com. Are you accepting new host-read sponsorship bookings for next month?"
}
```

## Pay-Per-Event billing

This Actor charges one `podcast-audited` event only when a feed is fetched, parsed cleanly, and passes your active filters (`onlyActiveShows`, `onlyWithVerifiedEmail`, `minOutreachScore`). Unreachable feeds, malformed XML, and filtered-out shows are never charged. Spending limits (`maxTotalChargeUsd`) are enforced automatically.

## Resource footprint

Pure Python (`httpx` HTTP/2, `lxml`, `beautifulsoup4`, `dnspython`). No Chromium or browser automation required; runs comfortably in 512 MB RAM.
