import json
import os
import sys
import tempfile
import time
import unittest
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from p3d.agents import scout
from p3d.config import load_config
from p3d.db import DB

CFG = load_config()
NOW = time.mktime(date(2026, 11, 27).timetuple())
MONTH = scout.SECONDS_PER_MONTH


def listing(price=15.0, views=1200, age_months=12, fav=50):
    return {"price": price, "views": views, "favorers": fav, "created_ts": NOW - age_months * MONTH}


def snapshot(count, n=20, **kw):
    return {"count": count, "listings": [listing(**kw) for _ in range(n)]}


class FakeEtsy:
    """Stands in for the HTTP layer: queue of (status, data, headers) responses."""

    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def __call__(self, url, headers):
        self.calls.append((url, headers))
        return self.responses.pop(0)


class TestEstimate(unittest.TestCase):
    def test_hand_computed_opportunity(self):
        # 1200 views / 12 months = 100/mo * 0.015 conversion = 1.5 sales/mo ; median 1.5 ; * shrink 0.5 = 0.75
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"x": snapshot(500)}, f)
        m = scout.FileMarketSource(f.name).market("x")
        os.unlink(f.name)
        est = scout.estimate_market(m, CFG, NOW)
        self.assertAlmostEqual(est["opportunity"], 0.75, places=2)
        self.assertAlmostEqual(est["est_monthly_demand"], 375.0, places=1)
        self.assertEqual(est["median_price"], 15.0)

    def test_small_sample_returns_none(self):
        m = scout.Market("x", 100, [scout.Listing(10, 100, 1, NOW)] * 2)
        self.assertIsNone(scout.estimate_market(m, CFG, NOW))


class TestEtsyClient(unittest.TestCase):
    def payload(self):
        return {"count": 321, "results": [
            {"price": {"amount": 1999, "divisor": 100, "currency_code": "USD"}, "views": 500,
             "num_favorers": 9, "original_creation_timestamp": NOW - 6 * MONTH, "url": "u"},
            {"price": {"amount": 1500, "divisor": 100, "currency_code": "EUR"}, "views": 10},
        ]}

    def test_parse_and_headers(self):
        http = FakeEtsy([(200, self.payload(), {})])
        c = scout.EtsyClient("key:secret", http_get=http, sleep=lambda s: None)
        m = c.market("cable organizer")
        self.assertEqual(m.count, 321)
        self.assertEqual(m.listings[0].price, 19.99)
        self.assertIsNone(m.listings[1].price)  # non-USD ignored
        url, headers = http.calls[0]
        self.assertEqual(headers["x-api-key"], "key:secret")
        self.assertIn("keywords=cable+organizer", url)
        self.assertIn("limit=100", url)

    def test_retries_429_then_succeeds(self):
        sleeps = []
        http = FakeEtsy([(429, {}, {"Retry-After": "3"}), (200, self.payload(), {})])
        c = scout.EtsyClient("k:s", http_get=http, sleep=sleeps.append)
        self.assertEqual(c.market("x").count, 321)
        self.assertEqual(len(http.calls), 2)
        self.assertIn(3.0, sleeps)

    def test_auth_error_is_explicit(self):
        c = scout.EtsyClient("k:s", http_get=FakeEtsy([(403, {"error": "no"}, {})]), sleep=lambda s: None)
        with self.assertRaises(scout.EtsyAuthError) as cm:
            c.market("x")
        self.assertIn("pending approval", str(cm.exception))

    def test_gives_up_after_retries(self):
        c = scout.EtsyClient("k:s", http_get=FakeEtsy([(500, {}, {})] * 5), sleep=lambda s: None, max_retries=2)
        with self.assertRaises(scout.EtsyError):
            c.market("x")

    def test_missing_key(self):
        with self.assertRaises(scout.EtsyAuthError):
            scout.EtsyClient("")


class TestTrends(unittest.TestCase):
    def weekly(self, weeks, f):
        start = date(2026, 11, 22) - timedelta(weeks=weeks - 1)
        return [(start + timedelta(weeks=i), f(start + timedelta(weeks=i), i)) for i in range(weeks)]

    def test_parse_google_csv(self):
        text = "Category: All categories\n\nWeek,cable organizer: (United States)\n2024-01-07,50\n2024-01-14,<1\nbad,row\n"
        pts = scout.parse_trends_csv(text)
        self.assertEqual(pts, [(date(2024, 1, 7), 50.0), (date(2024, 1, 14), 0.5)])

    def test_rising_momentum(self):
        pts = self.weekly(80, lambda d, i: 20 if i < 67 else 60)   # last 13 weeks tripled
        sig = scout.analyze_series(pts, date(2026, 11, 27))
        self.assertGreater(sig.momentum, 2.5)

    def test_flat_series_not_seasonal(self):
        sig = scout.analyze_series(self.weekly(160, lambda d, i: 50), date(2026, 11, 27))
        self.assertAlmostEqual(sig.momentum, 1.0, places=2)
        self.assertFalse(sig.seasonal)

    def test_christmas_item_is_seasonal_and_in_season_now(self):
        f = lambda d, i: 100 if d.month in (11, 12) else 10
        sig = scout.analyze_series(self.weekly(160, f), date(2026, 11, 27))
        self.assertTrue(sig.seasonal)
        self.assertTrue(sig.in_season)
        off = scout.analyze_series(self.weekly(160, f), date(2026, 6, 15))
        self.assertFalse(off.in_season)

    def test_too_short_returns_none(self):
        self.assertIsNone(scout.analyze_series(self.weekly(10, lambda d, i: 5), date(2026, 11, 27)))

    def test_rank_penalizes_out_of_season(self):
        inn = scout.TrendSignal(1.0, 3.0, True, True, 12, 160)
        out = scout.TrendSignal(1.0, 3.0, True, False, 12, 160)
        self.assertEqual(scout.rank_score(1.0, inn), 1.0)
        self.assertEqual(scout.rank_score(1.0, out), 0.5)

    def test_slug(self):
        self.assertEqual(scout.slug("Plant pot / drainage!"), "plant_pot_drainage")


class TestRun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(os.path.join(self.tmp.name, "t.db"))
        snap = {
            "cable organizer": snapshot(400, views=1200),                       # opp 0.75 -> add
            "phone stand": snapshot(30000, views=400),                          # crowded: 0.25*... see below
            "keychain": snapshot(900, price=4.0, views=5000),                   # cheap -> skip
            "plant pot": snapshot(800, views=2400),                             # opp 1.5 -> best
            "tiny": {"count": 3, "listings": [listing()] * 2},                  # sample too small
        }
        path = os.path.join(self.tmp.name, "m.json")
        with open(path, "w") as fh:
            json.dump(snap, fh)
        self.src = scout.FileMarketSource(path)

    def tearDown(self):
        self.db.conn.close()
        self.tmp.cleanup()

    def test_ranking_filters_and_queueing(self):
        ideas = ["cable organizer", "phone stand", "keychain", "plant pot", "tiny", "Pikachu holder", "unknown thing"]
        res = {r.keyword: r for r in scout.run(self.db, CFG, ideas, self.src, now=NOW, top_n=10)}
        self.assertEqual(res["plant pot"].status, "added")
        self.assertEqual(res["cable organizer"].status, "added")
        self.assertGreater(res["plant pot"].rank_score, res["cable organizer"].rank_score)
        self.assertIn("price", res["keychain"].reason)
        self.assertIn("too small", res["tiny"].reason)
        self.assertIn("IP", res["Pikachu holder"].reason)
        self.assertIn("no market data", res["unknown thing"].reason)
        # phone stand: 400/12*0.015=0.5 median * 0.5 = 0.25 -> exactly at the floor, allowed; verify it is stored consistently
        titles = {c["title"] for c in self.db.list()}
        self.assertIn("plant pot", titles)
        self.assertNotIn("keychain", titles)
        self.assertNotIn("Pikachu holder", titles)
        row = next(c for c in self.db.list() if c["title"] == "plant pot")
        self.assertEqual(row["status"], "DISCOVERED")
        self.assertEqual(row["competitor_count"], 800)
        self.assertEqual(row["median_competitor_price"], 15.0)
        ev = json.loads(row["scout_json"])
        self.assertEqual(ev["assumptions"]["conversion_rate"], CFG["scout"]["conversion_rate"])

    def test_top_n_limits(self):
        res = scout.run(self.db, CFG, ["cable organizer", "plant pot"], self.src, now=NOW, top_n=1)
        added = [r for r in res if r.status == "added"]
        self.assertEqual([r.keyword for r in added], ["plant pot"])
        self.assertEqual(len(self.db.list()), 1)

    def test_dry_run_writes_nothing_and_dedup(self):
        res = scout.run(self.db, CFG, ["plant pot"], self.src, now=NOW, dry_run=True)
        self.assertEqual(res[0].status, "would_add")
        self.assertEqual(self.db.list(), [])
        scout.run(self.db, CFG, ["plant pot"], self.src, now=NOW)
        again = scout.run(self.db, CFG, ["Plant Pot"], self.src, now=NOW)
        self.assertEqual(again[0].reason, "already in the database")
        self.assertEqual(len(self.db.list()), 1)

    def test_scout_output_flows_into_economics(self):
        """Scout output must be directly usable by the Economics Analyst."""
        from p3d.economics import Inputs, compute
        scout.run(self.db, CFG, ["plant pot"], self.src, now=NOW)
        row = self.db.list()[0]
        r = compute(Inputs(filament_g=60, plate_hours=2.5, est_monthly_demand=row["est_monthly_demand"],
                           competitor_count=row["competitor_count"],
                           median_competitor_price=row["median_competitor_price"]), CFG, "COMMERCIAL_OK")
        self.assertIn(r["verdict"], ("GO", "NO_GO"))
        self.assertIsNotNone(r["opportunity_score"])

    def test_etsy_auth_error_propagates(self):
        bad = scout.EtsyClient("k:s", http_get=FakeEtsy([(403, {}, {})]), sleep=lambda s: None)
        with self.assertRaises(scout.EtsyAuthError):
            scout.run(self.db, CFG, ["plant pot"], bad, now=NOW)

    def test_trends_only_mode(self):
        class T:
            def signal(self, kw, today):
                return scout.TrendSignal(1.3, 1.0, False, True, None, 100)
        res = scout.run(self.db, CFG, ["plant pot"], None, T(), now=NOW)
        self.assertEqual(res[0].status, "added")
        self.assertIsNone(res[0].competitor_count)

    def test_load_ideas(self):
        p = os.path.join(self.tmp.name, "i.txt")
        with open(p, "w") as fh:
            fh.write("# comment\nfoo\n\nBar # trailing\nfoo\n")
        self.assertEqual(scout.load_ideas(p), ["foo", "Bar"])


if __name__ == "__main__":
    unittest.main()
