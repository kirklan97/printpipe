# PrintPipe

Personal tooling for a small 3D-printing shop (proof of concept).

- Researches product ideas using public marketplace listing data (competition level and typical price) before deciding what to print.
- Calculates cost of goods and margin per product.
- Checks model licenses and flags trademarked subjects before anything is sold.
- A future step will create **draft** listings in my own shop for manual review.

Single user, runs locally, no buyer data collected, not for resale. Etsy API access (when approved) is read-only public listing search; keys are supplied through an environment variable and never stored in this repository.

---

## Technical notes

A gated pipeline for finding, costing, and listing 3D-printed products. Pure Python 3.11+, no dependencies.

## Status

| Piece | State |
|---|---|
| Economics Analyst (`p3d calc`, `p3d cost`) | Working, tested |
| License + IP classifier, fifth-path routing | Working, tested |
| Gated workflow, human approvals, audit log | Working, tested |
| Trend Scout (`p3d scout`) | Logic tested offline; live Etsy/Trends calls not yet exercised, see below |
| STL Finder, Designer, Lister, image sourcing | Stubs with contracts in `p3d/agents/` |

## Quick start

```
python3 -m p3d calc --grams 35 --hours 1.2 --units-per-plate 6 \
    --price 14 --competitor-price 14 --demand 400 --competitors 120 --license "CC BY 4.0"

python3 -m p3d add "Desk cable organizer" --demand 400 --competitors 120 --competitor-price 14
python3 -m p3d model 1 --url <stl page> --license "Creative Commons - Attribution"
python3 -m p3d cost 1 --grams 35 --hours 1.2 --units-per-plate 6 --price 14
python3 -m p3d queue          # what is waiting on you
python3 -m p3d approve 1      # gate 1
python3 -m p3d testprint 1 pass   # gate 2
```

## Trend Scout

```
python3 -m p3d scout --ideas ideas.txt --market-json examples/sample_market.json \
    --trends-dir examples/trends --top 5 --dry-run        # offline demo (synthetic data)

export ETSY_API_KEY='keystring:shared_secret'             # live market data
python3 -m p3d scout --ideas ideas.txt --trends-dir my_trends --top 10
```

- **Ideas** are generic product keywords in `ideas.txt` (one per line). Brand/character ideas are rejected up front.
- **Etsy key:** register an app at etsy.com/developers. Etsy's header format is `keystring:shared_secret`, and new keys can sit as "pending approval" for days (403 until then). Personal keys are rate limited; the client paces and retries. Check Etsy's API terms for your use.
- **Trends:** export each keyword's chart as CSV from trends.google.com (5-year range) and save it as `<keyword_with_underscores>.csv` in a folder; pass `--trends-dir`. `--pytrends` exists but the library is archived and often rate-limited, so it fails soft.
- **Demand is inferred, not measured.** Etsy does not publish sales. Estimate = median(views / listing age x `conversion_rate`) x `sample_bias_shrink`. Calibrate these in `config.toml [scout]` against your first real sales.
- `examples/` data is synthetic, for format reference only.

**Channel comparison:** `p3d calc` now includes subscription fees and prints monthly profit by order volume plus break-evens (for example, Shopify vs Etsy). Channel fees live in `config.toml [channels.*]` with a `monthly_fee`; they were last checked 2026-11-30, so re-verify them. Break-evens ignore traffic and advertising costs, which usually matter more.

Run tests: `python3 -m unittest discover -s tests`

## How the safeguards are enforced

| Risk | Safeguard |
|---|---|
| Selling prints of a non-commercial STL | `licenses.py` classifies every license; NC, personal-use, unknown, and trademarked-character models are routed to `NEEDS_OWN_DESIGN` and can never be costed or listed |
| Trending but crowded | Opportunity score = demand per competitor; verdict is NO_GO below `min_opportunity_score` |
| Wasting printer time (print-to-order) | Verdict also requires `min_profit_per_printer_hour` |
| Agents going rogue | `workflow.py` state machine: approval, test print, and listing approval are human-only transitions |
| Bad physical quality | Listing cannot be drafted until a test print passes |
| Scraping bans | Agent contracts specify official APIs first |
| Photos | `agents/images.py`: renders and your own test-print photos first; AI scenes with disclosure; found images only if licensed |

## Calibrate before trusting a GO

Edit `config.toml`: filament prices, electricity rate, printer wear, and channel fees are starting estimates, not verified current rates. Replace them with your real spool costs and platform fee pages. The opportunity score is a heuristic; tune its threshold against your first real sales.

Not legal advice: the license classifier is conservative, and "unknown" means ask the creator.
