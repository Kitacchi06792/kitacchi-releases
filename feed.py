"""Turn public, verified KitacchiTL Patreon releases into RSS 2.0."""
import argparse
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener
from xml.etree import ElementTree as ET

API = "https://www.patreon.com/api/oauth2/v2/"
PROFILE = "https://www.patreon.com/KitacchiTL"
FEED = "https://kitacchi06792.github.io/kitacchi-releases/feed.xml"
SERIES = {
    "dps": "Divine Pet Supplier",
    "copw": "Chronicles of Primordial Wars",
    "qingshan": "Qingshan",
    "18loh": "The Eighteen Levels of Hell: Lying Is Forbidden Here",
}
TITLE = re.compile(r"^(dps|copw|qingshan|18loh)\s*[-:–—]?\s+(?:chapter|ch\.?)\s*([0-9]+(?:\.[0-9]+)?[AB]?)(?=\s*(?:$|[:.\-–—]))", re.I)
POST_PATH = re.compile(r"^/(?:kitacchitl/)?posts/[A-Za-z0-9_-]+$", re.I)
ATOM = "http://www.w3.org/2005/Atom"
ET.register_namespace("atom", ATOM)

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def find_campaign(token, opener):
    """Match the campaign's public URL, never fall back to an unrelated account."""
    request = Request(
        API + "campaigns?" + urlencode({"fields[campaign]": "url,vanity"}),
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    with opener.open(request, timeout=25) as response:
        payload = json.load(response)
    found = []
    for item in payload.get("data", []):
        if item.get("type") != "campaign":
            continue
        a = item.get("attributes") or {}
        page = urlsplit(a.get("url") or "")
        vanity = (a.get("vanity") or "").casefold()
        path = page.path.strip("/").casefold()
        if page.scheme == "https" and page.netloc.casefold() in ("www.patreon.com", "patreon.com"):
            if path in ("kitacchitl", "c/kitacchitl") or vanity == "kitacchitl":
                found.append(str(item.get("id", "")))
    if len(found) != 1:
        raise ValueError("Could not uniquely verify the KitacchiTL Patreon campaign.")
    return found[0]

def get_posts(token, campaign):
    """Read only documented post metadata; never fetch bodies or member data."""
    opener = build_opener(NoRedirect)
    campaign = campaign or find_campaign(token, opener)
    if not re.fullmatch(r"[0-9]+", campaign):
        raise ValueError("Set PATREON_CAMPAIGN_ID to a numeric campaign ID.")
    endpoint = f"/api/oauth2/v2/campaigns/{campaign}/posts"
    url = API + f"campaigns/{campaign}/posts?" + urlencode({
        "fields[post]": "title,url,published_at,is_public",
        "page[count]": "50",
    })
    seen = set()
    posts = []
    while url:
        u = urlsplit(url)
        if (u.scheme, u.netloc, u.path) != ("https", "www.patreon.com", endpoint) or url in seen or len(seen) >= 80:
            raise ValueError("Patreon pagination failed validation; keep the previous feed.")
        seen.add(url)
        req = Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
        with opener.open(req, timeout=25) as response:
            data = json.load(response)
        if not isinstance(data.get("data"), list):
            raise ValueError("Patreon returned an unexpected response; keep the previous feed.")
        posts.extend(data["data"])
        onward = (data.get("links") or {}).get("next")
        url = urljoin(url, onward) if onward else None
    return posts

def iso(s):
    date = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if date.tzinfo is None:
        raise ValueError("Publication time must specify a timezone.")
    return date.astimezone(timezone.utc)

def clean_post_url(raw, post_id):
    if not isinstance(raw, str) or not raw:
        return None
    parsed = urlsplit(urljoin(PROFILE + "/", raw))
    if parsed.scheme != "https" or parsed.netloc.lower() not in ("www.patreon.com", "patreon.com"):
        return None
    path = parsed.path.rstrip("/")
    if not POST_PATH.fullmatch(path) or not re.search(rf"(?:/|-){re.escape(post_id)}$", path):
        return None
    return "https://www.patreon.com" + path

def chapter_id(raw):
    number, dot, suffix = raw.partition(".")
    match = re.fullmatch(r"([0-9]+)([AB]?)", suffix if dot else number, re.I)
    if dot:
        return f"{int(number)}.{int(match[1])}{match[2].upper()}"
    return f"{int(match[1])}{match[2].upper()}"

def visibility_stamp(page, post_id):
    """Extract only this signed-out post's visibility timestamp from its metadata."""
    # The page embeds the same JSON in escaped Next.js script strings.
    page = re.sub(r'\\+(?=")', '', page)
    prefix = r'"id":"'+re.escape(post_id)+r'","type":"post","attributes":\{'
    if not re.fullmatch(r"[0-9]+", post_id):
        raise ValueError("Invalid Patreon post ID.")
    values = set()
    for m in re.finditer(prefix, page):
        header = page[m.end():m.end()+3500]
        stamp = re.match(
            r'^"attachments_preview_metadata":.*?,"change_visibility_at":(null|"[^"]+")'
            r'.*?,"current_user_can_view":(true|false)', header, re.S,
        )
        if stamp:
            if stamp[2] != "true":
                raise ValueError(f"Patreon post {post_id} is not readable signed out.")
            values.add(json.loads(stamp[1]))
    if len(values) != 1:
        raise ValueError(f"Could not verify the public release date for Patreon post {post_id}.")
    value = values.pop()
    return iso(value) if value is not None else None

def dated_posts(posts, config):
    """Use the scheduled public unlock when present, without sending credentials."""
    overrides = config.get("verified_public_release_dates", {})
    codes = set(config.get("series", []))
    def date_post(post):
        attrs = post.get("attributes") or {}
        m = TITLE.match((attrs.get("title") or "").strip())
        post_id = str(post.get("id", ""))
        if post.get("type") != "post" or attrs.get("is_public") is not True or not m or m[1].lower() not in codes:
            return post
        url = clean_post_url(attrs.get("url"), post_id)
        if not url or not re.fullmatch(r"[0-9]+", post_id) or not attrs.get("published_at"):
            return post
        if post_id in overrides:
            unlocked = iso(overrides[post_id])
        else:
            # Anonymous, fixed-host request. Never forward the creator token or follow redirects.
            request = Request(url, headers={"Accept": "text/html", "User-Agent": "Mozilla/5.0"})
            opener = build_opener(NoRedirect)
            with opener.open(request, timeout=20) as response:
                page = response.read(8_000_001)
            if len(page) > 8_000_000:
                raise ValueError(f"Patreon post {post_id} exceeded the metadata page limit.")
            unlocked = visibility_stamp(page.decode("utf-8"), post_id)
        published = iso(attrs["published_at"])
        if unlocked is not None and unlocked < published:
            raise ValueError(f"Patreon post {post_id} has inconsistent release dates.")
        return {**post, "attributes": {**attrs, "public_release_at": (unlocked or published).isoformat()}}
    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(date_post, posts))

def select(posts, config, now):
    cutoff = iso(config["start_at"]) if config.get("start_at") else None
    pilots = set(map(str, config.get("pilot_post_ids", [])))
    approved_series = set(config.get("series", []))
    if not approved_series <= SERIES.keys():
        raise ValueError("Unrecognized series code in feed configuration.")
    picks = []
    for post in posts:
        attrs = post.get("attributes") or {}
        if post.get("type") != "post" or attrs.get("is_public") is not True:
            continue
        matched = TITLE.match((attrs.get("title") or "").strip())
        if not matched:
            continue
        code = matched[1].lower()
        if code not in approved_series:
            continue
        p_id = str(post.get("id", ""))
        if not p_id.isascii() or not p_id.isdecimal() or not attrs.get("published_at"):
            continue
        when = iso(attrs.get("public_release_at") or attrs["published_at"])
        if when > now or (p_id not in pilots and (cutoff is None or when < cutoff)):
            continue
        url = clean_post_url(attrs.get("url"), p_id)
        if url:
            picks.append((when, p_id, code, chapter_id(matched[2]), url))
    picks.sort(key=lambda p: (p[0], int(p[1])), reverse=True)
    seen, chapters, result = set(), set(), []
    for pick in picks:
        _, post_id, series, chapter, _ = pick
        if post_id not in seen and (series, chapter) not in chapters:
            result.append(pick)
            seen.add(post_id)
            chapters.add((series, chapter))
    return result[:100]

def render(items):
    root = ET.Element("rss", version="2.0")
    channel = ET.SubElement(root, "channel")
    ET.SubElement(channel, "title").text = "Kitacchi TL - Public Chapter Releases"
    ET.SubElement(channel, "link").text = PROFILE
    ET.SubElement(channel, "description").text = "Public Patreon chapter releases from Kitacchi TL."
    ET.SubElement(channel, "language").text = "en"
    ET.SubElement(channel, f"{{{ATOM}}}link", href=FEED, rel="self", type="application/rss+xml")
    if items:
        ET.SubElement(channel, "lastBuildDate").text = format_datetime(items[0][0], usegmt=True)
    for when, post_id, series, chapter, url in items:
        item = ET.SubElement(channel, "item")
        name = SERIES[series]
        ET.SubElement(item, "title").text = f"{name} - Chapter {chapter}"
        ET.SubElement(item, "link").text = url
        ET.SubElement(item, "guid", isPermaLink="false").text = f"patreon:post:{post_id}"
        ET.SubElement(item, "pubDate").text = format_datetime(when, usegmt=True)
        ET.SubElement(item, "description").text = f"Public release of {name}, Chapter {chapter}."
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture", type=Path, help="Use local public-metadata fixtures instead of Patreon")
    parser.add_argument("--config", type=Path, default=Path("release-config.json"))
    parser.add_argument("--out", type=Path, default=Path("public/feed.xml"))
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    token = os.getenv("PATREON_CREATOR_TOKEN")
    gated = bool(config.get("pilot_post_ids") or config.get("start_at"))
    now = datetime.now(timezone.utc)
    if args.fixture:
        posts = json.loads(args.fixture.read_text(encoding="utf-8"))
    elif token:
        posts = dated_posts(get_posts(token, os.getenv("PATREON_CAMPAIGN_ID", "")), config)
        if not gated:
            probe = select(posts, {"series":config["series"], "start_at":"2000-01-01T00:00:00Z"}, now)
            print(f"Authenticated Kitacchi TL Patreon API; {len(probe)} eligible public releases (up to 100). No releases published during this check.")
            for when, post_id, code, chapter, url in probe[:5]:
                print(f"Public candidate: {SERIES[code]} Chapter {chapter}, {when.isoformat()}, {url}")
    elif gated:
        raise SystemExit("PATREON_CREATOR_TOKEN is not configured; the last good feed remains published.")
    else:
        posts = []
    items = select(posts, config, now)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(render(items))
    print(f"Generated RSS with {len(items)} eligible releases.")

if __name__ == "__main__":
    main()
