"""Real global financial news & event ingestion from GDELT Project and public RSS feeds."""

from __future__ import annotations

import html
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests

from config.settings import settings
from database import repositories as repo

logger = logging.getLogger("marketpulse.news")

GDELT_SOURCE = "GDELT Project DOC 2.0"
RSS_SOURCE = "Public Institutional & Financial RSS"

RSS_FEEDS = [
    ("India & Global Business", "https://news.google.com/rss/search?q=India+stock+market+OR+RBI+OR+Nifty+OR+Sensex&hl=en-IN&gl=IN&ceid=IN:en"),
    ("Global Economy & Commodities", "https://news.google.com/rss/search?q=inflation+OR+%22central+bank%22+OR+%22crude+oil%22+OR+gold+price+OR+sanctions&hl=en-US&gl=US&ceid=US:en"),
    ("Disasters & Supply Chains", "https://news.google.com/rss/search?q=shipping+disruption+OR+OPEC+OR+earthquake+economy+OR+hurricane+energy&hl=en-US&gl=US&ceid=US:en"),
]

CATEGORY_KEYWORDS = {
    "Natural Disaster": [
        "earthquake", "flood", "hurricane", "cyclone", "wildfire", "drought", "typhoon", "tsunami", "storm",
    ],
    "Geopolitical": [
        "war", "conflict", "sanction", "tariff", "trade war", "trade restriction", "military",
        "geopolitical", "election", "embargo", "treaty", "border", "protest",
    ],
    "Industrial & Supply": [
        "crude", "oil supply", "opec", "shipping", "red sea", "suez", "panama canal", "port",
        "manufacturing", "semiconductor", "supply chain", "refinery", "pipeline", "production cut",
    ],
    "Economic Development": [
        "inflation", "interest rate", "rate cut", "rate hike", "gdp", "rbi", "reserve bank",
        "federal reserve", "fed", "ecb", "imf", "world bank", "cpi", "currency", "rupee",
        "dollar", "banking", "recession", "unemployment", "bond yield",
    ],
}

REGION_KEYWORDS = {
    "India": ["india", "rbi", "nifty", "sensex", "mumbai", "rupee", "inr", "new delhi", "sebi"],
    "United States": ["u.s.", "us ", "usa", "federal reserve", "wall street", "s&p 500", "nasdaq", "washington"],
    "Europe": ["europe", "ecb", "eurozone", "uk ", "britain", "london", "germany", "france"],
    "Middle East": ["middle east", "saudi", "iran", "israel", "gaza", "red sea", "opec", "uae", "qatar"],
    "Asia-Pacific": ["china", "japan", "boj", "beijing", "tokyo", "taiwan", "singapore", "korea"],
}

ASSET_TAG_RULES = [
    (["oil", "crude", "opec", "refinery", "energy", "red sea", "shipping"], ["CL=F", "BZ=F", "RELIANCE.NS", "GC=F", "USDINR=X"]),
    (["natural gas", "lng"], ["NG=F", "CL=F"]),
    (["gold", "bullion", "safe haven", "geopolitical", "war", "sanction"], ["GC=F", "SI=F", "USDINR=X"]),
    (["silver"], ["SI=F", "GC=F"]),
    (["india", "nifty", "sensex", "rbi", "rupee", "sebi"], ["^NSEI", "^BSESN", "USDINR=X", "HDFCBANK.NS", "RELIANCE.NS"]),
    (["reliance"], ["RELIANCE.NS", "^NSEI"]),
    (["tcs", "infosys", "it services"], ["TCS.NS", "INFY.NS", "^NSEI"]),
    (["hdfc", "icici", "sbi", "bank"], ["HDFCBANK.NS", "ICICIBANK.NS", "SBIN.NS"]),
    (["fed", "federal reserve", "us inflation", "s&p", "nasdaq", "treasury"], ["^GSPC", "^IXIC", "AAPL", "MSFT", "GC=F"]),
    (["nvidia", "semiconductor", "chip", "ai"], ["NVDA", "MSFT", "AAPL", "^IXIC"]),
    (["bitcoin", "crypto", "ethereum", "blockchain"], ["BTC-USD", "ETH-USD", "SOL-USD"]),
]

POSITIVE_WORDS = {"rally", "surge", "growth", "ease", "easing", "cool", "rebound", "gain", "expansion", "strong", "boost"}
NEGATIVE_WORDS = {"crash", "fall", "drop", "sanction", "war", "disruption", "crisis", "hike", "slump", "recession", "inflation", "shortage", "conflict"}


def _clean_text(raw: str) -> str:
    txt = html.unescape(raw or "")
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt


def classify_news_item(headline: str, summary: str = "") -> Tuple[str, str, List[str], str]:
    """Classify news headline/summary into category, region, related assets, and conservative sentiment hint."""
    blob = f"{headline} {summary}".lower()

    category = "Economic Development"
    best_hits = 0
    for cat, kws in CATEGORY_KEYWORDS.items():
        hits = sum(1 for kw in kws if kw in blob)
        if hits > best_hits:
            best_hits = hits
            category = cat

    region = "Global"
    best_reg_hits = 0
    for reg, kws in REGION_KEYWORDS.items():
        hits = sum(1 for kw in kws if kw in blob)
        if hits > best_reg_hits:
            best_reg_hits = hits
            region = reg

    related: List[str] = []
    for kws, symbols in ASSET_TAG_RULES:
        if any(kw in blob for kw in kws):
            for sym in symbols:
                if sym not in related:
                    related.append(sym)
    if not related:
        related = ["^GSPC", "^NSEI", "GC=F"] if region == "India" else ["^GSPC", "GC=F"]

    tokens = set(re.findall(r"[a-z]+", blob))
    pos = len(tokens & POSITIVE_WORDS)
    neg = len(tokens & NEGATIVE_WORDS)
    if pos > neg:
        sentiment = "Constructive"
    elif neg > pos:
        sentiment = "Cautious / Risk-Off"
    else:
        sentiment = "Neutral / Mixed"

    return category, region, related[:6], sentiment


def fetch_gdelt_news(max_records: int = 20) -> Tuple[List[Dict], Optional[str]]:
    """Fetch recent global financial & geopolitical news from GDELT DOC 2.0 API."""
    query = '(economy OR inflation OR "central bank" OR "crude oil" OR sanctions OR earthquake OR "stock market" OR india)'
    try:
        resp = requests.get(
            "https://api.gdeltproject.org/api/v2/doc/doc",
            params={
                "query": f"{query} sourcelang:english",
                "mode": "ArtList",
                "maxrecords": str(max_records),
                "sort": "DateDesc",
                "format": "json",
            },
            headers={"User-Agent": "MARKETPULSE/1.0"},
            timeout=settings.request_timeout_seconds,
        )
        resp.raise_for_status()
        data = resp.json()
        articles = data.get("articles", []) or []
        items: List[Dict] = []
        for art in articles:
            title = _clean_text(art.get("title", ""))
            url = (art.get("url") or "").strip()
            if not title or not url:
                continue
            seendate = art.get("seendate") or ""
            published_iso = datetime.now(timezone.utc).isoformat()
            if len(seendate) >= 14:
                try:
                    dt = datetime.strptime(seendate[:14], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
                    published_iso = dt.isoformat()
                except Exception:
                    pass
            domain = art.get("domain") or "GDELT Source"
            category, region, related, sentiment = classify_news_item(title)
            if art.get("sourcecountry") == "India":
                region = "India"
            items.append(
                {
                    "headline": title,
                    "summary": f"Published via {domain}. Categorized under {category} ({region}).",
                    "category": category,
                    "region": region,
                    "published_at": published_iso,
                    "source_name": domain,
                    "source_url": url,
                    "related_assets": related,
                    "sentiment_hint": sentiment,
                }
            )
        return items, None if items else "GDELT returned no matching English articles."
    except Exception as exc:
        logger.warning("GDELT news fetch failed: %s", exc)
        return [], str(exc)


def fetch_rss_news(limit_per_feed: int = 10) -> Tuple[List[Dict], Optional[str]]:
    """Fetch recent headlines from public financial RSS feeds."""
    items: List[Dict] = []
    errors: List[str] = []

    for feed_label, feed_url in RSS_FEEDS:
        try:
            resp = requests.get(
                feed_url,
                headers={"User-Agent": "MARKETPULSE/1.0"},
                timeout=settings.request_timeout_seconds,
            )
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
            channel = root.find("channel")
            if channel is None:
                continue
            for item_el in channel.findall("item")[:limit_per_feed]:
                raw_title = _clean_text(item_el.findtext("title", ""))
                link = (item_el.findtext("link", "") or "").strip()
                desc = _clean_text(item_el.findtext("description", ""))
                pub_raw = (item_el.findtext("pubDate", "") or "").strip()
                source_el = item_el.find("source")
                source_name = _clean_text(source_el.text) if source_el is not None and source_el.text else feed_label

                if not raw_title or not link:
                    continue

                published_iso = datetime.now(timezone.utc).isoformat()
                if pub_raw:
                    try:
                        published_iso = parsedate_to_datetime(pub_raw).astimezone(timezone.utc).isoformat()
                    except Exception:
                        pass

                category, region, related, sentiment = classify_news_item(raw_title, desc)
                summary = desc if desc and len(desc) > 25 else f"Reported by {source_name} ({feed_label})."
                if len(summary) > 320:
                    summary = summary[:317] + "..."

                items.append(
                    {
                        "headline": raw_title,
                        "summary": summary,
                        "category": category,
                        "region": region,
                        "published_at": published_iso,
                        "source_name": source_name,
                        "source_url": link,
                        "related_assets": related,
                        "sentiment_hint": sentiment,
                    }
                )
        except Exception as exc:
            logger.warning("RSS feed error (%s): %s", feed_label, exc)
            errors.append(f"{feed_label}: {exc}")

    return items, "; ".join(errors) if errors and not items else None


def refresh_news_and_events(
    force: bool = False,
    db_path: Optional[Path] = None,
) -> Tuple[List[Dict], str, Optional[str]]:
    """
    Refresh news and global events from GDELT and RSS, caching in SQLite.
    Returns (news_items, status_label, error_msg).
    """
    existing = repo.list_news_items(limit=40, db_path=db_path)
    if not force and existing:
        try:
            newest_fetch = datetime.fromisoformat(existing[0]["fetched_at"].replace("Z", "+00:00"))
            age = (datetime.now(timezone.utc) - newest_fetch).total_seconds()
            if age < settings.news_cache_ttl_seconds:
                return existing, "Cached News Feed", None
        except Exception:
            pass

    all_fetched: List[Dict] = []
    errors: List[str] = []

    rss_items, rss_err = fetch_rss_news(limit_per_feed=10)
    if rss_items:
        all_fetched.extend(rss_items)
        repo.update_data_source_status(RSS_SOURCE, "OK", db_path=db_path)
    elif rss_err:
        errors.append(rss_err)
        repo.update_data_source_status(RSS_SOURCE, "ERROR", rss_err, db_path=db_path)

    gdelt_items, gdelt_err = fetch_gdelt_news(max_records=18)
    if gdelt_items:
        all_fetched.extend(gdelt_items)
        repo.update_data_source_status(GDELT_SOURCE, "OK", db_path=db_path)
    elif gdelt_err:
        errors.append(gdelt_err)
        repo.update_data_source_status(GDELT_SOURCE, "ERROR", gdelt_err, db_path=db_path)

    if all_fetched:
        repo.save_news_items(all_fetched, db_path=db_path)
        events = _derive_events_from_news(all_fetched)
        repo.save_global_events(events, db_path=db_path)
        refreshed = repo.list_news_items(limit=50, db_path=db_path)
        return refreshed, "Live External Feeds (RSS + GDELT)", "; ".join(errors) if errors else None

    if existing:
        return existing, "Cached News Feed (Live providers unavailable)", "; ".join(errors)

    return [], "Unavailable", "; ".join(errors) if errors else "No news feeds available."


def _derive_events_from_news(items: List[Dict]) -> List[Dict]:
    """Promote key macro/geopolitical/disaster/supply items into structured global_events records."""
    events: List[Dict] = []
    reason_map = {
        "Geopolitical": [
            "Risk sentiment & volatility shifts",
            "Potential sanctions or trade-route uncertainty",
            "Safe-haven demand considerations",
        ],
        "Natural Disaster": [
            "Localized infrastructure or commodity supply risk",
            "Regional insurance and utility cost sensitivity",
            "Temporary logistics disruption",
        ],
        "Economic Development": [
            "Interest-rate & discount-rate expectations",
            "Inflation outlook adjustments",
            "Cross-border currency & capital flow shifts",
        ],
        "Industrial & Supply": [
            "Supply uncertainty & production constraints",
            "Freight and transportation cost pressure",
            "Input-cost pass-through to consumer inflation",
        ],
    }
    for it in items[:20]:
        cat = it.get("category", "Economic Development")
        events.append(
            {
                "title": it["headline"][:220],
                "category": cat,
                "region": it.get("region", "Global"),
                "event_date": (it.get("published_at") or "")[:10] or datetime.now(timezone.utc).date().isoformat(),
                "summary": it.get("summary", ""),
                "affected_assets": it.get("related_assets", []),
                "transmission_notes": reason_map.get(cat, reason_map["Economic Development"]),
                "source_name": it.get("source_name", "External Feed"),
                "source_url": it.get("source_url", ""),
            }
        )
    return events
