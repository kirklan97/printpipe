"""Command line interface.  Run:  python -m p3d --help"""
from __future__ import annotations

import argparse
import json
import sys

from . import licenses
from .config import load_config
from .db import DB
from .economics import Inputs, compute, format_report
from .workflow import GateError, Status, check_transition


def _inputs_from_args(a) -> Inputs:
    return Inputs(
        filament_g=a.grams, plate_hours=a.hours, units_per_plate=a.units_per_plate,
        material=a.material, printer=a.printer, channel=a.channel, price=a.price,
        median_competitor_price=a.competitor_price, est_monthly_demand=a.demand,
        competitor_count=a.competitors, failure_rate=a.failure_rate,
        postprocess_minutes=a.postprocess_min, packaging_cost=a.packaging,
        shipping_absorbed=a.shipping_absorbed,
        monthly_orders=tuple(a.orders),
    )


def _add_cost_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--grams", type=float, required=True, help="filament grams per unit (incl. supports)")
    p.add_argument("--hours", type=float, required=True, help="print hours for one plate")
    p.add_argument("--units-per-plate", type=int, default=1)
    p.add_argument("--material", default="PLA")
    p.add_argument("--printer", default="bambu_x1c")
    p.add_argument("--channel", default="own_site")
    p.add_argument("--price", type=float, help="your selling price")
    p.add_argument("--competitor-price", type=float, help="median competitor price")
    p.add_argument("--demand", type=float, help="est. monthly unit sales for this product type")
    p.add_argument("--competitors", type=int, help="number of competing listings")
    p.add_argument("--failure-rate", type=float)
    p.add_argument("--postprocess-min", type=float)
    p.add_argument("--packaging", type=float)
    p.add_argument("--shipping-absorbed", type=float, default=0.0)
    p.add_argument("--orders", type=int, nargs="+", default=[5, 10, 20, 30, 50, 100],
                   help="monthly order volumes for the channel profit table")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="p3d", description="3D-print product pipeline")
    ap.add_argument("--db", default="printpipe.db")
    ap.add_argument("--config", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("calc", help="standalone cost calculator (no database)")
    _add_cost_args(c)
    c.add_argument("--license", help="optional license string to include in the verdict")
    c.add_argument("--json", action="store_true")

    lc = sub.add_parser("license", help="classify a license string and check title for IP risk")
    lc.add_argument("license")
    lc.add_argument("--title", default="")

    ad = sub.add_parser("add", help="add a candidate (what the Trend Scout will do automatically)")
    ad.add_argument("title")
    ad.add_argument("--url")
    ad.add_argument("--demand", type=float)
    ad.add_argument("--competitors", type=int)
    ad.add_argument("--competitor-price", type=float)

    md = sub.add_parser("model", help="attach an STL + license to a candidate (STL Finder step)")
    md.add_argument("id", type=int)
    md.add_argument("--url", required=True)
    md.add_argument("--license", required=True)

    co = sub.add_parser("cost", help="run the Economics Analyst on a candidate")
    co.add_argument("id", type=int)
    _add_cost_args(co)

    for name in ("approve", "reject"):
        x = sub.add_parser(name, help=f"{name} a candidate (human gate)")
        x.add_argument("id", type=int)
        x.add_argument("--note", default="")

    tp = sub.add_parser("testprint", help="record the physical test print result (human gate)")
    tp.add_argument("id", type=int)
    tp.add_argument("result", choices=["pass", "fail"])

    own = sub.add_parser("owndesign", help="mark that an original model has been made for this idea")
    own.add_argument("id", type=int)
    own.add_argument("--model-path", required=True)

    sc = sub.add_parser("scout", help="Trend Scout: score product ideas and queue the best")
    sc.add_argument("--ideas", required=True, help="text file, one generic product keyword per line")
    sc.add_argument("--top", type=int, default=10)
    sc.add_argument("--market-json", help="offline market snapshot instead of the Etsy API")
    sc.add_argument("--trends-dir", help="folder of Google Trends CSV exports named <keyword_with_underscores>.csv")
    sc.add_argument("--pytrends", action="store_true", help="best-effort live Google Trends (archived library, often rate-limited)")
    sc.add_argument("--dry-run", action="store_true", help="score and print, write nothing")

    sub.add_parser("queue", help="show everything waiting on you")
    sh = sub.add_parser("show", help="show a candidate and its history")
    sh.add_argument("id", type=int)
    ls = sub.add_parser("list")
    ls.add_argument("--status")
    return ap


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    cfg = load_config(a.config)

    if a.cmd == "calc":
        lic = licenses.classify_license(a.license)[0] if a.license else None
        res = compute(_inputs_from_args(a), cfg, license_state=lic)
        print(json.dumps(res, indent=2) if a.json else format_report(res))
        return 0

    if a.cmd == "license":
        r = licenses.assess(a.license, a.title)
        print(json.dumps(r, indent=2))
        return 0

    db = DB(a.db)
    try:
        if a.cmd == "add":
            cid = db.add_candidate(
                a.title, source_url=a.url, est_monthly_demand=a.demand,
                competitor_count=a.competitors, median_competitor_price=a.competitor_price,
            )
            print(f"Added candidate #{cid}")
        elif a.cmd == "model":
            row = db.get(a.id)
            r = licenses.assess(a.license, row["title"])
            db.update(a.id, model_url=a.url, license_raw=a.license, license_state=r["license_state"],
                      license_notes=r["license_notes"], ip_flags=r["ip_flags"])
            nxt = Status(r["route"])
            db.advance(a.id, nxt, "agent:stl_finder", r["license_notes"])
            print(f"#{a.id} -> {nxt.value}\n  {r['license_state']}: {r['license_notes']}")
            if nxt is Status.NEEDS_OWN_DESIGN:
                print("  Fifth path: design an original model for this product idea (avoid any protected IP).")
        elif a.cmd == "owndesign":
            db.update(a.id, model_url=a.model_path, license_raw="Own design", license_state="OWN_DESIGN",
                      license_notes="Original design by the shop.", ip_flags=[])
            db.advance(a.id, Status.OWN_DESIGN_READY, "agent:designer", a.model_path)
            print(f"#{a.id} -> OWN_DESIGN_READY")
        elif a.cmd == "cost":
            row = db.get(a.id)
            if a.demand is None: a.demand = row["est_monthly_demand"]
            if a.competitors is None: a.competitors = row["competitor_count"]
            if a.competitor_price is None: a.competitor_price = row["median_competitor_price"]
            check_transition(row, Status.COSTED, "agent:economics")  # fail before writing anything
            res = compute(_inputs_from_args(a), cfg, license_state=row["license_state"])
            db.update(a.id, inputs_json=res["inputs"], result_json=res, verdict=res["verdict"])
            db.advance(a.id, Status.COSTED, "agent:economics", res["verdict"])
            if res["verdict"] == "GO":
                db.advance(a.id, Status.AWAITING_APPROVAL, "agent:economics", "meets thresholds")
            elif res["verdict"] == "NO_GO":
                db.advance(a.id, Status.NO_GO, "agent:economics", "; ".join(res["reasons"]))
            print(format_report(res))
            print(f"\n#{a.id} is now {db.get(a.id)['status']}")
        elif a.cmd == "approve":
            db.advance(a.id, Status.APPROVED, "human", a.note)
            db.advance(a.id, Status.TEST_PRINT_PENDING, "human", "auto after approval")
            print(f"#{a.id} approved. Do a physical test print, then: p3d testprint {a.id} pass|fail")
        elif a.cmd == "reject":
            db.advance(a.id, Status.REJECTED, "human", a.note)
            print(f"#{a.id} rejected")
        elif a.cmd == "testprint":
            if a.result == "pass":
                db.update(a.id, test_print_passed=1)
                db.advance(a.id, Status.TEST_PRINT_PASSED, "human", "test print passed")
                print(f"#{a.id} test print passed; ready for the Lister")
            else:
                db.advance(a.id, Status.REJECTED, "human", "test print failed")
                print(f"#{a.id} rejected after failed test print")
        elif a.cmd == "scout":
            import os
            from .agents import scout
            if a.market_json:
                market = scout.FileMarketSource(a.market_json)
            elif os.environ.get("ETSY_API_KEY"):
                market = scout.EtsyClient(os.environ["ETSY_API_KEY"])
            else:
                print("No market source. Set ETSY_API_KEY ('keystring:shared_secret') or pass --market-json.", file=sys.stderr)
                return 2
            thr = cfg["scout"]["seasonal_ratio_threshold"]
            trends = (scout.CsvTrends(a.trends_dir, thr) if a.trends_dir
                      else scout.PyTrends(thr) if a.pytrends else None)
            try:
                res = scout.run(db, cfg, scout.load_ideas(a.ideas), market, trends, top_n=a.top, dry_run=a.dry_run)
            except scout.EtsyError as e:
                print(f"Etsy error: {e}", file=sys.stderr)
                return 2
            print(scout.format_results(res))
            added = [r for r in res if r.candidate_id]
            if added:
                print(f"\nQueued {len(added)} candidate(s). Next: find an STL for each with `p3d model <id> --url ... --license ...`.")
        elif a.cmd == "queue":
            for st, hint in [(Status.AWAITING_APPROVAL, "p3d approve <id> | reject <id>"),
                             (Status.TEST_PRINT_PENDING, "print it, then p3d testprint <id> pass|fail"),
                             (Status.NEEDS_OWN_DESIGN, "create an original model, then p3d owndesign <id> --model-path ..."),
                             (Status.LISTING_DRAFTED, "review the draft listing")]:
                rows = db.list(st)
                if rows:
                    print(f"\n{st.value}  ({hint})")
                    for r in rows:
                        print(f"  #{r['id']}  {r['title']}  [{r['verdict'] or '-'}]")
        elif a.cmd == "show":
            row = db.get(a.id)
            row.pop("result_json", None); row.pop("inputs_json", None)
            print(json.dumps(row, indent=2))
            for e in db.events(a.id):
                print(f"  {e['actor']:<18} {e['from_status']} -> {e['to_status']}  {e['note'] or ''}")
        elif a.cmd == "list":
            for r in db.list(Status(a.status) if a.status else None):
                print(f"#{r['id']:<4}{r['status']:<20}{r['title']}")
    except GateError as e:
        print(f"BLOCKED by gate: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
