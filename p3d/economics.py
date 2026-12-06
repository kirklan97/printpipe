"""Economics Analyst: COGS, channel fees, margin, profit per printer-hour, verdict.

Key modelling choices (all editable in config.toml):
  * Failed prints inflate only the print-driven costs (filament, energy, machine
    wear), by 1 / (1 - failure_rate). Labor and packaging are per sold unit.
  * Shipping is assumed charged to the customer at cost (pass-through). Use
    shipping_absorbed to model free shipping.
  * Because you print to order, printer time is the scarce resource, so the
    verdict requires a minimum profit per *printer hour*, not just a % margin.
  * "Opportunity" = estimated monthly demand per competitor. It is a crude
    heuristic: calibrate min_opportunity_score against your real sales.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, asdict


@dataclass
class Inputs:
    filament_g: float                     # grams per unit, including supports and purge
    plate_hours: float                    # print time for one plate
    units_per_plate: int = 1
    material: str = "PLA"
    printer: str = "bambu_x1c"
    channel: str = "own_site"
    price: float | None = None            # your planned selling price
    median_competitor_price: float | None = None
    est_monthly_demand: float | None = None   # est. monthly unit sales for this product type
    competitor_count: int | None = None
    failure_rate: float | None = None
    postprocess_minutes: float | None = None
    packaging_cost: float | None = None
    shipping_absorbed: float = 0.0
    listing_setup_minutes: float = 30.0   # one-time: photos, copy, listing
    monthly_orders: tuple = (5, 10, 20, 30, 50, 100)  # volumes for the monthly profit table


def _channel_net(price: float, ch: dict) -> float:
    return price * ch["pct"] + ch["fixed"]


def compute(inp: Inputs, cfg: dict, license_state: str | None = None) -> dict:
    shop, energy = cfg["shop"], cfg["energy"]
    if inp.material not in cfg["filament"]:
        raise ValueError(f"Unknown material {inp.material!r}; add it under [filament] in config.toml")
    if inp.printer not in cfg["printers"]:
        raise ValueError(f"Unknown printer {inp.printer!r}; add it under [printers] in config.toml")
    if inp.channel not in cfg["channels"]:
        raise ValueError(f"Unknown channel {inp.channel!r}; add it under [channels] in config.toml")
    if inp.filament_g <= 0 or inp.plate_hours <= 0 or inp.units_per_plate < 1:
        raise ValueError("filament_g and plate_hours must be > 0 and units_per_plate >= 1")

    pr = cfg["printers"][inp.printer]
    f = inp.failure_rate if inp.failure_rate is not None else shop["default_failure_rate"]
    if not 0 <= f < 1:
        raise ValueError("failure_rate must be in [0, 1)")
    post_min = inp.postprocess_minutes if inp.postprocess_minutes is not None else shop["default_postprocess_minutes"]
    pack = inp.packaging_cost if inp.packaging_cost is not None else shop["default_packaging_cost"]

    hours_per_unit = inp.plate_hours / inp.units_per_plate
    filament = inp.filament_g / 1000.0 * cfg["filament"][inp.material]
    electricity = hours_per_unit * pr["avg_power_w"] / 1000.0 * energy["kwh_price"]
    machine = hours_per_unit * (pr["purchase_price"] / pr["lifetime_hours"] + pr["maintenance_per_hour"])
    fail_mult = 1.0 / (1.0 - f)
    print_costs = (filament + electricity + machine) * fail_mult
    labor = post_min / 60.0 * shop["labor_rate_per_hour"]
    cogs = print_costs + labor + pack + inp.shipping_absorbed
    eff_hours = hours_per_unit * fail_mult  # printer hours consumed per sold unit

    setup_cost = cogs + inp.listing_setup_minutes / 60.0 * shop["labor_rate_per_hour"]  # test print + listing work

    def at_price(price: float, ch: dict) -> dict:
        fees = _channel_net(price, ch)
        profit = price - fees - cogs
        return {
            "price": round(price, 2),
            "fees": round(fees, 2),
            "profit": round(profit, 2),
            "margin": round(profit / price, 4) if price > 0 else None,
            "profit_per_printer_hour": round(profit / eff_hours, 2),
            "breakeven_units": math.ceil(setup_cost / profit) if profit > 0 else None,
        }

    def min_price(ch: dict, margin: float) -> float | None:
        denom = 1.0 - ch["pct"] - margin
        return (cogs + ch["fixed"]) / denom if denom > 0 else None

    target = shop["target_margin"]
    # Price basis for the verdict
    if inp.price is not None:
        price_basis, price = "your price", inp.price
    elif inp.median_competitor_price is not None:
        price_basis, price = "median competitor price", inp.median_competitor_price
    else:
        price_basis, price = "target-margin price (no market data)", None

    channels = {}
    for name, ch in cfg["channels"].items():
        mp = min_price(ch, target)
        channels[name] = {
            "min_price_for_target_margin": round(mp, 2) if mp else None,
            "at_price": at_price(price, ch) if price is not None else None,
        }
    sel = cfg["channels"][inp.channel]
    sel_min = min_price(sel, target)
    if price is None and sel_min:
        price = sel_min  # shown for reference only; verdict will be NEEDS_DATA

    primary = at_price(price, sel) if price is not None else None

    # Monthly view: subscriptions matter at low volume, per-order fees at high volume.
    monthly, breakevens = None, []
    if price is not None and not price_basis.startswith("target-margin"):
        per = {n: price - _channel_net(price, c) - cogs for n, c in cfg["channels"].items()}
        fee = {n: c.get("monthly_fee", 0.0) for n, c in cfg["channels"].items()}
        orders = [int(x) for x in inp.monthly_orders]
        monthly = {"orders": orders,
                   "profit": {n: [round(k * per[n] - fee[n], 2) for k in orders] for n in per}}
        for a in per:
            for b in per:
                # a costs more per month but earns more per order: it overtakes b above this volume
                if a != b and fee[a] > fee[b] and per[a] > per[b]:
                    breakevens.append({"channel": a, "beats": b,
                                       "above_orders_per_month": round((fee[a] - fee[b]) / (per[a] - per[b]), 1)})
        breakevens.sort(key=lambda x: (x["channel"], x["above_orders_per_month"]))

    opportunity = None
    if inp.est_monthly_demand is not None and inp.competitor_count is not None:
        opportunity = round(inp.est_monthly_demand / max(inp.competitor_count, 1), 3)

    reasons: list[str] = []
    chan_cfg = cfg["channels"][inp.channel]
    if chan_cfg.get("requires_original_design") and license_state != "OWN_DESIGN":
        if license_state is None:
            verdict = "NEEDS_DATA"
            reasons.append(f"{inp.channel} only allows 3D prints of the seller's own original design; "
                           "pass the model's license state (OWN_DESIGN) to confirm.")
        else:
            verdict = "NO_GO"
            reasons.append(f"{inp.channel} only allows 3D prints of the seller's own original design, even with a "
                           f"commercial license (license state {license_state}). Use the own-design path, or sell this model on another channel.")
    elif license_state is not None and license_state not in ("COMMERCIAL_OK", "COMMERCIAL_OK_WITH_CONDITIONS", "OWN_DESIGN"):
        verdict = "NO_GO"
        reasons.append(f"License state {license_state}: cannot sell this STL. Use the own-design path.")
    elif price_basis.startswith("target-margin") or opportunity is None:
        verdict = "NEEDS_DATA"
        if price_basis.startswith("target-margin"):
            reasons.append("No price or competitor price supplied, so margin vs. the market is unknown.")
        if opportunity is None:
            reasons.append("Missing demand or competitor count, so opportunity cannot be scored.")
    else:
        ok = True
        if primary["margin"] is None or primary["margin"] < target:
            ok = False
            reasons.append(f"Margin {primary['margin']:.0%} is below target {target:.0%} at ${price:.2f}.")
        if primary["profit_per_printer_hour"] < shop["min_profit_per_printer_hour"]:
            ok = False
            reasons.append(
                f"Profit per printer-hour ${primary['profit_per_printer_hour']:.2f} is below "
                f"${shop['min_profit_per_printer_hour']:.2f}."
            )
        if opportunity < shop["min_opportunity_score"]:
            ok = False
            reasons.append(f"Opportunity {opportunity} is below {shop['min_opportunity_score']} (too crowded for the demand).")
        verdict = "GO" if ok else "NO_GO"
        if ok:
            reasons.append("Meets margin, printer-hour, and opportunity thresholds.")

    return {
        "inputs": asdict(inp),
        "hours_per_unit": round(hours_per_unit, 3),
        "effective_printer_hours_per_sold_unit": round(eff_hours, 3),
        "costs": {
            "filament": round(filament, 2),
            "electricity": round(electricity, 3),
            "machine_wear": round(machine, 2),
            "failure_allowance": round(print_costs - (filament + electricity + machine), 2),
            "labor": round(labor, 2),
            "packaging": round(pack, 2),
            "shipping_absorbed": round(inp.shipping_absorbed, 2),
            "cogs": round(cogs, 2),
        },
        "price_basis": price_basis,
        "selected_channel": inp.channel,
        "primary": primary,
        "channels": channels,
        "opportunity_score": opportunity,
        "monthly": monthly,
        "breakevens": breakevens,
        "one_time_setup_cost": round(setup_cost, 2),
        "verdict": verdict,
        "reasons": reasons,
    }


def format_report(res: dict) -> str:
    c = res["costs"]
    lines = [
        f"Verdict: {res['verdict']}",
        *[f"  - {r}" for r in res["reasons"]],
        "",
        "COGS per unit",
        f"  filament         ${c['filament']:.2f}",
        f"  electricity      ${c['electricity']:.3f}",
        f"  machine wear     ${c['machine_wear']:.2f}",
        f"  failure allowance${c['failure_allowance']:.2f}",
        f"  labor            ${c['labor']:.2f}",
        f"  packaging        ${c['packaging']:.2f}",
        f"  shipping absorbed${c['shipping_absorbed']:.2f}",
        f"  TOTAL COGS       ${c['cogs']:.2f}   (printer-hours per sold unit: {res['effective_printer_hours_per_sold_unit']})",
        "",
        f"Channel comparison (price basis: {res['price_basis']})",
    ]
    for name, d in res["channels"].items():
        a = d["at_price"]
        mp = d["min_price_for_target_margin"]
        mp_s = f"${mp:.2f}" if mp else "n/a"
        if a:
            lines.append(
                f"  {name:<24} price ${a['price']:.2f}  fees ${a['fees']:.2f}  profit ${a['profit']:.2f}  "
                f"margin {a['margin']:.0%}  $/printer-hr {a['profit_per_printer_hour']:.2f}  "
                f"breakeven {a['breakeven_units']} units  | min price for target margin {mp_s}"
            )
        else:
            lines.append(f"  {name:<24} min price for target margin {mp_s}")
    if res.get("monthly"):
        m = res["monthly"]
        lines.append("\nMonthly profit by orders/month (after subscription fees, before marketing)")
        lines.append(f"  {'':<24}" + "".join(f"{n:>8}" for n in m["orders"]))
        for name, vals in m["profit"].items():
            lines.append(f"  {name:<24}" + "".join(f"{v:>8.0f}" for v in vals))
        if res["breakevens"]:
            lines.append("\nBreak-evens (fees only; ignores traffic and ad costs)")
            for b in res["breakevens"]:
                lines.append(f"  {b['channel']} beats {b['beats']} above {b['above_orders_per_month']:.0f} orders/month")
    if res["opportunity_score"] is not None:
        lines.append(f"\nOpportunity score (demand per competitor): {res['opportunity_score']}")
    return "\n".join(lines)
