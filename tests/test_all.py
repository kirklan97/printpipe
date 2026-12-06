import math
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from p3d import licenses
from p3d.config import load_config
from p3d.db import DB
from p3d.economics import Inputs, compute
from p3d.workflow import GateError, Status

CFG = load_config()


class TestEconomics(unittest.TestCase):
    def test_hand_computed_cogs(self):
        # 50 g PLA @ $18/kg = 0.90 ; 2h on x1c: elec 2*0.14*0.15=0.042 ;
        # machine 2*(1200/6000+0.10)=0.60 ; print = 1.542 ; /(1-0.1) = 1.71333
        # labor 5min@15 = 1.25 ; packaging 0.75 -> cogs = 3.71333
        r = compute(Inputs(filament_g=50, plate_hours=2, failure_rate=0.10, price=15), CFG)
        self.assertAlmostEqual(r["costs"]["cogs"], 3.71, places=2)
        # own_site fees: 0.029*15+0.30 = 0.735 ; profit = 15-0.735-3.7133 = 10.5517
        self.assertAlmostEqual(r["primary"]["profit"], 10.55, places=2)
        # effective hours = 2/0.9
        self.assertAlmostEqual(r["effective_printer_hours_per_sold_unit"], 2.222, places=3)

    def test_min_price_hits_target_margin(self):
        r = compute(Inputs(filament_g=50, plate_hours=2, price=20), CFG)
        mp = r["channels"]["own_site"]["min_price_for_target_margin"]
        ch = CFG["channels"]["own_site"]
        profit = mp - (mp * ch["pct"] + ch["fixed"]) - r["costs"]["cogs"]
        self.assertAlmostEqual(profit / mp, CFG["shop"]["target_margin"], places=2)

    def test_units_per_plate_divides_time(self):
        a = compute(Inputs(filament_g=10, plate_hours=4, units_per_plate=1, price=10), CFG)
        b = compute(Inputs(filament_g=10, plate_hours=4, units_per_plate=4, price=10), CFG)
        self.assertAlmostEqual(b["hours_per_unit"], a["hours_per_unit"] / 4)
        self.assertLess(b["costs"]["cogs"], a["costs"]["cogs"])

    def test_go_and_crowded_no_go(self):
        base = dict(filament_g=30, plate_hours=1.0, price=14, median_competitor_price=14)
        go = compute(Inputs(**base, est_monthly_demand=500, competitor_count=100), CFG, "COMMERCIAL_OK")
        self.assertEqual(go["verdict"], "GO", go["reasons"])
        crowded = compute(Inputs(**base, est_monthly_demand=50, competitor_count=400), CFG, "COMMERCIAL_OK")
        self.assertEqual(crowded["verdict"], "NO_GO")
        self.assertTrue(any("crowded" in x for x in crowded["reasons"]))

    def test_low_profit_per_printer_hour_is_no_go(self):
        r = compute(Inputs(filament_g=100, plate_hours=12, price=12, median_competitor_price=12,
                           est_monthly_demand=1000, competitor_count=10), CFG, "COMMERCIAL_OK")
        self.assertEqual(r["verdict"], "NO_GO")

    def test_missing_market_data_needs_data(self):
        r = compute(Inputs(filament_g=30, plate_hours=1), CFG, "COMMERCIAL_OK")
        self.assertEqual(r["verdict"], "NEEDS_DATA")

    def test_blocked_license_is_no_go(self):
        r = compute(Inputs(filament_g=30, plate_hours=1, price=20, est_monthly_demand=500, competitor_count=10),
                    CFG, "BLOCKED")
        self.assertEqual(r["verdict"], "NO_GO")

    def test_bad_inputs(self):
        with self.assertRaises(ValueError):
            compute(Inputs(filament_g=30, plate_hours=1, material="Unobtainium"), CFG)
        with self.assertRaises(ValueError):
            compute(Inputs(filament_g=30, plate_hours=1, failure_rate=1.0), CFG)


class TestMonthlyView(unittest.TestCase):
    def test_monthly_fee_subtracted_and_breakeven_matches_hand_math(self):
        r = compute(Inputs(filament_g=50, plate_hours=2, failure_rate=0.10, price=18, monthly_orders=(10, 40)), CFG)
        cogs = r["costs"]["cogs"]
        shop = CFG["channels"]["shopify"]
        etsy = CFG["channels"]["etsy"]
        per_shop = 18 - (18 * shop["pct"] + shop["fixed"]) - cogs
        per_etsy = 18 - (18 * etsy["pct"] + etsy["fixed"]) - cogs
        self.assertAlmostEqual(r["monthly"]["profit"]["shopify"][0], 10 * per_shop - 29, delta=0.5)  # cogs is shown rounded
        self.assertAlmostEqual(r["monthly"]["profit"]["etsy"][1], 40 * per_etsy, delta=0.5)
        be = next(b for b in r["breakevens"] if b["channel"] == "shopify" and b["beats"] == "etsy")
        self.assertAlmostEqual(be["above_orders_per_month"], 29 / (per_shop - per_etsy), delta=0.5)
        # at the break-even volume the two channels earn the same
        n = 29 / (per_shop - per_etsy)
        self.assertAlmostEqual(n * per_shop - 29, n * per_etsy, places=6)

    def test_no_breakeven_when_costlier_channel_earns_less_per_order(self):
        r = compute(Inputs(filament_g=50, plate_hours=2, price=18), CFG)
        # Amazon Professional has a fee AND a lower per-order profit than Shopify, so it never beats Shopify
        self.assertFalse(any(b["channel"] == "amazon_professional" and b["beats"] == "shopify" for b in r["breakevens"]))

    def test_amazon_plans_break_even_at_40_units(self):
        r = compute(Inputs(filament_g=50, plate_hours=2, price=18), CFG)
        be = next(b for b in r["breakevens"] if b["channel"] == "amazon_professional" and b["beats"] == "amazon_individual")
        self.assertAlmostEqual(be["above_orders_per_month"], 39.99 / 0.99, delta=0.1)

    def test_no_monthly_table_without_a_price(self):
        r = compute(Inputs(filament_g=50, plate_hours=2), CFG)
        self.assertIsNone(r["monthly"])


class TestChannelPolicy(unittest.TestCase):
    base = dict(filament_g=40, plate_hours=1.5, price=18, median_competitor_price=18,
                est_monthly_demand=500, competitor_count=100)

    def test_etsy_rejects_licensed_third_party_models(self):
        for state in ("COMMERCIAL_OK", "COMMERCIAL_OK_WITH_CONDITIONS"):
            r = compute(Inputs(**self.base, channel="etsy"), CFG, state)
            self.assertEqual(r["verdict"], "NO_GO", state)
            self.assertIn("original design", r["reasons"][0])

    def test_etsy_accepts_own_design(self):
        r = compute(Inputs(**self.base, channel="etsy"), CFG, "OWN_DESIGN")
        self.assertEqual(r["verdict"], "GO", r["reasons"])

    def test_own_site_accepts_licensed_model(self):
        r = compute(Inputs(**self.base, channel="own_site"), CFG, "COMMERCIAL_OK_WITH_CONDITIONS")
        self.assertEqual(r["verdict"], "GO", r["reasons"])

    def test_etsy_without_license_info_needs_data(self):
        r = compute(Inputs(**self.base, channel="etsy"), CFG, None)
        self.assertEqual(r["verdict"], "NEEDS_DATA")


class TestRealWorldLicenseWording(unittest.TestCase):
    def test_makerworld_and_printables_strings(self):
        c = licenses.classify_license
        self.assertEqual(c("MakerWorld Exclusive License")[0], licenses.BLOCKED)
        self.assertEqual(c("Standard Digital File License")[0], licenses.BLOCKED)
        self.assertEqual(c("This model is not for commercial use")[0], licenses.BLOCKED)
        self.assertEqual(c("Commercial use of this object is strictly prohibited")[0], licenses.BLOCKED)
        self.assertEqual(c("")[0], licenses.NEEDS_PERMISSION)  # Printables pages often render no license text


class TestLicenses(unittest.TestCase):
    def test_states(self):
        c = licenses.classify_license
        self.assertEqual(c("CC0")[0], licenses.COMMERCIAL_OK)
        self.assertEqual(c("Creative Commons - Attribution")[0], licenses.COMMERCIAL_OK_WITH_CONDITIONS)
        self.assertEqual(c("Creative Commons - Attribution - Share Alike")[0], licenses.COMMERCIAL_OK_WITH_CONDITIONS)
        self.assertEqual(c("Creative Commons - Attribution - No Derivatives")[0], licenses.COMMERCIAL_OK_WITH_CONDITIONS)
        self.assertEqual(c("Creative Commons - Attribution - Non-Commercial")[0], licenses.BLOCKED)
        self.assertEqual(c("Creative Commons - Attribution - Non-Commercial - Share Alike")[0], licenses.BLOCKED)
        self.assertEqual(c("Creative Commons - Public Domain Dedication")[0], licenses.COMMERCIAL_OK)
        self.assertEqual(c("GNU - GPL")[0], licenses.COMMERCIAL_OK_WITH_CONDITIONS)
        self.assertEqual(c("Totally Made Up License")[0], licenses.NEEDS_PERMISSION)
        self.assertEqual(c("CC BY 4.0")[0], licenses.COMMERCIAL_OK_WITH_CONDITIONS)
        self.assertEqual(c("CC BY-SA")[0], licenses.COMMERCIAL_OK_WITH_CONDITIONS)
        self.assertEqual(c("CC BY-ND")[0], licenses.COMMERCIAL_OK_WITH_CONDITIONS)
        self.assertEqual(c("CC BY-NC")[0], licenses.BLOCKED)
        self.assertEqual(c("CC BY-NC-SA 4.0")[0], licenses.BLOCKED)
        self.assertEqual(c("CC-BY-NC-ND")[0], licenses.BLOCKED)
        self.assertEqual(c("Standard Digital File License")[0], licenses.BLOCKED)
        self.assertEqual(c("Personal Use Only")[0], licenses.BLOCKED)
        self.assertEqual(c("")[0], licenses.NEEDS_PERMISSION)
        self.assertEqual(c(None)[0], licenses.NEEDS_PERMISSION)

    def test_ip_overrides_good_license(self):
        r = licenses.assess("CC0", "Pikachu desk figure")
        self.assertEqual(r["license_state"], licenses.BLOCKED)
        self.assertEqual(r["route"], "NEEDS_OWN_DESIGN")
        self.assertIn("pikachu", r["ip_flags"])

    def test_generic_words_not_flagged(self):
        self.assertEqual(licenses.ip_flags("Apple tree planter"), [])
        self.assertEqual(licenses.ip_flags("Cable organizer"), [])
        self.assertEqual(licenses.ip_flags("Mario-style plumber figure"), ["mario"])

    def test_routes(self):
        self.assertEqual(licenses.assess("CC BY 4.0", "Cable organizer")["route"], "MODEL_FOUND")
        self.assertEqual(licenses.assess("CC BY-NC", "Cable organizer")["route"], "NEEDS_OWN_DESIGN")


class TestGates(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(os.path.join(self.tmp.name, "t.db"))

    def tearDown(self):
        self.db.conn.close()
        self.tmp.cleanup()

    def _to_costed_go(self):
        cid = self.db.add_candidate("Cable organizer")
        self.db.update(cid, license_state="COMMERCIAL_OK_WITH_CONDITIONS", verdict="GO")
        self.db.advance(cid, Status.MODEL_FOUND, "agent")
        self.db.advance(cid, Status.COSTED, "agent")
        self.db.advance(cid, Status.AWAITING_APPROVAL, "agent")
        return cid

    def test_full_happy_path(self):
        cid = self._to_costed_go()
        self.db.advance(cid, Status.APPROVED, "human")
        self.db.advance(cid, Status.TEST_PRINT_PENDING, "human")
        self.db.update(cid, test_print_passed=1)
        self.db.advance(cid, Status.TEST_PRINT_PASSED, "human")
        self.db.advance(cid, Status.LISTING_DRAFTED, "agent")
        self.db.advance(cid, Status.LISTING_APPROVED, "human")
        self.db.advance(cid, Status.LISTED, "agent")
        self.assertEqual(self.db.get(cid)["status"], "LISTED")
        self.assertEqual(len(self.db.events(cid)), 10)

    def test_agent_cannot_approve(self):
        cid = self._to_costed_go()
        with self.assertRaises(GateError):
            self.db.advance(cid, Status.APPROVED, "agent:lister")

    def test_cannot_skip_to_listing(self):
        cid = self._to_costed_go()
        with self.assertRaises(GateError):
            self.db.advance(cid, Status.LISTED, "agent")

    def test_cannot_draft_listing_without_test_print(self):
        cid = self._to_costed_go()
        self.db.advance(cid, Status.APPROVED, "human")
        self.db.advance(cid, Status.TEST_PRINT_PENDING, "human")
        with self.assertRaises(GateError):
            self.db.advance(cid, Status.TEST_PRINT_PASSED, "agent")  # human only
        # even a human cannot reach LISTING_DRAFTED without passing first
        with self.assertRaises(GateError):
            self.db.advance(cid, Status.LISTING_DRAFTED, "human")

    def test_blocked_license_cannot_be_costed(self):
        cid = self.db.add_candidate("Some NC model")
        self.db.update(cid, license_state="BLOCKED")
        self.db.advance(cid, Status.MODEL_FOUND, "agent")
        with self.assertRaises(GateError):
            self.db.advance(cid, Status.COSTED, "agent")
        self.db.advance(cid, Status.NEEDS_OWN_DESIGN, "agent")
        self.db.update(cid, license_state="OWN_DESIGN")
        self.db.advance(cid, Status.OWN_DESIGN_READY, "agent:designer")
        self.db.advance(cid, Status.COSTED, "agent")

    def test_no_go_cannot_be_queued(self):
        cid = self.db.add_candidate("x")
        self.db.update(cid, license_state="COMMERCIAL_OK", verdict="NO_GO")
        self.db.advance(cid, Status.MODEL_FOUND, "agent")
        self.db.advance(cid, Status.COSTED, "agent")
        with self.assertRaises(GateError):
            self.db.advance(cid, Status.AWAITING_APPROVAL, "agent")


if __name__ == "__main__":
    unittest.main()
