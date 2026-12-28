"""DB <-> sim boundary. `sim/` never sees a Session (docs/01-architecture.md) -- this module is
the only place that translates ORM rows into the plain dataclasses `app/sim/*` consumes.

Reads already-synced `PullRateProfile`/`PackSlot`/`SlotOutcome`/`BoxConstraint` rows, not the
YAML -- `app/ingest/pullrates.py` is what turns YAML into those rows; by simulation time the DB
is the source the spec calls "a cache of it."
"""
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Card,
    CardVariant,
    Goal,
    GoalItem,
    PullRateProfile,
    SealedProduct,
)
from app.models.enums import Condition
from app.services.ownership import owned_quantities
from app.services.prices import get_current_prices
from app.sim.types import BoxSpec, CardPool, PackSpec, SlotSpec

PriceField = Literal["low", "market", "high"]


def _profile_rarities(profile: PullRateProfile) -> set[str]:
    rarities = {o.rarity for slot in profile.slots for o in slot.outcomes}
    rarities |= {bc.rarity for bc in profile.box_constraints}
    return rarities


@dataclass(slots=True)
class PoolBuildResult:
    pool: CardPool
    unpriced_needed_count: int
    # Needed cards no pack of this profile can hold (e.g. a promo rarity, or the unmodeled "Foil
    # Energy" slot some SV-era YAMLs note). They are in the pool and so in every strategy's cost,
    # always bought as singles. Reported so the UI can say how much of the total they are.
    uncovered_needed_price_sum: Decimal


def build_card_pool(
    db: Session,
    set_id: int,
    profile: PullRateProfile,
    goal_id: int,
    collection_id: int,
    price_field: PriceField = "market",
) -> PoolBuildResult:
    """Pool scope = every card_variant in the set matching a slot_outcome's (rarity, variant), or
    any variant of a box_constraint's rarity (a box guarantee isn't scoped to one variant), plus
    every card the goal needs that no pack of this profile can hold. Those last ones are never
    pulled, only bought, but they belong in every strategy's cost and shipping.

    `needed` mirrors services/goals.get_goal_need_list's definition of owned; an unpriced needed
    card is excluded from `needed` and counted in `unpriced_needed_count`, never silently priced
    at 0.

    `price_field` selects which price to use -- "low"/"high" build the alternate pools
    sensitivity analysis's price-basis perturbation needs (docs/04-optimizer-spec.md). A card
    with no low or high price keeps its market price, so all three pools need the same cards.
    """
    outcome_pairs = {(o.rarity, o.variant) for slot in profile.slots for o in slot.outcomes}
    box_rarities = {bc.rarity for bc in profile.box_constraints}

    pool_rows = db.execute(
        select(CardVariant, Card.rarity)
        .join(Card, CardVariant.card_id == Card.id)
        .where(Card.set_id == set_id, Card.rarity.in_(_profile_rarities(profile)))
    ).all()
    selected = [
        (variant, rarity)
        for variant, rarity in pool_rows
        if (rarity, str(variant.variant)) in outcome_pairs or rarity in box_rarities
    ]
    in_packs = {variant.id for variant, _ in selected}

    goal = db.get(Goal, goal_id)
    worst_condition = goal.target_condition if goal is not None else Condition.DMG
    owned = owned_quantities(db, collection_id, worst_condition=worst_condition)
    goal_rows = db.execute(
        select(CardVariant, Card.rarity, GoalItem.required_qty)
        .join(CardVariant, GoalItem.card_variant_id == CardVariant.id)
        .join(Card, CardVariant.card_id == Card.id)
        .where(GoalItem.goal_id == goal_id)
    ).all()
    needed_by_variant = {
        variant.id: required - owned.get(variant.id, 0)
        for variant, _, required in goal_rows
        if required > owned.get(variant.id, 0)
    }
    uncovered = [
        (variant, rarity)
        for variant, rarity, _ in goal_rows
        if variant.id in needed_by_variant and variant.id not in in_packs
    ]

    prices = get_current_prices(
        db,
        sorted({v.tcgplayer_product_id for v, _ in selected + uncovered if v.tcgplayer_product_id}),
    )

    def _price(variant: CardVariant) -> Decimal | None:
        if variant.tcgplayer_product_id is None or variant.tcgplayer_sub_type_name is None:
            return None
        current = prices.get((variant.tcgplayer_product_id, variant.tcgplayer_sub_type_name))
        if current is None:
            return None
        return current["market"] if current[price_field] is None else current[price_field]

    priced = [(variant, rarity, _price(variant)) for variant, rarity in selected + uncovered]
    unpriced_needed_count = sum(
        1 for variant, _, price in priced if price is None and variant.id in needed_by_variant
    )
    uncovered_needed_price_sum = sum(
        (
            price * needed_by_variant[variant.id]
            for variant, _, price in priced
            if price is not None and variant.id not in in_packs
        ),
        Decimal("0"),
    )
    # An unpriced card stays in the pool if packs can hold it: leaving it out would raise the
    # odds of every other card of its rarity.
    rows = [row for row in priced if row[2] is not None or row[0].id in in_packs]

    rarities = sorted(_profile_rarities(profile) | {rarity or "" for _, rarity, _ in rows})
    variants = sorted(
        {str(variant.variant) for variant, _, _ in rows} | {v for _, v in outcome_pairs}
    )
    pool = CardPool(
        variant_ids=np.array([v.id for v, _, _ in rows], dtype=np.int64),
        prices=np.array([float(price or 0) for _, _, price in rows], dtype=np.float64),
        rarity_index=np.array([rarities.index(r or "") for _, r, _ in rows], dtype=np.int32),
        variant_index=np.array(
            [variants.index(str(v.variant)) for v, _, _ in rows], dtype=np.int32
        ),
        needed=np.array(
            [0 if price is None else needed_by_variant.get(v.id, 0) for v, _, price in rows],
            dtype=np.int16,
        ),
        rarities=rarities,
        variants=variants,
    )
    return PoolBuildResult(
        pool=pool,
        unpriced_needed_count=unpriced_needed_count,
        uncovered_needed_price_sum=uncovered_needed_price_sum,
    )


def resolve_pull_rate_profile(db: Session, sealed_product: SealedProduct) -> PullRateProfile | None:
    """`pack_config_id` if explicitly set, else the target set's `is_default` profile. Nothing
    currently sets `pack_config_id` (a real, harmless gap -- see docs/06-roadmap.md's 2.7 shipped
    note), so the default-profile fallback is what every real lookup uses today; the explicit
    field stays honored for when a set someday has more than one profile.
    """
    if sealed_product.pack_config_id is not None:
        return db.get(PullRateProfile, sealed_product.pack_config_id)
    if sealed_product.set_id is None:
        return None
    return db.execute(
        select(PullRateProfile).where(
            PullRateProfile.set_id == sealed_product.set_id,
            PullRateProfile.is_default.is_(True),
        )
    ).scalars().first()


def build_box_spec(
    db: Session,
    sealed_product: SealedProduct,
    pool: CardPool,
    unit_price: Decimal | None,
    profile: PullRateProfile | None = None,
) -> BoxSpec | None:
    """None if this product can't be simulated -- no known pack count, no current price, or no
    resolvable profile. The caller must report that, never guess. An unpriced product in
    particular must not default to $0: a free pack wins every search.

    `profile` saves looking it up when the caller already has it. `pool` must have been built
    from that same profile: this only maps its rows into `PackSpec`/`BoxSpec`, it doesn't
    re-derive pool scope.
    """
    if not sealed_product.packs_per_unit or not unit_price:
        return None
    profile = profile or resolve_pull_rate_profile(db, sealed_product)
    if profile is None:
        return None

    slots = [
        SlotSpec(
            label=slot.label,
            repeat=slot.repeat,
            rarity_indices=np.array(
                [pool.rarities.index(o.rarity) for o in slot.outcomes], dtype=np.int32
            ),
            probabilities=np.array([o.probability for o in slot.outcomes], dtype=np.float64),
            variants=[o.variant for o in slot.outcomes],
        )
        for slot in profile.slots
    ]
    pack = PackSpec(cards_per_pack=profile.cards_per_pack, slots=slots)

    guarantees: dict[int, tuple[int, int]] = {}
    for bc in profile.box_constraints:
        if bc.rarity not in pool.rarities:
            continue
        idx = pool.rarities.index(bc.rarity)
        if bc.exact_per_box is not None:
            guarantees[idx] = (bc.exact_per_box, bc.exact_per_box)
        elif bc.min_per_box is not None or bc.max_per_box is not None:
            lo = bc.min_per_box or 0
            hi = bc.max_per_box if bc.max_per_box is not None else lo
            guarantees[idx] = (lo, hi)

    return BoxSpec(
        packs_per_box=sealed_product.packs_per_unit,
        pack=pack,
        unit_price=float(unit_price),
        guarantees=guarantees,
    )


def sealed_unit_price(db: Session, sealed_product: SealedProduct) -> Decimal | None:
    """A sealed product's own current price. tcgcsv's `subTypeName` is null for sealed goods and
    `app/ingest/tcgcsv.py` defaults it to "Normal" on ingest, so that's the fixed lookup key --
    not derived from `CardVariant` at all, sealed products have none.
    """
    prices = get_current_prices(db, [sealed_product.tcgplayer_product_id])
    current = prices.get((sealed_product.tcgplayer_product_id, "Normal"))
    return current["market"] if current else None
