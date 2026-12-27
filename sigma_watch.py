#!/usr/bin/env python3
"""Post new items from Sigma Coffee's 'The Library' Atom feed to a Discord webhook."""
import json, os, re, sys, time, urllib.request
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit, quote

FEED_URL = "https://sigmacoffee.co.uk/collections/thelibrary.atom"
REF_URL = "https://prz.io/"  # referral short link base; SIGMA_REF_ID is appended
WEBHOOK = os.environ.get("DISCORD_WEBHOOK_URL", "")
REF_ID = os.environ.get("SIGMA_REF_ID", "").strip()  # optional referral code (prz.io/<code>); unset = no referral
STATE = Path(__file__).with_name("seen.json")
NS = {"a": "http://www.w3.org/2005/Atom", "s": "http://jadedpixel.com/-/spec/shopify"}
UA = {"User-Agent": "Mozilla/5.0 (compatible; sigma-library-watcher/1.0)"}
MAX_FEED_BYTES = 5_000_000
WEBHOOK_HOSTS = {"discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com"}
IMAGE_HOSTS = {"cdn.shopify.com", "sigmacoffee.co.uk", "www.sigmacoffee.co.uk"}
EXCERPT_CHARS = 300
CURRENCY = {"GBP": "£", "EUR": "€", "USD": "$"}


def safe_url(url):
    """Only pass through https links on the shop's own domain; otherwise link the collection."""
    parts = urlsplit(url or "")
    if parts.scheme == "https" and parts.hostname in ("sigmacoffee.co.uk", "www.sigmacoffee.co.uk"):
        return url
    return "https://sigmacoffee.co.uk/collections/thelibrary"


def safe_image(url):
    """Only use https images from Shopify's CDN or the shop itself."""
    if url and url.startswith("//"):
        url = "https:" + url
    parts = urlsplit(url or "")
    if parts.scheme == "https" and parts.hostname in IMAGE_HOSTS:
        return url
    return None


class SummaryParser(HTMLParser):
    """Pull the first image and the plain text out of a Shopify feed summary."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.image = None
        self.text = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag == "img" and self.image is None:
            self.image = safe_image(dict(attrs).get("src"))
        elif tag in ("script", "style"):
            self._skip += 1
        elif tag in ("p", "br", "li", "tr", "div"):
            self.text.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.text.append(data)


def parse_summary(html):
    parser = SummaryParser()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:
        return None, ""
    text = re.sub(r"\s+", " ", "".join(parser.text)).strip()
    return parser.image, format_excerpt(text)


# Shopify puts "Vendor: … Type: … Price: 16.95" before the product description; it repeats the
# title and Price field, so drop it. Only matched at the very start, so other text is untouched.
FEED_HEADER = re.compile(r"^(?:Vendor:.{0,120}?)?(?:Type:.{0,120}?)?Price:\s*[\d.,]+\s*")
# Labels Sigma uses in descriptions; bolded, and the "Tastes Like" / "DETAILS" sections start new lines.
LABELS = ("Tastes Like", "Producer", "Farm", "Region", "Varietal", "Variety", "Process",
          "Processing", "Altitude", "Elevation", "Harvest", "Importer", "Origin")
LABEL_RE = re.compile(r"\s*\b(" + "|".join(LABELS) + r"):\s*")
MARKDOWN = re.compile(r"([\\*_~`|>\[\]])")


def format_excerpt(text):
    """Turn the summary's plain text into a short, readable Discord excerpt."""
    text = FEED_HEADER.sub("", text, count=1)
    if len(text) > EXCERPT_CHARS:
        text = text[:EXCERPT_CHARS].rsplit(" ", 1)[0].rstrip(",.;:") + "…"
    text = MARKDOWN.sub(r"\\\1", text)  # feed text can't add its own formatting or links

    head, sep, details = text.partition(" DETAILS ")
    if not sep and head.endswith(" DETAILS"):
        head = head[: -len(" DETAILS")]

    def label(m, joiner):
        return f"{joiner}**{m.group(1)}:** "

    head = LABEL_RE.sub(lambda m: label(m, "\n"), head).strip()
    if details:
        details = LABEL_RE.sub(lambda m: label(m, " · "), details).strip()
        details = details.removeprefix("· ").strip()
        head += "\n" + details
    return head


def format_price(amount, currency):
    symbol = CURRENCY.get(currency)
    return f"{symbol}{amount:.2f}" if symbol else f"{amount:.2f} {currency}".strip()


def parse_variants(entry):
    """Return (price text, list of option names) from the entry's <s:variant> elements."""
    prices, options = [], []
    for v in entry.findall("s:variant", NS):
        title = (v.findtext("a:title", default="", namespaces=NS)
                 or v.findtext("s:title", default="", namespaces=NS)).strip()
        if title and title != "Default Title" and title not in options:
            options.append(title)
        price = v.find("s:price", NS)
        if price is not None and price.text:
            try:
                prices.append((Decimal(price.text.strip()), price.get("currency", "")))
            except InvalidOperation:
                pass
    if not prices:
        return None, options
    low = min(prices)
    text = format_price(*low)
    if any(p[0] != low[0] for p in prices):
        text = "from " + text
    return text, options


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
        image, excerpt = parse_summary(e.findtext("a:summary", default="", namespaces=NS))
        price, options = parse_variants(e)
        entries.append({
            "id": e.findtext("a:id", default="", namespaces=NS),
            "title": e.findtext("a:title", default="(untitled)", namespaces=NS).strip(),
            "url": safe_url(link.get("href") if link is not None else None),
            "published": e.findtext("a:published", default=None, namespaces=NS),
            "image": image,
            "excerpt": excerpt,
            "price": price,
            "options": options,
        })
    return entries


def description(entry):
    """Embed text: headline, description excerpt, and a prz.io referral link if SIGMA_REF_ID is set."""
    text = "New in The Library ☕"
    if entry["excerpt"]:
        text += f"\n\n{entry['excerpt']}"
    if REF_ID:
        text += f"\n[Shop Sigma Coffee]({REF_URL}{quote(REF_ID, safe='')})"
    return text


def post(entry):
    embed = {
        "title": entry["title"][:256],
        "url": entry["url"],
        "description": description(entry)[:4096],
    }
    if entry["image"]:
        embed["thumbnail"] = {"url": entry["image"]}
    fields = []
    if entry["price"]:
        fields.append({"name": "Price", "value": entry["price"][:1024], "inline": True})
    if entry["options"]:
        fields.append({"name": "Options", "value": "\n".join(entry["options"])[:1024], "inline": True})
    if fields:
        embed["fields"] = fields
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
