# 02 — Data Model

SQLite by default, Postgres-compatible. SQLAlchemy 2.0 typed ORM. Alembic for migrations from the
first commit — do not use `create_all` outside tests.

## The one rule that matters

**Prices attach to a card *variant*, not a card.** tcgcsv returns one price row per
`(productId, subTypeName)`. A single card can be a $1.50 Normal and a $28 Reverse Holofoil at the
same time, and a master-set goal needs both as separate line items. Every part of the system —
ownership, goals, pricing, simulation, binder slots — keys to `card_variant`.

## Entity overview

```
set ──< card ──< card_variant ──< collection_item
 │                    │
 │                    └──< goal_item
 │                    └──< binder_placement
 ├──< sealed_product
 └──< pull_rate_profile ──< pack_slot ──< slot_outcome
                        └──< box_constraint

price_point  (keyed by tcgplayer_product_id + sub_type_name; joined, not FK'd)
```

## Tables

### `set`
| Column | Type | Notes |
|---|---|---|
| id | PK | |
| ptcg_set_id | text unique | pokemontcg.io id, e.g. `sv8` |
| tcgplayer_group_id | int unique null | tcgcsv `groupId`; null until mapped |
| tcgplayer_set_code | text null | tcgcsv group `abbreviation`, the code Mass Entry expects; filled by `bb ingest prices` |
| name, series | text | |
| printed_total, total | int | `printed_total` excludes secret rares; `total` includes them |
| release_date | date | |
| ptcgo_code | text null | |
| symbol_url, logo_url | text null | |

### `card`
| Column | Type | Notes |
|---|---|---|
| id | PK | |
| set_id | FK set | |
| ptcg_card_id | text unique | e.g. `sv8-42` |
| number | text | keep as text — `TG12`, `SV045`, `H31` all exist |
| number_sort | int | derived, for ordering |
| name, supertype, rarity, artist | text | |
| subtypes, types, national_pokedex_numbers | JSON | |
| image_small, image_large | text | |
| evolves_from | str null | name of the card it evolves from; joins a line up for Michi clustering |
| dominant_color_lab | JSON null | cached from art, used by Michi auto-layout |

Index `(set_id, number_sort)`.

### `card_variant` ⭐
| Column | Type | Notes |
|---|---|---|
| id | PK | |
| card_id | FK card | |
| variant | text(32) | a base printing from the `Variant` enum (`normal`, `holofoil`, `reverse_holofoil`, `first_edition_normal/_holofoil`, `unlimited_normal/_holofoil`, `shadowless_normal/_holofoil`, the `unpriced` placeholder, ...) **or** a tagged printing's slug from `data/printing_tags.yaml` (`poke_ball_holo`, `prerelease`, `cosmos_holo`, `worlds_2024`, ...) |
| tcgplayer_product_id | int null | a tagged printing points at its own product, not the card's |
| tcgplayer_sub_type_name | text null | verbatim from tcgcsv, e.g. `Reverse Holofoil` |
| is_canonical | bool | the variant counted by a non-master set goal |
| is_special | bool | stamp, promo foil, event or error printing: Grand Master Set only |

Unique `(card_id, variant)`. Index `(tcgplayer_product_id, tcgplayer_sub_type_name)`.

Which variants exist for a card is **derived from the price feed**, not assumed: create a variant
for every `subTypeName` tcgcsv returns for that product ID. This handles era quirks (1st Edition in
WotC sets) without special-casing.

**Unpriced placeholder.** A card the feed doesn't price (or the matcher can't pin down yet) still
needs a row, because goals, binders and the collection all point at `card_variant`. Card ingest
gives every card with no printing one `variant = 'unpriced'` row: no product id (so no price,
shown as unpriced and never as $0), `is_canonical` true, `is_special` false. When the price ingest
later derives real printings for the card, the placeholder is retired: collection items, goal
items and binder pockets that pointed at it move to the card's canonical printing, then the row is
deleted (`app/ingest/placeholders.py`). Migration `e4b7c2a9d1f3` backfilled existing cards.

The UI separates *which printing* from *what it costs*: a printing the feed lists but hasn't
priced keeps its real name ("1st Edition holo") and shows "Unpriced" where the price goes. Only
the placeholder, where the printing itself isn't known, is named "Printing unknown".

**Editions (WotC era).** Jungle through Neo Destiny price each card as `1st Edition` / `Unlimited`
(non-holo) and `1st Edition Holofoil` / `Unlimited Holofoil`, giving `first_edition_*` and
`unlimited_*` rows. Base Set is the exception: its primary tcgcsv group (604) is only the later,
shadowed unlimited print (`normal` / `holofoil`), and TCGplayer sells 1st Edition and Shadowless
as a separate *group*, "Base Set (Shadowless)" (1663). Such a group is listed under
`edition_groups` in `data/printing_tags.yaml` with its own subTypeName mapping — there, `Unlimited`
means `shadowless_normal` — and adds rows to the set's cards without becoming its
`tcgplayer_group_id`. A Base Set card can therefore have up to five rows: `normal`/`holofoil`
(shadowed), `shadowless_*`, `first_edition_*`.

All edition printings are pulled from packs, so they are *not* `is_special`: a Master Set counts
every edition, a plain Set goal counts the canonical one. Canonical preference is the plain print,
then holo-only, then unlimited before 1st Edition (the copy a "complete the set" collector means);
an edition group sets `is_canonical` only for a card the primary group never matched (Impostor
Professor Oak), so the primary group's print otherwise stays canonical.

Printings TCGplayer sells as **separate products** — Poké Ball / Master Ball patterns, prerelease
and staff stamps, Cosmos holos, Worlds stamps — get one row each, keyed by the slug
`data/printing_tags.yaml` assigns their name tag (see `docs/03-data-sources.md`, step 4). Two
rules decide how they count:

- **Scope.** `scope: set` printings come from the set's own packs and count toward a Master Set;
  `scope: special` ones (`is_special`) count only toward a Grand Master Set. Stored on the row so
  goal queries stay plain SQL rather than consulting the YAML.
- **A stamp needs something to vary from.** If a card's *only* product is stamped — most
  prerelease promos and Worlds-stamped trainers were only ever released that way — the stamped
  product is the card's base printing, not a special one. So a Worlds stamp is a separate printing
  per year (`worlds_2023`, `worlds_2024`) whenever a card has more than one, and simply the card
  when it has one.

### `sealed_product`
| Column | Type | Notes |
|---|---|---|
| id | PK | |
| set_id | FK set null | null for multi-set products |
| tcgplayer_product_id | int unique | |
| name | text | |
| product_type | enum | `booster_pack`, `booster_bundle`, `blister_3pack`, `booster_box`, `etb`, `ultra_premium_collection`, `special_collection`, `tin`, `case`, `other` |
| packs_per_unit | int null | the field the simulator actually consumes |
| pack_config_id | FK pull_rate_profile null | which pack model these packs follow |
| msrp | numeric(10,2) null | |
| contains_promos | bool | ETBs and collections include non-pack cards; model separately |
| image_url | text null | |

`product_type` and `packs_per_unit` cannot be reliably parsed from names. Ship a curated
`data/sealed_map.yaml` keyed by product ID, and a review queue for unmapped sealed products.

### `price_point`
| Column | Type | Notes |
|---|---|---|
| id | PK | |
| tcgplayer_product_id | int | |
| sub_type_name | text | |
| observed_on | date | |
| source | text | `tcgcsv`, `pokemontcg`, `manual` |
| low, mid, high, market, direct_low | numeric(10,2) null | |
| currency | text | `USD` |

Unique `(tcgplayer_product_id, sub_type_name, observed_on, source)`. Index `(observed_on)`.

This is the fact table and will be by far the largest. Partition or prune on a retention policy
(keep daily for 90 days, weekly beyond) once it gets big.

Provide a view `current_price` selecting the latest `observed_on` per key — for sorting and filtering inside
a query. To read prices for known products use `services.prices.get_current_prices`, which looks up
only those products instead of grouping the whole table.

### `collection` / `collection_item`
`collection`: id, name, is_default.

`collection_item`: id, collection_id, **card_variant_id**, quantity, condition
(`NM|LP|MP|HP|DMG`), language, is_graded, grader, grade, acquired_price (numeric null),
acquired_on (date null), storage_location (text null), notes.

**One row per physical card, not per distinct holding.** A collector with fifteen copies of a card
has fifteen rows, because each copy sits in its own slot and a row holds one `storage_location`.
This replaced a `(collection_id, card_variant_id, condition, language, is_graded, grade)` unique
constraint in migration `b7e2d5a91c04`; under that key, importing a file with one line per physical
card silently collapsed duplicates and lost 1,723 of them (docs/07-data-backlog.md §4).

Unique `(collection_id, storage_location)`, **partial on `storage_location IS NOT NULL`** — one
slot holds one card, and the many rows with no recorded location must not all collide on NULL. The
same `CREATE UNIQUE INDEX … WHERE` syntax works on SQLite and Postgres.

`quantity` stays on the row for copies that are genuinely indistinguishable: an import whose file
carries a quantity column but no locations (Collectr, Deckbox) writes one row of quantity N rather
than fabricating N slots it does not know. **So a roll-up is always `SUM(quantity)`, never
`COUNT(*)`.**

Upsert identity is the slot whenever a location is known — which is what makes re-importing the
same file idempotent rather than duplicating every row — and falls back to the old natural key when
it is not. See `services/collection.upsert_collection_item`.

#### Rolling physical cards back up
View `collection_holding` groups by `(collection_id, card_variant_id, condition, language,
is_graded, grade)` and sums quantity: the historical one-row-per-holding shape, for ad-hoc SQL.

The application does not read that view — `services/portfolio.list_holdings(group_by=…)` groups in
Python, because it needs the card/set joins and current prices in the same pass. The caller chooses
what makes two copies the same holding from `HoldingGroupKey`: condition, language, graded, grade,
location. **The card variant is always in the key** — merging a Holofoil with a Normal would make
`market_price` meaningless, since price identity is `(tcgplayer_product_id, sub_type_name)` and not
the card. Including `location` expands every slot into its own row; omitting it gives the library
view. `test_service_portfolio.py` asserts the view and the service agree on the default keys, which
is what keeps two implementations of one rule honest.

### `sealed_holding`
id, collection_id, sealed_product_id, quantity, acquired_price, acquired_on, is_opened.

### `goal` / `goal_item`
`goal`: id, name, goal_type (`set`, `master_set`, `grand_master_set`, `filter`, `custom`), set_id null, filter_json,
target_condition, created_at. `target_condition` is the worst condition that counts as owned:
`NM` ignores played copies, `DMG` (the default) counts every copy.

`goal_item`: goal_id, card_variant_id, required_qty (default 1).

Materialise `goal_item` when the goal is created or the set is updated. Do not evaluate a filter on
every read — the optimizer hits this table hundreds of thousands of times per simulation and it
must be a plain join.

The five types differ only in where `goal_item` comes from:

| Type | Items come from | Resync |
|---|---|---|
| `set` | canonical variants of `set_id` | re-derived |
| `master_set` | every non-special variant of `set_id` (pack printings) | re-derived |
| `grand_master_set` | every variant of `set_id`, stamps and promos included | re-derived |
| `filter` | `services/cards.py` run over `filter_json` | re-derived, so "every Pikachu" picks up new sets |
| `custom` | hand edits (`POST /goals/{id}/items`) | **no-op**: the rows *are* the goal |

`filter_json` keys are `CardQuery` field names (`pokedex_numbers`, `artists`, `types`, `subtypes`,
`set_ids`, `rarities`, `variant_scope`, price and year bounds, ...). The singular keys older goals were
saved with (`set_id`, `rarity`, `artist`, `supertype`) are still read. `owned` is never stored: a goal
whose membership depended on ownership would shrink with every purchase and could never show
progress.

Only `custom` goals accept hand edits. A rule-built goal is converted first (`convert-to-custom`),
which freezes its current items. Editing it in place would be silently undone by the next resync.

For `filter` and `custom` goals `set_id` is **derived**: it is set when every item belongs to one
set, otherwise null. The optimizer prices sealed product, which is per set, so a null `set_id` means
the goal gets a singles cost and no optimizer run.

**Matching JSON list columns.** `card.types`, `subtypes` and `national_pokedex_numbers` are JSON
lists, and "contains X" has no spelling shared by SQLite (`json_each`) and Postgres (`@>`). The search
matches the JSON *text* instead, with element boundaries (`[25]`, `[25,`, ` 25,`, ` 25]`), which is
exact because these columns are always written as `json.dumps` output and Postgres' `JSON` type keeps
text verbatim. Switching the columns to `JSONB` would break that and need a dialect-specific path.

### Pull-rate model
`pull_rate_profile`: id, set_id, name, cards_per_pack, source_urls (JSON), sample_packs int null,
confidence (`high|medium|low`), notes, effective_from, is_default.

`pack_slot`: id, profile_id, slot_index, label.

`slot_outcome`: id, pack_slot_id, rarity (text, matches `card.rarity`), probability (float),
pool_filter_json null.

Probabilities within a slot must sum to 1.0 ± 1e-6 — enforce in a Pydantic validator at load time
and fail loudly, not at simulation time.

`box_constraint`: id, profile_id, rarity, min_per_box, max_per_box, exact_per_box, scope
(`box|case`). This is what breaks pack independence and forces Monte Carlo.

These tables are loaded from `data/pull_rates/*.yaml` by an idempotent sync command. YAML is the
source of truth; the DB is a cache of it.

**Known gap, found authoring real profiles (2026-08-25):** `pull_rate_profile.set_id` is a single
set, and `slot_outcome.rarity` is validated against that one set's `card.rarity` values
(`app/ingest/pullrates.py`). That breaks for products whose hit slot draws from a *different*
set's card pool — e.g. Crown Zenith (`swsh12pt5`) packs pull Galarian Gallery cards, which
pokemontcg.io (and this project's ingest) puts in a separate set row, `swsh12pt5gg`. The same
pattern exists for every "Trainer Gallery" split (Brilliant Stars/Lost Origin/Astral
Radiance/Silver Tempest + their `*tg` sibling sets). No profile has been authored for any of
these yet as a result — either `slot_outcome` needs an optional `set_id` override, or
`pull_rate_profile` needs to support more than one contributing set, before one can be.

### `simulation_run`
id, goal_id, created_at, params_json, strategy_json, n_trials, results_json, engine_version.

Persist every run. Reproducibility matters when the answer changes because prices moved rather
than because the model changed — store the price `observed_on` used, and the RNG seed.

### Binder
`binder`: id, name, rows, cols, pages, is_side_loading, gutter_mm, notes.

There is deliberately no `binder_page` table — a page has no attributes of its own beyond its
index, and materialising empty pages just creates rows to keep in sync. Pages are implied by
`binder.pages` and referenced by `page_index` on placements.

`binder_placement`: id, binder_id, page_index, row, col, row_span, col_span, kind
(`card|insert|empty`), card_variant_id null, insert_asset_id null, spans_gutter bool, z_order.

`insert_asset`: id, name, image_path, width_pockets, height_pockets, dpi, source_note.

Placements are rectangles on the pocket grid. Enforce non-overlap in the service layer with an
interval check, and add a DB-level uniqueness guard on the top-left `(binder_id, page_index, row,
col)` as a cheap backstop. Both exist: `services.binder.apply_batch` runs the interval check over
every affected spread before committing, and migration `a1f4c9d7e2b3` adds the unique index. The
index only catches two placements claiming the same top-left pocket -- overlap between spans
anchored at different cells is not expressible as a unique constraint and stays the service
layer's job.

`col` means one of two things depending on `spans_gutter`, and getting this wrong silently
corrupts layouts:

- `spans_gutter = false` -- `col` is **per page**, 0..cols-1.
- `spans_gutter = true` -- the row is stored on the **even (left) page** of its spread and `col` is
  in **spread** coordinates, 0..(2*cols)-1, so a single rectangle can straddle the gutter.

`backend/app/binder/layout.py` documents the mapping and `to_spread_rect` implements it.

### Foreign keys on SQLite

SQLite ignores `ON DELETE CASCADE` unless `PRAGMA foreign_keys` is ON, and the pragma is
per-connection, not per-database. `app/db.py` sets it via `enable_sqlite_foreign_keys` on every
connection the app opens. Any code that builds its own SQLite engine -- the test fixtures do --
must call it too, or cascades silently no-op there while working in production and on Postgres.

## Migration and idempotency

Every ingest must be re-runnable without duplicating rows: upsert on the natural keys above. The
daily price job in particular will be re-run by hand during development.
