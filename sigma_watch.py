#!/usr/bin/env python3
"""Post new items from Sigma Coffee's 'The Library' Atom feed to a Discord webhook."""
import json, os, sys, time, urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

FEED_URL = "https://sigmacoffee.co.uk/collections/thelibrary.atom"
WEBHOOK = os.environ.get("DISCORD_WEBHOOK_URL", "")
REF_ID = os.environ.get("SIGMA_REF_ID", "").strip()  # optional LoyaltyLion referral ID; unset = no referral
STATE = Path(__file__).with_name("seen.json")
NS = {"a": "http://www.w3.org/2005/Atom"}
UA = {"User-Agent": "Mozilla/5.0 (compatible; sigma-library-watcher/1.0)"}
MAX_FEED_BYTES = 5_000_000
WEBHOOK_HOSTS = {"discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com"}


def safe_url(url):
    """Only pass through https links on the shop's own domain; otherwise link the collection."""
    parts = urlsplit(url or "")
    if parts.scheme == "https" and parts.hostname in ("sigmacoffee.co.uk", "www.sigmacoffee.co.uk"):
        return url
    return "https://sigmacoffee.co.uk/collections/thelibrary"


def check_webhook():
    parts = urlsplit(WEBHOOK)
    if not (parts.scheme == "https" and parts.hostname in WEBHOOK_HOSTS
            and parts.path.startswith("/api/webhooks/")):
        sys.exit("DISCORD_WEBHOOK_URL is missing or is not a Discord webhook URL.")


def fetch_entries():
    req = urllib.request.Request(FEED_URL, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read(MAX_FEED_BYTES + 1)
    if len(data) > MAX_FEED_BYTES:
        raise ValueError("Feed response is unexpectedly large; refusing to parse.")
    root = ET.fromstring(data)
    entries = []
    for e in root.findall("a:entry", NS):
        link = e.find("a:link[@rel='alternate']", NS)
        if link is None:
            link = e.find("a:link", NS)
        entries.append({
            "id": e.findtext("a:id", default="", namespaces=NS),
            "title": e.findtext("a:title", default="(untitled)", namespaces=NS).strip(),
            "url": safe_url(link.get("href") if link is not None else None),
            "published": e.findtext("a:published", default=None, namespaces=NS),
        })
    return entries


def with_ref(url):
    """Add ll_ref_id to a sigmacoffee.co.uk URL, keeping any existing query params."""
    if not REF_ID:
        return url
    parts = urlsplit(url)
    if not parts.netloc.endswith("sigmacoffee.co.uk"):
        return url
    query = [(k, v) for k, v in parse_qsl(parts.query) if k != "ll_ref_id"]
    query.append(("ll_ref_id", REF_ID))
    return urlunsplit(parts._replace(query=urlencode(query)))


def post(entry):
    embed = {
        "title": entry["title"][:256],
        "url": with_ref(entry["url"]),
        "description": "New in The Library ☕",
    }
    if entry["published"]:
        embed["timestamp"] = entry["published"]
    # allowed_mentions: never let feed text ping @everyone/@here/roles/users
    body = json.dumps({"embeds": [embed], "allowed_mentions": {"parse": []}}).encode()
    req = urllib.request.Request(
        WEBHOOK, data=body, headers={"Content-Type": "application/json", **UA}
    )
    with urllib.request.urlopen(req, timeout=30):
        pass


def save(seen):
    STATE.write_text(json.dumps(sorted(seen), indent=1) + "\n")


def main():
    check_webhook()
    entries = fetch_entries()
    print(f"Feed contains {len(entries)} items.")

    if not STATE.exists():
        save({e["id"] for e in entries})
        print("First run: recorded existing items without posting.")
        return

    seen = set(json.loads(STATE.read_text()))
    new = [e for e in entries if e["id"] not in seen]
    print(f"{len(new)} new item(s).")

    for e in reversed(new):  # oldest first
        post(e)
        seen.add(e["id"])
        save(seen)           # save after each post, so a failure doesn't cause reposts
        print("Posted:", e["title"])
        time.sleep(2)        # stay well under Discord's webhook rate limit


if __name__ == "__main__":
    main()
