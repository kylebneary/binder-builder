"""Caching + persistence for simulation runs (docs/02-data-model.md's `simulation_run` table).

Cache key = (goal, strategy, params, n_trials, seed, price_date, profile_version, inputs), per
docs/04-optimizer-spec.md's "Cache aggressively... hash that tuple and memoise" -- one row per
evaluated strategy point, not one row per search invocation, so re-running a search that revisits
an already-evaluated point is free.

`inputs` is a hash of the arrays handed to the simulator: which cards are still needed, their
prices, and the sealed products in the strategy. Owning a new card, editing the goal, or
reclassifying a sealed product changes it, so none of those can return an outdated answer.
"""
import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Goal, PricePoint, PullRateProfile, SealedProduct, SimulationRun
from app.services.collection import get_or_create_default_collection
from app.services.simulate import (
    build_box_spec,
    build_card_pool,
    resolve_pull_rate_profile,
    sealed_unit_price,
)
from app.sim.montecarlo import simulate
from app.sim.optimizer import Objective, search
from app.sim.optimizer import sensitivity as sim_sensitivity
from app.sim.types import BoxSpec, CardPool, CostParams, SimResult, Strategy


class UnsimulatableStrategyError(ValueError):
    """The strategy names a sealed product that cannot be simulated, e.g. one with no price."""


def _cost_params_dict(params: CostParams) -> dict:
    return asdict(params)


def compute_cache_key(
    goal_id: int,
    strategy: Strategy,
    params: CostParams,
    n_trials: int,
    seed: int,
    price_date: str,
    profile_version: str,
    inputs_hash: str,
) -> str:
    payload = {
        "goal_id": goal_id,
        "strategy": dict(sorted(strategy.units.items())),
        "params": _cost_params_dict(params),
        "n_trials": n_trials,
        "seed": seed,
        "price_date": price_date,
        "profile_version": profile_version,
        "inputs": inputs_hash,
    }
    blob = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _pool_hash(pool: CardPool) -> str:
    h = hashlib.sha256()
    for array in (
        pool.variant_ids, pool.needed, pool.prices, pool.rarity_index, pool.variant_index
    ):
        h.update(array.tobytes())
        h.update(b"|")
    h.update(json.dumps([pool.rarities, pool.variants]).encode("utf-8"))
    return h.hexdigest()


def _inputs_hash(pool_hash: str, strategy: Strategy, boxes: dict[int, BoxSpec]) -> str:
    """Pull rates are covered by `profile_version`; this adds the rest of what the simulator
    sees. Only the strategy's own products count, so picking different products to compare does
    not invalidate results they play no part in."""
    products = [
        [pid, boxes[pid].packs_per_box, boxes[pid].unit_price] for pid in sorted(strategy.units)
    ]
    return hashlib.sha256(json.dumps([pool_hash, products]).encode("utf-8")).hexdigest()


def _sim_result_dict(result: SimResult) -> dict:
    counts, edges = result.histogram
    return {
        "mean": result.mean,
        "sd": result.sd,
        "p10": result.p10,
        "p50": result.p50,
        "p90": result.p90,
        "p95": result.p95,
        "p_complete_from_sealed": result.p_complete_from_sealed,
        "expected_cards_remaining": result.expected_cards_remaining,
        "histogram_counts": counts.tolist(),
        "histogram_edges": edges.tolist(),
        "n_trials": result.n_trials,
        "seed": result.seed,
    }


def _sim_result_from_dict(data: dict) -> SimResult:
    fields = {k: v for k, v in data.items() if not k.startswith("histogram_")}
    histogram = (np.array(data["histogram_counts"]), np.array(data["histogram_edges"]))
    return SimResult(histogram=histogram, **fields)


def _latest_price_date(db: Session) -> str:
    """The daily price job ingests the whole catalogue in one batch (CLAUDE.md), so the global
    max `observed_on` is a fair proxy for "today's price snapshot date" -- falls back to today
    if the DB has no prices at all, so staleness is never silently invisible."""
    result = db.execute(select(func.max(PricePoint.observed_on))).scalar_one_or_none()
    return result.isoformat() if result else date.today().isoformat()


def _load_primary_profile(db: Session, set_id: int) -> PullRateProfile | None:
    return db.execute(
        select(PullRateProfile).where(
            PullRateProfile.set_id == set_id, PullRateProfile.is_default.is_(True)
        )
    ).scalars().first()


def _profile_version(profile: PullRateProfile) -> str:
    return f"{profile.id}:{profile.updated_at.isoformat()}"


def _resolve_boxes(
    db: Session,
    set_id: int,
    primary_profile: PullRateProfile,
    pool: CardPool,
    sealed_product_ids: set[int] | None = None,
) -> tuple[dict[int, BoxSpec], list[dict]]:
    """Every sealed product for the set (optionally filtered) that resolves to a usable
    `BoxSpec`, plus a reported reason for every one that doesn't -- never silently dropped.

    Only sealed products resolving to the SAME profile as the goal's set default are included:
    `pool`'s rarity/variant vocabulary is scoped to one profile, so a hypothetical sealed product
    using a different profile can't share it. No real set has more than one profile today.
    """
    stmt = select(SealedProduct).where(SealedProduct.set_id == set_id)
    if sealed_product_ids is not None:
        stmt = stmt.where(SealedProduct.id.in_(sealed_product_ids))
    products = db.execute(stmt).scalars().all()

    boxes: dict[int, BoxSpec] = {}
    unsimulatable: list[dict] = []
    for p in products:
        resolved_profile = resolve_pull_rate_profile(db, p)
        if resolved_profile is None:
            unsimulatable.append(
                {"sealed_product_id": p.id, "name": p.name, "reason": "no pull-rate profile"}
            )
            continue
        if resolved_profile.id != primary_profile.id:
            unsimulatable.append(
                {
                    "sealed_product_id": p.id,
                    "name": p.name,
                    "reason": "uses a different pull-rate profile than this goal's set default",
                }
            )
            continue
        price = sealed_unit_price(db, p)
        box = build_box_spec(db, p, pool, price)
        if box is None:
            reason = "no current price" if p.packs_per_unit else "no packs_per_unit"
            unsimulatable.append({"sealed_product_id": p.id, "name": p.name, "reason": reason})
            continue
        boxes[p.id] = box
    return boxes, unsimulatable


def _require_simulatable(
    strategy: Strategy, boxes: dict[int, BoxSpec], unsimulatable: list[dict]
) -> None:
    missing = sorted(set(strategy.units) - set(boxes))
    if not missing:
        return
    reasons = {u["sealed_product_id"]: f"{u['name']} ({u['reason']})" for u in unsimulatable}
    raise UnsimulatableStrategyError(
        "Cannot simulate: "
        + ", ".join(reasons.get(pid, f"sealed product {pid} (not in this set)") for pid in missing)
    )


class _RunCache:
    """`simulate`, reading and writing `simulation_run` rows. Matches `simulate`'s signature so
    `sim.optimizer.search` can use it directly.

    Rows are keyed by the trial count they really ran at: a search ranks most candidates at a
    coarse count, and storing those as full-precision runs would mislabel them. The caller
    commits.
    """

    def __init__(
        self, db: Session, goal_id: int, price_date: str, profile_version: str, pool: CardPool
    ) -> None:
        self.db = db
        self.goal_id = goal_id
        self.price_date = price_date
        self.profile_version = profile_version
        self.pool_hash = _pool_hash(pool)
        self.runs: dict[str, SimulationRun] = {}

    def _key(
        self,
        strategy: Strategy,
        boxes: dict[int, BoxSpec],
        params: CostParams,
        n_trials: int,
        seed: int,
    ) -> str:
        return compute_cache_key(
            self.goal_id, strategy, params, n_trials, seed, self.price_date,
            self.profile_version, _inputs_hash(self.pool_hash, strategy, boxes),
        )

    def run(
        self,
        strategy: Strategy,
        pool: CardPool,
        boxes: dict[int, BoxSpec],
        params: CostParams,
        n_trials: int = 20_000,
        seed: int = 0,
    ) -> SimulationRun:
        key = self._key(strategy, boxes, params, n_trials, seed)
        run = self.runs.get(key) or self.db.execute(
            select(SimulationRun).where(SimulationRun.cache_key == key)
        ).scalars().first()
        if run is None:
            result = simulate(strategy, pool, boxes, params, n_trials=n_trials, seed=seed)
            run = SimulationRun(
                goal_id=self.goal_id,
                params_json=_cost_params_dict(params),
                strategy_json=dict(sorted(strategy.units.items())),
                n_trials=n_trials,
                seed=seed,
                price_date=self.price_date,
                profile_version=self.profile_version,
                engine_version="0.1.0",
                cache_key=key,
                results_json=_sim_result_dict(result),
            )
            self.db.add(run)
            self.db.flush()
        self.runs[key] = run
        return run

    def simulate(
        self,
        strategy: Strategy,
        pool: CardPool,
        boxes: dict[int, BoxSpec],
        params: CostParams,
        n_trials: int = 20_000,
        seed: int = 0,
    ) -> SimResult:
        run = self.run(strategy, pool, boxes, params, n_trials=n_trials, seed=seed)
        return _sim_result_from_dict(run.results_json)


def run_and_cache(
    db: Session,
    goal_id: int,
    strategy: Strategy,
    params: CostParams,
    n_trials: int = 20_000,
    seed: int = 0,
) -> SimulationRun:
    goal = db.get(Goal, goal_id)
    if goal is None or goal.set_id is None:
        raise ValueError(f"Goal {goal_id} not found or has no set")
    profile = _load_primary_profile(db, goal.set_id)
    if profile is None:
        raise ValueError(f"No pull-rate profile for set {goal.set_id}")

    collection = get_or_create_default_collection(db)
    pool_result = build_card_pool(db, goal.set_id, profile, goal_id, collection.id)
    boxes, unsimulatable = _resolve_boxes(
        db, goal.set_id, profile, pool_result.pool, set(strategy.units)
    )
    _require_simulatable(strategy, boxes, unsimulatable)
    cache = _RunCache(
        db, goal_id, _latest_price_date(db), _profile_version(profile), pool_result.pool
    )
    run = cache.run(strategy, pool_result.pool, boxes, params, n_trials=n_trials, seed=seed)
    db.commit()
    db.refresh(run)
    return run


@dataclass(slots=True)
class SearchAndCacheResult:
    runs: list[SimulationRun] = field(default_factory=list)
    unsimulatable: list[dict] = field(default_factory=list)
    uncovered_needed_price_sum: Decimal = Decimal("0")


def run_search_and_cache(
    db: Session,
    goal_id: int,
    objective: Objective,
    params: CostParams,
    n_trials: int = 20_000,
    seed: int = 0,
    sealed_product_ids: set[int] | None = None,
) -> SearchAndCacheResult:
    goal = db.get(Goal, goal_id)
    if goal is None or goal.set_id is None:
        raise ValueError(f"Goal {goal_id} not found or has no set")
    profile = _load_primary_profile(db, goal.set_id)
    if profile is None:
        raise ValueError(f"No pull-rate profile for set {goal.set_id}")

    collection = get_or_create_default_collection(db)
    pool_result = build_card_pool(db, goal.set_id, profile, goal_id, collection.id)
    boxes, unsimulatable = _resolve_boxes(
        db, goal.set_id, profile, pool_result.pool, sealed_product_ids
    )

    cache = _RunCache(
        db, goal_id, _latest_price_date(db), _profile_version(profile), pool_result.pool
    )
    ranked = search(
        objective, pool_result.pool, boxes, params, n_trials=n_trials, seed=seed,
        simulate_fn=cache.simulate,
    )
    runs = [
        cache.run(
            strategy, pool_result.pool, boxes, params, n_trials=result.n_trials, seed=seed
        )
        for strategy, result in ranked
    ]
    db.commit()
    return SearchAndCacheResult(
        runs=runs,
        unsimulatable=unsimulatable,
        uncovered_needed_price_sum=pool_result.uncovered_needed_price_sum,
    )


def run_sensitivity(
    db: Session,
    goal_id: int,
    strategy: Strategy,
    params: CostParams,
    n_trials: int = 20_000,
    seed: int = 0,
) -> dict:
    """Tornado analysis for one strategy vs. the singles-only baseline. Not persisted as a
    `simulation_run` row -- it's a derived, multi-simulation analysis over a single strategy
    rather than a single reproducible run, and would need its own cache-key shape to be worth
    caching; the underlying `simulate()` calls are already cheap relative to a full `search()`.

    Builds the low/high price-basis pools `sim/optimizer.sensitivity()` needs via
    `build_card_pool`'s `price_field` parameter -- the piece Milestone B's `sensitivity()` deferred
    since it needs DB access. Note: `needed` is recomputed independently per price basis (a card
    priced under "market" but not "low"/"high", or vice versa, would shift which cards count as
    needed between the three pools) -- a known, minor edge case, not reconciled here.
    """
    goal = db.get(Goal, goal_id)
    if goal is None or goal.set_id is None:
        raise ValueError(f"Goal {goal_id} not found or has no set")
    profile = _load_primary_profile(db, goal.set_id)
    if profile is None:
        raise ValueError(f"No pull-rate profile for set {goal.set_id}")

    collection = get_or_create_default_collection(db)
    pool_result = build_card_pool(db, goal.set_id, profile, goal_id, collection.id)
    low_pool_result = build_card_pool(
        db, goal.set_id, profile, goal_id, collection.id, price_field="low"
    )
    high_pool_result = build_card_pool(
        db, goal.set_id, profile, goal_id, collection.id, price_field="high"
    )
    boxes, unsimulatable = _resolve_boxes(
        db, goal.set_id, profile, pool_result.pool, set(strategy.units)
    )
    _require_simulatable(strategy, boxes, unsimulatable)

    return sim_sensitivity(
        strategy,
        pool_result.pool,
        boxes,
        params,
        n_trials=n_trials,
        seed=seed,
        price_basis_pools={"low": low_pool_result.pool, "high": high_pool_result.pool},
    )
