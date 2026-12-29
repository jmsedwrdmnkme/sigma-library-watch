#!/usr/bin/env python3
"""Post new items from Sigma Coffee's 'The Library' Atom feed to a Discord webhook."""
import json, os, re, sys, time, urllib.request
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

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
EXCERPT_CHARS = 300      # normal excerpt length
MIN_EXCERPT_CHARS = 120  # shortest we'll trim excerpts to when fitting more items in a message
# Discord message components: https://docs.discord.com/developers/components/reference
SECTION, TEXT, THUMBNAIL, CONTAINER, COLLAPSIBLE = 9, 10, 11, 17, 24
IS_COMPONENTS_V2 = 1 << 15
MAX_ITEMS = 10          # items per Collapsible (also keeps us under 40 components per message)
MAX_TEXT_CHARS = 3800   # Discord allows 4000 characters of text per message; leaves room for the heading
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
    return parser.image, text


# Shopify puts "Vendor: … Type: … Price: 16.95" before the product description; it repeats the
# title and Price field, so drop it. Only matched at the very start, so other text is untouched.
FEED_HEADER = re.compile(r"^(?:Vendor:.{0,120}?)?(?:Type:.{0,120}?)?Price:\s*[\d.,]+\s*")
# Labels Sigma uses in descriptions; bolded, and the "Tastes Like" / "DETAILS" sections start new lines.
LABELS = ("Tastes Like", "Producer", "Farm", "Region", "Varietal", "Variety", "Process",
          "Processing", "Altitude", "Elevation", "Harvest", "Importer", "Origin")
LABEL_RE = re.compile(r"\s*\b(" + "|".join(LABELS) + r"):\s*")
# A lone "|" is harmless and Discord shows its backslash in link text, so only escape "||" (spoilers).
MARKDOWN = re.compile(r"([\\*_~`>\[\]]|\|(?=\|)|(?<=\|)\|)")


def format_excerpt(text, limit=EXCERPT_CHARS):
    """Turn the summary's plain text into a short, readable Discord excerpt."""
    text = FEED_HEADER.sub("", text, count=1)
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(",.;:") + "…"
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
        image, summary = parse_summary(e.findtext("a:summary", default="", namespaces=NS))
        price, options = parse_variants(e)
        entries.append({
            "id": e.findtext("a:id", default="", namespaces=NS),
            "title": e.findtext("a:title", default="", namespaces=NS).strip() or "(untitled)",
            "url": safe_url(link.get("href") if link is not None else None),
            "image": image,
            "summary": summary,
            "price": price,
            "options": options,
        })
    return entries


def clip(text, limit):
    return text if len(text) <= limit else text[: limit - 1] + "…"


def escape(text):
    return MARKDOWN.sub(r"\\\1", text)


def item_text(entry, limit):
    """Markdown shown when an item is expanded; the title and price are already on its row."""
    parts = []
    excerpt = format_excerpt(entry["summary"], limit)
    if excerpt:
        parts.append(excerpt)
    if entry["options"]:
        parts.append(f"**Options:** {escape(clip(' · '.join(entry['options']), 500))}")
    url = quote(entry["url"], safe=":/?&=#%+,;@~")  # escape brackets etc. that would end the link early
    parts.append(f"[View product]({url})")
    return "\n".join(parts)


def fits(entries, limit):
    return sum(len(item_text(e, limit)) for e in entries) <= MAX_TEXT_CHARS


def build_item(entry, limit):
    """One collapsed row: title and price, expanding to the full details."""
    body = {"type": TEXT, "content": item_text(entry, limit)}
    if entry["image"]:
        body = {"type": SECTION, "components": [body],
                "accessory": {"type": THUMBNAIL, "media": {"url": entry["image"]}}}
    item = {"label": clip(entry["title"], 100), "components": [body]}
    if entry["price"]:
        item["description"] = clip(entry["price"], 100)
    return item


def batches(entries):
    """Split entries into groups that each fit in one Discord message, trimming excerpts if needed."""
    batch = []
    for e in entries:
        if batch and (len(batch) == MAX_ITEMS or not fits(batch + [e], MIN_EXCERPT_CHARS)):
            yield batch
            batch = []
        batch.append(e)
    if batch:
        yield batch


def build_message(entries):
    # Longest excerpt length at which the whole batch fits
    limit = next((n for n in range(EXCERPT_CHARS, MIN_EXCERPT_CHARS, -10) if fits(entries, n)),
                 MIN_EXCERPT_CHARS)
    count = f"{len(entries)} new item{'' if len(entries) == 1 else 's'}"
    heading = f"**{count} in The Library ☕**"
    if REF_ID:
        heading += f"\n[Shop Sigma Coffee]({REF_URL}{quote(REF_ID, safe='')})"
    return {
        "flags": IS_COMPONENTS_V2,
        "components": [{"type": CONTAINER, "components": [
            {"type": TEXT, "content": heading},
            {"type": COLLAPSIBLE, "items": [build_item(e, limit) for e in entries]},
        ]}],
        # never let feed text ping @everyone/@here/roles/users
        "allowed_mentions": {"parse": []},
    }


def post_url():
    """Webhook URL with with_components=true, without which Discord ignores the components."""
    parts = urlsplit(WEBHOOK)
    query = dict(parse_qsl(parts.query)) | {"with_components": "true"}
    return urlunsplit(parts._replace(query=urlencode(query)))


def post(entries):
    req = urllib.request.Request(
        post_url(), data=json.dumps(build_message(entries)).encode(),
        headers={"Content-Type": "application/json", **UA},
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

    for batch in batches(new[::-1]):  # oldest first; usually everything fits in one message
        post(batch)
        seen.update(e["id"] for e in batch)
        save(seen)           # save after each message, so a failure doesn't cause reposts
        for e in batch:
            print("Posted:", e["title"])
        time.sleep(2)        # stay well under Discord's webhook rate limit


if __name__ == "__main__":
    main()
