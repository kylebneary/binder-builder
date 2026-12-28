"""Strategy search over sealed-product quantities.

The objective is a simulation output and is not linear -- do not reach for an MIP solver.
Each product is first swept on its own until buying more stops helping. Two products are then
searched as a full grid; beyond that, greedy marginal analysis mixes them. The singles-only
baseline is always evaluated and reported alongside the winner.
"""
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import StrEnum

import numpy as np

from app.sim.montecarlo import PullSampler, simulate
from app.sim.types import BoxSpec, CardPool, CostParams, SimResult, Strategy

# `simulate`'s signature. Searches take one so the service layer can pass a memoised version;
# this module stays unaware of any cache.
SimulateFn = Callable[..., SimResult]
Evaluate = Callable[[Strategy], SimResult]

# How far one product is swept: this many units, or this many packs for small products.
MAX_UNITS = 20
MAX_PACKS = 144
# How many units (or packs, for small products) may fail to improve before a sweep stops.
PATIENCE_UNITS = 3
PATIENCE_PACKS = 12
MAX_GREEDY_ROUNDS = 60


class Objective(StrEnum):
    MIN_EXPECTED_COST = "min_expected_cost"
    MIN_P90_COST = "min_p90_cost"
    MAX_COMPLETION_UNDER_BUDGET = "max_completion_under_budget"
    MIN_COST_FOR_TARGET_COMPLETION = "min_cost_for_target_completion"


@dataclass(slots=True)
class Target:
    """What to optimise for, with the numbers the constrained objectives need."""

    objective: Objective = Objective.MIN_EXPECTED_COST
    budget: float | None = None
    target_completion: float = 0.8
    confidence: float = 0.9

    def __post_init__(self) -> None:
        if self.objective is Objective.MAX_COMPLETION_UNDER_BUDGET and self.budget is None:
            raise ValueError("This objective needs a budget")


def p_cost_within(result: SimResult, budget: float) -> float:
    """P(NetCost <= budget), to the nearest percentile."""
    at_or_under = int(np.searchsorted(result.cost_percentiles, budget, side="right"))
    return max(at_or_under - 1, 0) / 100


def _completion_at(result: SimResult, confidence: float, n_needed: int) -> float:
    """The share of the needed cards that opening the sealed product yields, or better, with
    probability `confidence`."""
    if n_needed == 0:
        return 1.0
    remaining = result.remaining_percentiles[round(confidence * 100)]
    return 1.0 - float(remaining) / n_needed


def objective_key(target: Target, result: SimResult, n_needed: int) -> tuple[float, float]:
    """Lower is always better, so every objective can be minimised/sorted uniformly. The second
    part breaks ties on expected cost.

    Every strategy ends with the goal complete, because whatever is not pulled is bought. So
    "completion under a budget" means the chance that finishing costs no more than the budget,
    and "target completion" is about how much of the goal comes out of packs. A strategy that
    misses the target sorts after every one that meets it, closest first, so a search can climb
    towards the target from below.
    """
    objective = target.objective
    if objective is Objective.MIN_EXPECTED_COST:
        return (result.mean, 0.0)
    if objective is Objective.MIN_P90_COST:
        return (result.p90, result.mean)
    if objective is Objective.MAX_COMPLETION_UNDER_BUDGET:
        assert target.budget is not None
        return (-p_cost_within(result, target.budget), result.mean)
    completion = _completion_at(result, target.confidence, n_needed)
    if completion >= target.target_completion:
        return (0.0, result.mean)
    return (target.target_completion - completion, result.mean)


def _strategy_key(strategy: Strategy) -> tuple[tuple[int, int], ...]:
    return tuple(sorted((pid, qty) for pid, qty in strategy.units.items() if qty > 0))


def _dominated(product_id: int, boxes: dict[int, BoxSpec]) -> bool:
    """True if the same packs cost no more bought as some other product, so no best strategy can
    need this one. Box guarantees make a box more than its packs, so those are never compared.
    Every product in one search opens the same kind of pack (services/simulation_runs.py)."""
    box = boxes[product_id]
    if box.guarantees:
        return False
    for other_id, other in boxes.items():
        if other_id == product_id or other.guarantees or box.packs_per_box % other.packs_per_box:
            continue
        cost = other.unit_price * (box.packs_per_box // other.packs_per_box)
        # At equal cost the smaller product wins, then the lower id, so exactly one survives.
        if (cost, other.packs_per_box, other_id) < (
            box.unit_price, box.packs_per_box, product_id
        ):
            return True
    return False


class _Search:
    """One search: evaluates each strategy once and remembers its result."""

    def __init__(
        self, target: Target, boxes: dict[int, BoxSpec], n_needed: int, evaluate: Evaluate
    ) -> None:
        self.target = target
        self.boxes = boxes
        self.n_needed = n_needed
        self.evaluate = evaluate
        self.results: dict[tuple[tuple[int, int], ...], SimResult] = {}

    def key(self, units: dict[int, int]) -> tuple[float, float]:
        strategy = Strategy(units={pid: qty for pid, qty in units.items() if qty > 0})
        name = _strategy_key(strategy)
        if name not in self.results:
            self.results[name] = self.evaluate(strategy)
        return objective_key(self.target, self.results[name], self.n_needed)

    def sweep(self, product_id: int) -> int:
        """Try 1, 2, 3 ... units until more stops helping. Returns the best quantity."""
        packs = self.boxes[product_id].packs_per_box
        patience = max(PATIENCE_UNITS, PATIENCE_PACKS // packs)
        best, best_key = 0, self.key({})
        for quantity in range(1, max(MAX_UNITS, MAX_PACKS // packs) + 1):
            key = self.key({product_id: quantity})
            if key < best_key:
                best, best_key = quantity, key
            elif quantity - best >= patience:
                break
        return best

    def grid(self, product_a: int, product_b: int) -> None:
        # One past each product's own best: with some cards already coming from the other
        # product, neither is worth buying in larger numbers than it was alone.
        for a in range(self.sweep(product_a) + 2):
            for b in range(self.sweep(product_b) + 2):
                self.key({product_a: a, product_b: b})

    def greedy(self, product_ids: list[int], start: dict[int, int]) -> None:
        """From `start`, repeatedly make the best single change -- one unit more or less of one
        product -- until none improves the objective."""
        current, current_key = dict(start), self.key(start)
        for _ in range(MAX_GREEDY_ROUNDS):
            options = [
                {**current, pid: current.get(pid, 0) + step}
                for pid in product_ids
                for step in (1, -1)
                if current.get(pid, 0) + step >= 0
            ]
            best = min(options, key=self.key)
            if self.key(best) >= current_key:
                return
            current, current_key = best, self.key(best)


def search(
    objective: Objective | Target,
    pool: CardPool,
    boxes: dict[int, BoxSpec],
    params: CostParams,
    n_trials: int = 20_000,
    seed: int = 0,
    simulate_fn: SimulateFn = simulate,
) -> list[tuple[Strategy, SimResult]]:
    """Return ranked (strategy, result), best first. Always includes the singles-only baseline,
    and at least one unit of every product so each can be compared.

    Two-phase precision: candidates are found and ranked at a lower `n_trials` (<=5,000) for
    speed; the top few and the baseline are re-simulated at the full requested `n_trials` before
    the final ranking. Each `SimResult.n_trials` says which precision that row was run at.
    """
    target = objective if isinstance(objective, Target) else Target(objective)
    n_needed = int(pool.needed.sum())

    def evaluator(trials: int) -> Evaluate:
        sampler = PullSampler(pool, boxes, trials, seed)
        return lambda strategy: simulate_fn(
            strategy, pool, boxes, params, n_trials=trials, seed=seed, sampler=sampler
        )

    coarse_trials = min(n_trials, 5_000)
    run = _Search(target, boxes, n_needed, evaluator(coarse_trials))
    run.key({})
    for pid in boxes:
        run.key({pid: 1})

    worth_mixing = [pid for pid in boxes if not _dominated(pid, boxes)]
    if len(worth_mixing) == 2:
        run.grid(*worth_mixing)
    else:
        best_alone = {pid: run.sweep(pid) for pid in worth_mixing}
        if len(worth_mixing) > 2:
            # From nothing, and from the best single product: a greedy climb from nothing can
            # stall when one unit of everything makes things worse but several would not.
            leader = min(best_alone, key=lambda pid: run.key({pid: best_alone[pid]}))
            run.greedy(worth_mixing, {})
            run.greedy(worth_mixing, {leader: best_alone[leader]})

    def rank(name: tuple[tuple[int, int], ...]) -> tuple[float, float]:
        return objective_key(target, run.results[name], n_needed)

    ranked = sorted(run.results, key=rank)
    if n_trials > coarse_trials:
        refine = evaluator(n_trials)
        for name in {(), *ranked[:3]}:
            run.results[name] = refine(Strategy(units=dict(name)))
        ranked.sort(key=rank)
    return [(Strategy(units=dict(name)), run.results[name]) for name in ranked]


def _top_chase_rarity_indices(pool: CardPool, boxes: dict[int, BoxSpec], n: int = 3) -> list[int]:
    """Top-n needed rarities by (price x count) among outcomes with probability < 1.0 -- i.e.
    actual chase slots, not guaranteed-1.0 commons/uncommons."""
    chase_rarity_indices: set[int] = set()
    for box in boxes.values():
        for slot in box.pack.slots:
            if len(slot.probabilities) > 1:
                chase_rarity_indices.update(int(i) for i in slot.rarity_indices)

    scored: list[tuple[float, int]] = []
    for rarity_idx in chase_rarity_indices:
        of_rarity = pool.rarity_index == rarity_idx
        score = float((pool.prices * pool.needed)[of_rarity].sum())
        if score > 0:
            scored.append((score, rarity_idx))
    scored.sort(reverse=True)
    return [idx for _, idx in scored[:n]]


def _perturb_slot_probabilities(
    boxes: dict[int, BoxSpec], rarity_idx: int, factor: float
) -> dict[int, BoxSpec]:
    """Scale every outcome targeting `rarity_idx` by `factor`, renormalising the rest of that
    outcome's slot proportionally so probabilities still sum to 1.0."""
    perturbed: dict[int, BoxSpec] = {}
    for product_id, box in boxes.items():
        new_slots = []
        for slot in box.pack.slots:
            probs = slot.probabilities.copy()
            target_mask = slot.rarity_indices == rarity_idx
            if not target_mask.any():
                new_slots.append(slot)
                continue
            scaled = probs.copy()
            scaled[target_mask] *= factor
            other_mass = probs[~target_mask].sum()
            target_mass = scaled[target_mask].sum()
            if other_mass > 0:
                remaining = max(1.0 - target_mass, 0.0)
                scaled[~target_mask] = probs[~target_mask] / other_mass * remaining
            total = scaled.sum()
            if total > 0:
                scaled = scaled / total
            new_slots.append(replace(slot, probabilities=scaled))
        new_pack = replace(box.pack, slots=new_slots)
        perturbed[product_id] = replace(box, pack=new_pack)
    return perturbed


def _perturb_unit_price(boxes: dict[int, BoxSpec], factor: float) -> dict[int, BoxSpec]:
    return {pid: replace(box, unit_price=box.unit_price * factor) for pid, box in boxes.items()}


def sensitivity(
    strategy: Strategy,
    pool: CardPool,
    boxes: dict[int, BoxSpec],
    params: CostParams,
    n_trials: int = 20_000,
    seed: int = 0,
    baseline_strategy: Strategy | None = None,
    price_basis_pools: dict[str, CardPool] | None = None,
) -> dict:
    """Tornado analysis. Ship this -- it is not optional.

    Perturbs: top-3 needed chase rarities' pull rates (+/-50%), `liquidation_rate` (0.5-0.85),
    sealed unit price (+/-20%), and -- if `price_basis_pools` is given -- the price
    basis: the cheapest listing against the middle one. The highest listing is not used, because
    one unsold copy at $9,999 would decide the answer. Building those `CardPool`s needs
    `get_current_prices`, which requires DB access this DB-oblivious module can't do itself; the
    caller (service layer) builds them via `services/simulate.build_card_pool`'s `price_field`
    parameter and passes them in as
    `{"low": ..., "mid": ...}`. Omitted (the default) if the caller doesn't have them yet.

    Returns `{robust, baseline_mean, strategy_mean, factors: [{name, baseline_cost, low_cost,
    high_cost}]}`. `robust=False` if any perturbation flips which of (strategy, baseline) is
    cheaper -- the caller must surface this, not bury it in a number.
    """
    # Only the pull-rate factors change what comes out of the packs, so every other factor
    # reprices the same pulls instead of drawing them again.
    pulls = PullSampler(pool, boxes, n_trials, seed)

    def _mean(
        s: Strategy, b: dict[int, BoxSpec], p: CostParams, pl: CardPool | None = None
    ) -> float:
        same_packs = all(b[pid].pack is boxes[pid].pack for pid in s.units)
        return simulate(
            s, pl if pl is not None else pool, b, p, n_trials=n_trials, seed=seed,
            sampler=pulls if same_packs else None,
        ).mean

    baseline_strategy = baseline_strategy if baseline_strategy is not None else Strategy()
    base_mean = _mean(strategy, boxes, params)
    base_baseline_mean = _mean(baseline_strategy, boxes, params)
    base_favors_strategy = base_mean <= base_baseline_mean

    robust = True
    factors: list[dict] = []

    def _record(
        name: str, low: float, high: float, baseline_low: float, baseline_high: float
    ) -> None:
        nonlocal robust
        if (low <= baseline_low) != base_favors_strategy:
            robust = False
        if (high <= baseline_high) != base_favors_strategy:
            robust = False
        factors.append(
            {"name": name, "baseline_cost": base_mean, "low_cost": low, "high_cost": high}
        )

    for rarity_idx in _top_chase_rarity_indices(pool, boxes):
        low_boxes = _perturb_slot_probabilities(boxes, rarity_idx, 0.5)
        high_boxes = _perturb_slot_probabilities(boxes, rarity_idx, 1.5)
        _record(
            f"pull rate: {pool.rarities[rarity_idx]}",
            _mean(strategy, low_boxes, params),
            _mean(strategy, high_boxes, params),
            _mean(baseline_strategy, low_boxes, params),
            _mean(baseline_strategy, high_boxes, params),
        )

    low_params = replace(params, liquidation_rate=0.5)
    high_params = replace(params, liquidation_rate=0.85)
    _record(
        "liquidation_rate",
        _mean(strategy, boxes, low_params),
        _mean(strategy, boxes, high_params),
        _mean(baseline_strategy, boxes, low_params),
        _mean(baseline_strategy, boxes, high_params),
    )

    low_price_boxes = _perturb_unit_price(boxes, 0.8)
    high_price_boxes = _perturb_unit_price(boxes, 1.2)
    _record(
        "sealed unit price",
        _mean(strategy, low_price_boxes, params),
        _mean(strategy, high_price_boxes, params),
        base_baseline_mean,
        base_baseline_mean,
    )

    if price_basis_pools and {"low", "mid"} <= price_basis_pools.keys():
        low_pool = price_basis_pools["low"]
        mid_pool = price_basis_pools["mid"]
        _record(
            "price basis (low vs. mid)",
            _mean(strategy, boxes, params, low_pool),
            _mean(strategy, boxes, params, mid_pool),
            _mean(baseline_strategy, boxes, params, low_pool),
            _mean(baseline_strategy, boxes, params, mid_pool),
        )

    return {
        "robust": robust,
        "baseline_mean": base_baseline_mean,
        "strategy_mean": base_mean,
        "factors": factors,
    }
