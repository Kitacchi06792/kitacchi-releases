import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from feed import IST, select, render, previous_public_dates

UTC = timezone.utc
NOW = datetime(2026, 12, 19, 16, 0, tzinfo=UTC)

def row(post_id, chapter, is_public=True, published="2026-12-08T00:00:00Z"):
    return {"type": "post", "id": str(post_id), "attributes": {
        "is_public": is_public, "published_at": published,
        "url": f"/KitacchiTL/posts/dps-chapter-{chapter}-{post_id}",
        "title": f"DPS Chapter {chapter}",
    }}

def config():
    return {"series": ["dps"], "start_at": "2000-01-01T00:00:00Z",
            "dps_auto_from_chapter": 28,
            "dps_public_release_schedule": {"27": "2026-12-19T03:30:00Z",
                                            "30": "2026-12-20T03:30:00Z"}}

class AutomaticPublicDates(unittest.TestCase):
    def test_migrate_and_keep_date_across_runs(self):
        manual = config()
        del manual["dps_auto_from_chapter"]
        chapter27 = row(177590942, 27)
        chapter28 = row(177592691, 28)
        first = previous_public_dates(render(select([chapter27], manual, NOW)), NOW)
        self.assertEqual(first["177590942"].hour, 3)
        picked = select([chapter27, chapter28], config(), NOW, first)
        self.assertEqual([(p[3], p[0]) for p in picked],
                         [("28", NOW), ("27", datetime(2026, 12, 19, 3, 30, tzinfo=UTC))])
        later = NOW + timedelta(days=1)
        state = previous_public_dates(render(picked, first), later)
        self.assertEqual(select([chapter28], config(), later, state)[0][0], NOW)

    def test_never_publish_locked_or_unknown_or_before_cutover_or_future(self):
        state = {"177592691": NOW - timedelta(hours=1)}
        entries = [row(177592691, 28, False), row(177592700, 29, None),
                   row(177592701, 30), row(177592702, 25),
                   row(177592703, 31, True, "2026-12-20T00:00:00Z")]
        self.assertEqual(select(entries, config(), NOW, state), [])
        self.assertEqual(set(state), {"177592691"})

    def test_bad_state_or_missing_state_does_not_proceed(self):
        with self.assertRaises(ValueError):
            previous_public_dates(b"<rss><channel><title>Other feed</title></channel></rss>", NOW)
        with self.assertRaises(ValueError):
            select([row(177592691, 28)], config(), NOW)
        with self.assertRaises(ValueError):
            previous_public_dates(render([], {"177592691": NOW + timedelta(days=2)}), NOW)

    def test_cli_exports_actual_rss_and_updates_only_public_state(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            cfg, fixture, previous, output = (d / n for n in
                ["config.json", "posts.json", "prior.xml", "out.xml"])
            cfg.write_text(json.dumps(config()))
            fixture.write_text(json.dumps([row(177590942, 27), row(177592691, 28), row(177592700, 29, False)]))
            manual = config()
            del manual["dps_auto_from_chapter"]
            previous.write_bytes(render(select([row(177590942, 27)], manual, NOW)))
            subprocess.run([sys.executable, "feed.py", "--fixture", str(fixture), "--config", str(cfg),
                            "--previous-feed", str(previous), "--out", str(output)],
                           check=True, capture_output=True)
            xml = output.read_bytes()
            self.assertIn(b"Divine Pet Supplier - Chapter 28", xml)
            self.assertNotIn(b"Divine Pet Supplier - Chapter 29", xml)
            self.assertEqual(xml.count(b"<dc:creator><![CDATA[Kitacchi TL]]></dc:creator>"), 2)

    def test_two_ist_evenings_keep_previously_issued_dates(self):
        first = datetime(2026, 12, 19, 21, 15, tzinfo=IST)
        second = first + timedelta(days=1)
        overnight = datetime(2026, 12, 20, 0, 10, tzinfo=IST)
        settings = dict(config(), series=["dps", "copw", "qingshan"])
        old = row(177590942, 27)
        chapter28 = row(177592691, 28)
        later = row(177592700, 37)
        later["attributes"]["title"] = "COPW Chapter 37"
        manual = config()
        del manual["dps_auto_from_chapter"]
        seed = previous_public_dates(render(select([old], manual, first)), first)
        result19 = select([old, chapter28], settings, first, seed)
        xml19 = render(result19, seed)
        updated = previous_public_dates(xml19, second)
        xml20 = render(select([old, chapter28, later], settings, second, updated), updated)
        self.assertEqual(updated["177592691"].isoformat(), "2026-12-19T21:15:00+05:30")
        self.assertEqual(updated["177592700"].isoformat(), "2026-12-20T21:15:00+05:30")
        self.assertIn(b"19 Dec 2026 21:15:00 +0530", xml19)
        self.assertIn(b"19 Dec 2026 21:15:00 +0530", xml20)
        self.assertIn(b"20 Dec 2026 21:15:00 +0530", xml20)
        self.assertIn(b"19 Dec 2026 03:30:00 GMT", xml20)
        self.assertIn(b"20 Dec 2026 00:10:00 +0530", render(
            select([chapter28], settings, overnight.astimezone(UTC), {})))

    def test_intentional_correction_only_updates_target_and_does_not_unlock(self):
        ids = ["177599057", "177599150", "177599151", "177599152"]
        posts = [row(post_id, n, public)
                 for post_id, n, public in zip(ids, [37, 38, 39, 40], [True, True, True, False])]
        for post in posts:
            post["attributes"]["title"] = post["attributes"]["title"].replace("DPS", "COPW")
        old = datetime(2026, 12, 8, 6, 37, 40, tzinfo=UTC)
        current = {post_id: old for post_id in ids[:3]}
        corrected = datetime(2026, 12, 19, 21, 19, 38, tzinfo=IST)
        settings = dict(config(), series=["copw"],
                        corrected_public_release_dates={key: corrected.isoformat()
                            for key in [*ids[:2], ids[3]]})
        chosen = select(posts, settings, NOW, current)
        self.assertEqual({item[1]: item[0] for item in chosen},
                         {ids[0]: corrected, ids[1]: corrected, ids[2]: old})
        restored = previous_public_dates(render(chosen, current), NOW)
        self.assertEqual(restored[ids[0]].isoformat(), corrected.isoformat())
        self.assertEqual(restored[ids[2]], old)
        self.assertNotIn(ids[3], restored)
