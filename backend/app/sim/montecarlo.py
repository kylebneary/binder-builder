"""Vectorised Monte Carlo engine. The primary source of truth.

PERFORMANCE CONTRACT: 100,000 trials of a 36-pack box over a ~200-card set in under 2 seconds.
That is only reachable by drawing all trials at once against integer card indices. A per-pack
Python loop is roughly 100x too slow and will make the UI unusable -- design for NumPy from
the first line rather than optimising later.

Scatter-adding pulled cards into a (n_trials, n_pool) count matrix uses `np.bincount` on a flat
`trial*n_pool + card` index, not `np.add.at` (unbuffered, much slower at this scale): every hit
across every slot/repeat/guarantee is appended to one list and bincount'd once at the end.

COMMON RANDOM NUMBERS: the nth unit of a product always opens to the same cards for a given seed,
whatever else the strategy holds. Strategies are therefore compared on the same luck, so a
difference in their means is a real difference and not two different draws -- and `PullSampler`
can build "k + 1 boxes" by opening one more box instead of starting again from nothing.
"""
import numpy as np

from app.sim.types import BoxSpec, CardPool, CostParams, SimResult, Strategy

# Recorded with every saved run. Raise it when a change here can change a result, so runs saved by
# older code are not reused.
ENGINE_VERSION = "0.2.0"

_PERCENTS = np.arange(101)


def _draw_box_guarantees(
    box: BoxSpec, pool: CardPool, n_boxes: int, n_trials: int, rng: np.random.Generator
) -> np.ndarray | None:
    """Sample without replacement from each guaranteed rarity's pool, per (trial, box) instance,
    and ADD the result on top of the independent slot draws in `draw_boxes` -- a documented
    simplification (see docs/06-roadmap.md's 2.7 shipped note): this does not renormalise the
    regular slot outcomes to exclude the now-satisfied guarantee, so in the rare case the same
    rarity is also hit by an ordinary slot roll in the same box, that box can end up with one
    more copy than a strictly collated model would produce. No real `box_constraint` data exists
    yet to make getting this exactly right the load-bearing gap it will eventually be.

    Returns flat `trial*n_pool + card` indices (one per guaranteed hit), or None if there are no
    guarantees or no candidate cards for any of them.
    """
    if not box.guarantees:
        return None
    n_pool = len(pool.variant_ids)
    hits: list[np.ndarray] = []
    for rarity_idx, (lo, hi) in box.guarantees.items():
        candidates = np.flatnonzero(pool.rarity_index == rarity_idx)
        if candidates.size == 0:
            continue
        n_instances = n_trials * n_boxes
        target = (
            np.full(n_instances, lo, dtype=np.int64)
            if lo == hi
            else rng.integers(lo, hi + 1, size=n_instances)
        )
        target = np.minimum(target, candidates.size)

        # Random-key argsort: sorting each row's random keys gives a uniform random permutation
        # of column positions: the first target[row] of them is a uniform sample without
        # replacement, drawn for every (trial, box) instance in one vectorised pass.
        keys = rng.random((n_instances, candidates.size))
        order = np.argsort(keys, axis=1)
        positions = np.arange(candidates.size)[None, :]
        take_mask = positions < target[:, None]
        instance_idx, position_idx = np.nonzero(take_mask)
        chosen_cards = candidates[order[instance_idx, position_idx]]

        trial_of_instance = instance_idx // n_boxes
        hits.append(trial_of_instance.astype(np.int64) * n_pool + chosen_cards)
    if not hits:
        return None
    return np.concatenate(hits)


def _draw_slots(
    box: BoxSpec, pool: CardPool, n_packs: int, n_trials: int, rng: np.random.Generator
) -> list[np.ndarray]:
    """Flat `trial*n_pool + card` indices for every ordinary slot draw.

    One uniform number decides both the outcome and the card within it: where the number falls
    inside the outcome's share of [0, 1) picks the card, every card being equally likely.
    """
    n_pool = len(pool.variant_ids)
    variant_lookup = {name: i for i, name in enumerate(pool.variants)}
    trial_offsets = (np.arange(n_trials, dtype=np.int64) * n_pool)[:, None]
    hits: list[np.ndarray] = []

    for slot in box.pack.slots:
        candidates = [
            np.flatnonzero(
                (pool.rarity_index == rarity_idx)
                & (pool.variant_index == variant_lookup.get(variant, -1))
            )
            for rarity_idx, variant in zip(slot.rarity_indices, slot.variants, strict=True)
        ]
        sizes = np.array([c.size for c in candidates])
        if sizes.sum() == 0:
            continue
        cards = np.concatenate(candidates)
        starts = np.cumsum(sizes) - sizes
        upper = np.cumsum(slot.probabilities)
        upper /= upper[-1]
        lower = np.concatenate([[0.0], upper[:-1]])
        width = np.maximum(upper - lower, np.finfo(float).tiny)

        for _ in range(slot.repeat):
            u = rng.random((n_trials, n_packs))
            if sizes.size == 1:
                hits.append((cards[(u * sizes[0]).astype(np.int64)] + trial_offsets).ravel())
                continue
            outcome = np.searchsorted(upper, u, side="right")
            size = sizes[outcome]
            within = ((u - lower[outcome]) / width[outcome] * size).astype(np.int64)
            position = starts[outcome] + np.minimum(within, size - 1)
            # An outcome with no card in this pool (a rarity with no priced printing) yields
            # nothing rather than being spread over the others.
            found = size > 0
            hits.append((cards[position * found] + trial_offsets)[found])
    return hits


def draw_boxes(
    box: BoxSpec, pool: CardPool, n_boxes: int, n_trials: int, rng: np.random.Generator
) -> np.ndarray:
    """Return a (n_trials, n_pool) int16 count matrix of cards pulled.

    Guarantees are additive on top of independent slot draws rather than replacing or
    renormalising them (see `_draw_box_guarantees`'s docstring). Aggregate counts are all this
    returns, so no per-pack bookkeeping is needed.
    """
    n_pool = len(pool.variant_ids)
    n_packs = box.packs_per_box * n_boxes
    if n_pool == 0 or n_packs == 0 or n_trials == 0:
        return np.zeros((n_trials, n_pool), dtype=np.int16)

    hits = _draw_slots(box, pool, n_packs, n_trials, rng)
    guarantee_hits = _draw_box_guarantees(box, pool, n_boxes, n_trials, rng)
    if guarantee_hits is not None:
        hits.append(guarantee_hits)
    if not hits:
        return np.zeros((n_trials, n_pool), dtype=np.int16)

    counts = np.bincount(np.concatenate(hits), minlength=n_trials * n_pool)
    return counts.reshape(n_trials, n_pool).astype(np.int16)


class PullSampler:
    """Cards pulled from 0..k units of each product, built up one unit at a time and remembered.

    A search asks for the same product at many quantities. Keeping the running totals turns
    "open 1, then 2, then 3 ... boxes from scratch" into opening each box once.
    """

    # Oldest totals are dropped past this. A dropped quantity is redrawn, identically, if needed.
    MAX_BYTES = 256 * 1024 * 1024

    def __init__(
        self, pool: CardPool, boxes: dict[int, BoxSpec], n_trials: int, seed: int
    ) -> None:
        self.pool = pool
        self.boxes = boxes
        self.n_trials = n_trials
        self.seed = seed
        self._totals: dict[tuple[int, int], np.ndarray] = {}

    def pulled(self, product_id: int, quantity: int) -> np.ndarray:
        """(n_trials, n_pool) counts from `quantity` units. Read-only: it is the cached array."""
        have = quantity
        while have > 0 and (product_id, have) not in self._totals:
            have -= 1
        if have > 0:
            total = self._totals[product_id, have]
        else:
            total = np.zeros((self.n_trials, len(self.pool.variant_ids)), dtype=np.int16)
        for unit in range(have + 1, quantity + 1):
            rng = np.random.default_rng([self.seed, product_id, unit])
            total = total + draw_boxes(self.boxes[product_id], self.pool, 1, self.n_trials, rng)
        if quantity > 0:
            self._totals[product_id, quantity] = total
            while len(self._totals) > 1 and len(self._totals) * total.nbytes > self.MAX_BYTES:
                del self._totals[next(iter(self._totals))]
        return total


def singles_cost(still_needed: np.ndarray, pool: CardPool, params: CostParams) -> np.ndarray:
    """Vectorised over trials. `still_needed` is (n_trials, n_pool) copies left to buy after this
    trial's pulls. Mirrors services/costs.singles_cost's seller-consolidation shipping model in
    float (money stays Decimal at that boundary; the simulator is float throughout per
    CLAUDE.md's carve-out)."""

    def ordered(counts: np.ndarray, prices: np.ndarray) -> np.ndarray:
        orders = np.ceil(counts.sum(axis=1) / params.cards_per_order)
        subtotal = counts @ prices
        return subtotal * (1.0 + params.sales_tax_rate) + orders * params.shipping_per_order

    one_by_one = ordered(still_needed, pool.prices)
    if params.bulk_lot_price is None:
        return one_by_one
    bulk = pool.prices <= params.bulk_threshold
    lot = np.where(still_needed[:, bulk].any(axis=1), params.bulk_lot_price, 0.0)
    with_lot = ordered(still_needed[:, ~bulk], pool.prices[~bulk])
    return np.minimum(one_by_one, with_lot + lot * (1.0 + params.sales_tax_rate))


def liquidation_value(dupes: np.ndarray, pool: CardPool, params: CostParams) -> np.ndarray:
    """Duplicates net resale, floored at zero below params.resale_floor."""
    sellable = pool.prices >= params.resale_floor
    return dupes[:, sellable] @ (pool.prices[sellable] * params.liquidation_rate)


def simulate(
    strategy: Strategy,
    pool: CardPool,
    boxes: dict[int, BoxSpec],
    params: CostParams,
    n_trials: int = 20_000,
    seed: int = 0,
    sampler: PullSampler | None = None,
) -> SimResult:
    """NetCost = SealedCost + SinglesCost(remaining) - Liquidation(dupes).

    `sampler` only saves work: pass one to share pulls between strategies. It must have been
    built from the same pool layout, packs, trial count and seed.
    """
    units = {pid: qty for pid, qty in strategy.units.items() if qty > 0}
    needed = pool.needed.astype(np.int16)

    if units:
        sampler = sampler or PullSampler(pool, boxes, n_trials, seed)
        pulled = np.zeros((n_trials, len(needed)), dtype=np.int16)
        for pid, qty in units.items():
            pulled += sampler.pulled(pid, qty)
        sealed_subtotal = sum(boxes[pid].unit_price * qty for pid, qty in units.items())
        sealed_cost = sealed_subtotal * (1.0 + params.sales_tax_rate) + params.sealed_shipping
    else:
        # Buying only singles involves no luck, so one row stands for every trial.
        pulled = np.zeros((1, len(needed)), dtype=np.int16)
        sealed_cost = 0.0

    still_needed = np.maximum(needed - pulled, 0)
    dupes = np.maximum(pulled - needed, 0)
    net_cost = (
        sealed_cost
        + singles_cost(still_needed, pool, params)
        - liquidation_value(dupes, pool, params)
    )
    remaining = still_needed.sum(axis=1)
    if not units:
        net_cost = np.full(n_trials, net_cost[0])
        remaining = np.full(n_trials, remaining[0])

    counts, edges = np.histogram(net_cost, bins=30)
    percentiles = np.percentile(net_cost, _PERCENTS)

    return SimResult(
        mean=float(net_cost.mean()),
        sd=float(net_cost.std(ddof=1)) if n_trials > 1 else 0.0,
        p10=float(percentiles[10]),
        p50=float(percentiles[50]),
        p90=float(percentiles[90]),
        p95=float(percentiles[95]),
        p_complete_from_sealed=float((remaining == 0).mean()),
        expected_cards_remaining=float(remaining.mean()),
        cost_percentiles=percentiles,
        remaining_percentiles=np.percentile(remaining, _PERCENTS),
        histogram=(counts, edges),
        n_trials=n_trials,
        seed=seed,
    )
