import unittest
from datetime import datetime, timezone
from xml.etree import ElementTree as ET
from feed import select, render

NOW = datetime(2027, 1, 1, tzinfo=timezone.utc)

def post(id, title="DPS Chapter 2", public=True, date="2026-12-17T02:00:00Z", url=None):
    return {"type": "post", "id": str(id), "attributes": {
        "title": title, "is_public": public, "published_at": date,
        "url": url or f"/KitacchiTL/posts/dps-chapter-{id}?collection=123",
    }}

class FeedTests(unittest.TestCase):
    def test_empty_is_safe_and_valid(self):
        self.assertEqual(select([post(123)], {"series": ["dps"]}, NOW), [])
        self.assertEqual(ET.fromstring(render([])).findall("channel/item"), [])

    def test_pilot_filters_locked_unknown_and_other_series(self):
        records = [post(101, "DPS Chapter 01"), post(102, public=False),
                   post(103, public=None), post(104, "Qingshan Chapter 3"),
                   post(105), post(106, "DPS Announcement")]
        result = select(records, {"series":["dps"], "pilot_post_ids":["101","102","103","104","106"]}, NOW)
        root = ET.fromstring(render(result))
        items = root.findall("channel/item")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].findtext("title"), "Divine Pet Supplier - Chapter 1")
        self.assertEqual(items[0].findtext("guid"), items[0].findtext("link"))
        self.assertEqual(items[0].find("guid").get("isPermaLink"), "true")
        self.assertNotIn("?", items[0].findtext("link"))

    def test_every_release_has_novel_updates_creator(self):
        records = [post(101), post(102, "COPW Chapter 3"), post(103, "Qingshan Chapter 4")]
        result = select(records, {
            "series": ["dps", "copw", "qingshan"], "start_at": "2026-12-16T00:00:00Z",
        }, NOW)
        xml = render(result)
        items = ET.fromstring(xml).findall("channel/item")
        self.assertEqual(len(items), 3)
        for item in items:
            creators = item.findall("{http://purl.org/dc/elements/1.1/}creator")
            self.assertEqual([creator.text for creator in creators], ["Kitacchi TL"])
        self.assertEqual(xml.count(b"<dc:creator><![CDATA[Kitacchi TL]]></dc:creator>"), 3)

    def test_cutoff_dedupe_date_sort_and_host(self):
        records = [post(101, "COPW Chapter 2", date="2026-12-17T12:00:00+05:30"),
                   post(102, "COPW Chapter 2", date="2026-12-17T02:00:00Z"),
                   post(98, "COPW Chapter 3", date="2026-12-16T02:00:00Z"),
                   post(97, "COPW Chapter 4", date="2027-12-17T02:00:00Z"),
                   post(96, "COPW Chapter 5", url="https://example.com/posts/chapter-96"),
                   post(95, "COPW Chapter 6", url="https://www.patreon.com/posts/chapter-999"),
                   post(94, "COPW Chapter 7", url="https://www.patreon.com/OtherUser/posts/chapter-94"),
                   post(112, "DPS Chapter 12A", date="2026-12-17T02:00:00Z")]
        config = {"series":["copw", "dps"], "start_at":"2026-12-17T00:00:00Z"}
        result = select(records, config, NOW)
        self.assertEqual([r[1] for r in result], ["101","112"])
        xml = ET.fromstring(render(result))
        self.assertEqual(xml.findtext("channel/item/pubDate"), "Thu, 17 Dec 2026 06:30:00 GMT")
        self.assertEqual(xml.findall("channel/item")[1].findtext("title"), "Divine Pet Supplier - Chapter 12A")

    def test_public_unlock_controls_cutoff_and_rss_date(self):
        records = [post(101, "COPW Chapter 10", date="2026-12-07T10:49:06Z"),
                   post(102, "COPW Chapter 11", public=False)]
        cfg = {"series":["copw"], "start_at":"2026-12-10T00:00:00Z",
               "verified_public_release_dates":{"101":"2026-12-11T15:30:00Z","102":"2026-12-18T00:00:00Z"}}
        items = ET.fromstring(render(select(records, cfg, NOW))).findall("channel/item")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].findtext("pubDate"), "Fri, 11 Dec 2026 15:30:00 GMT")
        cfg["start_at"] = "2026-12-17T04:07:31Z"
        self.assertEqual(select(records, cfg, NOW), [])
        cfg["pilot_post_ids"] = ["101"]
        self.assertEqual(len(select(records, cfg, NOW)), 1)

    def test_manual_dps_schedule_keeps_backfill_and_skips_locked_future_and_unlisted(self):
        now = datetime(2026, 12, 18, 16, 30, tzinfo=timezone.utc)
        published = "2026-12-07T11:00:00Z"
        records = [
            post(101, "DPS Chapter 25", date=published),
            post(102, "DPS Chapter 26", date=published),
            post(103, "DPS Chapter 27", date=published),
            post(104, "DPS Chapter 28", date=published, public=False),
            post(105, "DPS Chapter 29", date=published),
            post(106, "COPW Chapter 30", date=published),
        ]
        cfg = {"series": ["dps", "copw"], "start_at": "2000-01-01T00:00:00Z",
               "verified_public_release_dates": {"101": "2026-12-18T03:30:00Z"},
               "dps_public_release_schedule": {
                   "26": "2026-12-18T21:00:00+05:30",
                   "27": "2026-12-19T09:00:00+05:30",
                   "28": "2026-12-18T09:00:00+05:30",
               }}
        items = ET.fromstring(render(select(records, cfg, now))).findall("channel/item")
        self.assertEqual([i.findtext("title") for i in items], [
            "Divine Pet Supplier - Chapter 26", "Divine Pet Supplier - Chapter 25",
            "Chronicles of Primordial Wars - Chapter 30",
        ])
        self.assertEqual(items[0].findtext("pubDate"), "Fri, 18 Dec 2026 15:30:00 GMT")
        self.assertEqual(items[0].findtext("guid"), items[0].findtext("link"))
        self.assertEqual(items[2].findtext("pubDate"), "Mon, 07 Dec 2026 11:00:00 GMT")

    def test_feed_caps_sorted_unique_eligible_releases_at_100(self):
        records = [post(1000 + n, f"COPW Chapter {n}") for n in range(1, 103)]
        records.extend([
            post(999, "COPW Chapter 1", date="2026-12-18T02:00:00Z"),
            post(2000, "COPW Chapter 102"),
            post(2001, "COPW Chapter 103", public=False),
        ])
        cfg = {"series": ["copw"], "start_at": "2000-01-01T00:00:00Z"}
        items = ET.fromstring(render(select(records, cfg, NOW))).findall("channel/item")
        numbers = [int(item.findtext("title").split()[-1]) for item in items]
        self.assertEqual(numbers, [1, *range(102, 3, -1)])

if __name__ == "__main__":
    unittest.main()
