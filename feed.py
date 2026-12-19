"""Turn public, verified KitacchiTL Patreon releases into RSS 2.0."""
import argparse
import json
import os
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from email.utils import format_datetime, parsedate_to_datetime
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
DC = "http://purl.org/dc/elements/1.1/"
STATE_PREFIX = "kitacchi-first-public-v1 "
IST = ZoneInfo("Asia/Kolkata")
ET.register_namespace("atom", ATOM)
ET.register_namespace("dc", DC)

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

def previous_public_dates(xml, now):
    """Read stable public-only dates from the last successfully deployed feed."""
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    root = ET.fromstring(xml, parser=parser)
    channel = root.find("channel")
    if root.tag != "rss" or channel is None or channel.findtext("title") != "Kitacchi TL - Public Chapter Releases":
        raise ValueError("Previous feed failed validation; keep the last deployment.")
    state = [node.text for node in channel if node.tag is ET.Comment
             and (node.text or "").startswith(STATE_PREFIX)]
    if len(state) > 1:
        raise ValueError("Duplicate previous-feed date state.")
    if state:
        raw = json.loads(state[0][len(STATE_PREFIX):])
        if not isinstance(raw, dict):
            raise ValueError("Malformed previous-feed date state.")
        result = {key: datetime.fromisoformat(value.replace("Z", "+00:00")) for key, value in raw.items()
                  if re.fullmatch(r"[0-9]+", key) and isinstance(value, str)}
        if len(result) != len(raw) or any(when.tzinfo is None or when > now for when in result.values()):
            raise ValueError("Invalid previous-feed date state.")
        return result
    # Migration from the existing feed, before this state was written.
    result = {}
    for item in channel.findall("item"):
        name, sep, chapter = (item.findtext("title") or "").rpartition(" - Chapter ")
        if not sep or name not in SERIES.values() or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?[AB]?", chapter):
            continue
        link = item.findtext("link") or ""
        match = re.search(r"(?:/|-)([0-9]+)$", link)
        if not match or clean_post_url(link, match[1]) != link:
            raise ValueError("Invalid DPS link in previous feed.")
        when = parsedate_to_datetime(item.findtext("pubDate"))
        if when.tzinfo is None or when > now:
            raise ValueError("Invalid DPS date in previous feed.")
        result[match[1]] = when
    if not result:
        raise ValueError("Previous feed has no chapter dates to migrate.")
    return result

def fetch_previous_feed():
    request = Request(FEED, headers={"Accept": "application/rss+xml, application/xml",
                                    "Cache-Control": "no-cache"})
    with build_opener(NoRedirect).open(request, timeout=25) as response:
        body = response.read(4_000_001)
    if len(body) > 4_000_000:
        raise ValueError("Previous RSS feed is unexpectedly large.")
    return body

def select(posts, config, now, first_public=None):
    cutoff = iso(config["start_at"]) if config.get("start_at") else None
    pilots = set(map(str, config.get("pilot_post_ids", [])))
    approved_series = set(config.get("series", []))
    public_dates = {str(k): iso(v) for k, v in config.get("verified_public_release_dates", {}).items()}
    corrections = {str(k): iso(v).astimezone(IST)
                   for k, v in config.get("corrected_public_release_dates", {}).items()}
    dps_schedule = {chapter_id(k): iso(v) for k, v in config.get("dps_public_release_schedule", {}).items()}
    require_dps_date = "dps_public_release_schedule" in config
    auto_from = config.get("dps_auto_from_chapter")
    if auto_from is not None and (type(auto_from) is not int or auto_from < 1 or first_public is None):
        raise ValueError("Automatic DPS dates require a positive chapter number and loaded state.")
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
        chapter = chapter_id(matched[2])
        # Preserve issued dates. New public releases use their first observed IST time.
        published = iso(attrs["published_at"])
        prior = first_public.get(p_id) if auto_from is not None else None
        when = corrections.get(p_id, prior if prior is not None else public_dates.get(p_id))
        automatic = False
        if when is None:
            if code == "dps":
                when = dps_schedule.get(chapter)
                automatic = (when is None and auto_from is not None
                             and int(re.match(r"[0-9]+", chapter)[0]) >= auto_from)
                if when is None and not automatic and require_dps_date:
                    continue
            else:
                automatic = auto_from is not None
            if automatic:
                if published > now:
                    continue
                when = now.astimezone(IST)
            if when is None:
                when = published
        if when < published:
            raise ValueError(f"Public unlock precedes original publication for post {p_id}.")
        if when > now or (p_id not in pilots and (cutoff is None or when < cutoff)):
            continue
        url = clean_post_url(attrs.get("url"), p_id)
        if url:
            if first_public is not None:
                if p_id in corrections:
                    first_public[p_id] = when
                elif automatic:
                    first_public.setdefault(p_id, when)
            picks.append((when, p_id, code, chapter, url))
    picks.sort(key=lambda p: (p[0], int(p[1])), reverse=True)
    seen, chapters, result = set(), set(), []
    for pick in picks:
        _, post_id, series, chapter, _ = pick
        if post_id not in seen and (series, chapter) not in chapters:
            result.append(pick)
            seen.add(post_id)
            chapters.add((series, chapter))
    return result[:100]

def render(items, first_public=None):
    root = ET.Element("rss", version="2.0")
    channel = ET.SubElement(root, "channel")
    ET.SubElement(channel, "title").text = "Kitacchi TL - Public Chapter Releases"
    ET.SubElement(channel, "link").text = "https://www.patreon.com/cw/KitacchiTL"
    ET.SubElement(channel, "description").text = "English chapter releases from Kitacchi TL: Divine Pet Supplier, Chronicles of Primordial Wars, and Qingshan. Read the public chapters on Patreon without signing in."
    ET.SubElement(channel, "language").text = "en"
    ET.SubElement(channel, f"{{{ATOM}}}link", href=FEED, rel="self", type="application/rss+xml")
    if items:
        ET.SubElement(channel, "pubDate").text = format_datetime(items[0][0], usegmt=items[0][0].utcoffset() == timedelta(0))
    if first_public is not None:
        # Publish date memory atomically with RSS; XML readers ignore comments.
        dates = {post_id: stamp.isoformat() for post_id, stamp in first_public.items()}
        channel.append(ET.Comment(STATE_PREFIX + json.dumps(dates, sort_keys=True, separators=(",", ":"))))
    for when, post_id, series, chapter, url in items:
        item = ET.SubElement(channel, "item")
        name = SERIES[series]
        ET.SubElement(item, "title").text = f"{name} - Chapter {chapter}"
        ET.SubElement(item, f"{{{DC}}}creator").text = "Kitacchi TL"
        ET.SubElement(item, "link").text = url
        ET.SubElement(item, "guid", isPermaLink="true").text = url
        ET.SubElement(item, "pubDate").text = format_datetime(when, usegmt=when.utcoffset() == timedelta(0))
        ET.SubElement(item, "description").text = f"Read {name}, Chapter {chapter}, free on Patreon."
    ET.indent(root)
    xml = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    # Novel Updates requests CDATA for this fixed creator value.
    return xml.replace(
        b"<dc:creator>Kitacchi TL</dc:creator>",
        b"<dc:creator><![CDATA[Kitacchi TL]]></dc:creator>",
    ) + b"\n"

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture", type=Path, help="Use local public-metadata fixtures instead of Patreon")
    parser.add_argument("--config", type=Path, default=Path("release-config.json"))
    parser.add_argument("--previous-feed", type=Path, help="Read previous RSS from a file for a local test")
    parser.add_argument("--out", type=Path, default=Path("public/feed.xml"))
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    token = os.getenv("PATREON_CREATOR_TOKEN")
    gated = bool(config.get("pilot_post_ids") or config.get("start_at"))
    now = datetime.now(timezone.utc)
    if args.fixture:
        posts = json.loads(args.fixture.read_text(encoding="utf-8"))
    elif token:
        posts = get_posts(token, os.getenv("PATREON_CAMPAIGN_ID", ""))
        if not gated:
            probe = select(posts, {"series":config["series"], "start_at":"2000-01-01T00:00:00Z"}, now)
            print(f"Authenticated Kitacchi TL Patreon API; {len(probe)} eligible public releases. No releases published during this check.")
            for when, post_id, code, chapter, url in probe[:5]:
                print(f"Public candidate: {SERIES[code]} Chapter {chapter}, {when.isoformat()}, {url}")
    elif gated:
        raise SystemExit("PATREON_CREATOR_TOKEN is not configured; the last good feed remains published.")
    else:
        posts = []
    state = None
    if config.get("dps_auto_from_chapter") is not None:
        if args.fixture and not args.previous_feed:
            parser.error("--previous-feed is required with an automatic DPS fixture")
        prior = args.previous_feed.read_bytes() if args.previous_feed else fetch_previous_feed()
        state = previous_public_dates(prior, now)
    items = select(posts, config, now, state)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(render(items, state))
    print(f"Generated RSS with {len(items)} eligible releases.")

if __name__ == "__main__":
    main()
