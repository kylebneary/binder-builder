# binder-builder

A local-first Pokémon TCG toolkit: track what you own, compute the cheapest way to finish a set,
and design the binder you'll put it in.

Three pillars:

1. **Tracker** — Collectr-style collection management, per printing variant, with daily price
   history and portfolio value.
2. **Optimizer** — Monte Carlo simulation over pack and box pull rates to answer "singles, sealed,
   or both?" with a cost *distribution* rather than a point estimate, net of what duplicates
   resell for.
3. **Binder designer** — plan layouts including Michi-method spreads with multi-pocket art
   inserts, and export print-ready insert PDFs.

## Status

All three pillars work, from the browser and from the `bb` command line:

- **Tracker** — every English set, daily prices, keyboard entry, CSV import and export, holdings
  by storage slot, portfolio value over time.
- **Optimizer** — set, master set, grand master set, saved searches and hand-picked goals; ranked
  buying strategies with a cost range, a budget and a completion target; a check of how far the
  answer depends on the pull-rate estimates; a TCGplayer Mass Entry shopping list.
- **Binder designer** — drag and drop, automatic layouts (set order, rarity, Michi), art inserts
  over several pockets, print-ready insert PDFs.

What is left, and what is known to be missing, is in `docs/06-roadmap.md` and
`docs/07-data-backlog.md`.

## Documentation

| Doc | What it covers |
|---|---|
| `CLAUDE.md` | Context and working rules for Claude Code. **Read first.** |
| `docs/00-PRD.md` | What this is, who it's for, what it will not do |
| `docs/01-architecture.md` | Layers, adapters, jobs, testing strategy |
| `docs/02-data-model.md` | Full schema and the one rule that matters |
| `docs/03-data-sources.md` | Verified APIs, schemas, and the pull-rate problem |
| `docs/04-optimizer-spec.md` | The statistics. Read before touching `sim/`. |
| `docs/05-binder-spec.md` | Michi method, layout model, print export |
| `docs/06-roadmap.md` | Phased backlog with exit criteria |

## Stack

Python 3.11+ · FastAPI · SQLAlchemy 2.0 · Alembic · SQLite (Postgres-compatible) · NumPy · Typer
React 18 · TypeScript · Vite · TanStack Query · Tailwind

## Quick start

```bash
cp .env.example .env
make install        # then activate .venv, so that `bb` and `alembic` are found
make migrate
make api            # http://localhost:8000/health
make web            # http://localhost:5173, in a second terminal
```

Without `make` (it does not come with Windows), run the commands it lists in `Makefile` yourself.

Then load the data, in this order:

```bash
bb ingest cards --set sv8       # card metadata from pokemontcg.io, or --all
bb sync setmap                  # which TCGplayer group each set is
bb ingest prices                # today's prices from tcgcsv.com
bb sync sealedmap               # how many packs each sealed product holds
bb sync pullrates               # load data/pull_rates/*.yaml
```

Prices are published once a day, so run `bb ingest prices` daily to build up history. To fill in
past prices from tcgcsv's archive:

```bash
pip install -e ".[backfill]"
bb ingest prices --backfill --since 2026-01-01 --every 7
```

## After pulling a new version

```bash
make migrate
bb sync sealedmap && bb sync pullrates
```

Copy the database file first; it holds your collection. Evolution lines in Michi layouts need the
card data loaded once more with `bb ingest cards --all`.

## Data sources

Card metadata from [pokemontcg.io](https://docs.pokemontcg.io/); prices — including sealed
products — from [tcgcsv.com](https://tcgcsv.com/), which mirrors TCGplayer daily at ~20:00 UTC.
Both are free. Pull rates are **not** fetched: no authoritative source exists for English sets, so
they live as versioned YAML in `data/pull_rates/` with sources and confidence ratings attached.

## The honest caveat

Pull rates for English Pokémon product are unpublished. Every figure this tool uses is a community
estimate of unknown sample size. The optimizer therefore reports percentiles and runs sensitivity
analysis by default, and will tell you when a recommendation is not robust to plausible changes in
those estimates. Treat its output as a well-reasoned argument, not an oracle.
