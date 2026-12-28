from datetime import date
from decimal import Decimal

import pytest
from app.models import (
    Card,
    CardVariant,
    Collection,
    CollectionItem,
    Goal,
    PackSlot,
    PricePoint,
    PullRateProfile,
    SealedProduct,
    Set,
    SlotOutcome,
)
from app.models.enums import Condition, GoalType, Variant
from app.services.goals import get_goal_need_list, materialize_goal_items
from app.services.simulation_runs import (
    UnsimulatableStrategyError,
    run_and_cache,
    run_search_and_cache,
    run_sensitivity,
)
from app.sim.optimizer import Objective
from app.sim.types import CostParams, Strategy


def _seed(db):
    set_row = Set(ptcg_set_id="sv8", name="Surging Sparks", release_date=date(2024, 11, 8))
    db.add(set_row)
    db.flush()

    rare = Card(
        ptcg_card_id="sv8-1", set_id=set_row.id, number="1", number_sort=1, name="Charizard",
        rarity="Rare",
    )
    db.add(rare)
    db.flush()
    rare_holo = CardVariant(
        card_id=rare.id, variant=Variant.HOLOFOIL, tcgplayer_product_id=1001,
        tcgplayer_sub_type_name="Holofoil", is_canonical=True,
    )
    db.add(rare_holo)
    db.flush()
    db.add(
        PricePoint(
            tcgplayer_product_id=1001, sub_type_name="Holofoil", observed_on=date(2026, 8, 25),
            source="tcgcsv", market=Decimal("20.00"), low=Decimal("15.00"), high=Decimal("30.00"),
        )
    )

    profile = PullRateProfile(
        set_id=set_row.id, name="Surging Sparks - standard booster", cards_per_pack=1,
        is_default=True,
    )
    db.add(profile)
    db.flush()
    db.add(
        PackSlot(
            profile_id=profile.id, slot_index=1, label="rare", repeat=1,
            outcomes=[SlotOutcome(rarity="Rare", probability=1.0, variant="holofoil")],
        )
    )

    sealed = SealedProduct(
        set_id=set_row.id, tcgplayer_product_id=2001, name="Booster Box", packs_per_unit=4,
    )
    db.add(sealed)
    db.add(
        PricePoint(
            tcgplayer_product_id=2001, sub_type_name="Normal", observed_on=date(2026, 8, 25),
            source="tcgcsv", market=Decimal("5.00"),
        )
    )

    collection = Collection(name="My Collection", is_default=True)
    db.add(collection)
    db.commit()

    goal = Goal(name="Surging Sparks master set", goal_type=GoalType.MASTER_SET, set_id=set_row.id)
    db.add(goal)
    db.commit()
    materialize_goal_items(db, goal)

    return {
        "set": set_row, "goal": goal, "sealed": sealed, "profile": profile,
        "collection": collection, "rare_holo": rare_holo,
    }


def test_run_and_cache_persists_a_simulation_run(db):
    seeded = _seed(db)
    run = run_and_cache(
        db, seeded["goal"].id, Strategy(units={seeded["sealed"].id: 1}), CostParams(),
        n_trials=1000, seed=0,
    )
    assert run.id is not None
    assert run.goal_id == seeded["goal"].id
    assert run.n_trials == 1000
    assert "mean" in run.results_json


def test_run_and_cache_hits_cache_on_identical_request(db):
    seeded = _seed(db)
    strategy = Strategy(units={seeded["sealed"].id: 1})
    run1 = run_and_cache(db, seeded["goal"].id, strategy, CostParams(), n_trials=1000, seed=0)
    run2 = run_and_cache(db, seeded["goal"].id, strategy, CostParams(), n_trials=1000, seed=0)
    assert run1.id == run2.id


def test_run_and_cache_misses_on_changed_params(db):
    seeded = _seed(db)
    strategy = Strategy(units={seeded["sealed"].id: 1})
    run1 = run_and_cache(db, seeded["goal"].id, strategy, CostParams(), n_trials=1000, seed=0)
    run2 = run_and_cache(
        db, seeded["goal"].id, strategy, CostParams(liquidation_rate=0.9), n_trials=1000, seed=0
    )
    assert run1.id != run2.id


def test_run_search_and_cache_includes_baseline_and_ranks_results(db):
    seeded = _seed(db)
    result = run_search_and_cache(
        db, seeded["goal"].id, Objective.MIN_EXPECTED_COST, CostParams(), n_trials=1000, seed=0
    )
    assert not result.unsimulatable
    strategies = [tuple(r.strategy_json.items()) for r in result.runs]
    assert () in strategies  # singles-only baseline serializes to an empty dict
    means = [r.results_json["mean"] for r in result.runs]
    assert means == sorted(means)


def test_run_search_and_cache_reports_unsimulatable_products(db):
    seeded = _seed(db)
    unpriced_no_packs = SealedProduct(
        set_id=seeded["set"].id, tcgplayer_product_id=2002, name="Loose Pack",
        packs_per_unit=None,
    )
    db.add(unpriced_no_packs)
    db.commit()
    result = run_search_and_cache(
        db, seeded["goal"].id, Objective.MIN_EXPECTED_COST, CostParams(), n_trials=1000, seed=0
    )
    assert any(u["sealed_product_id"] == unpriced_no_packs.id for u in result.unsimulatable)


def test_run_sensitivity_includes_price_basis_factor(db):
    seeded = _seed(db)
    result = run_sensitivity(
        db, seeded["goal"].id, Strategy(units={seeded["sealed"].id: 1}), CostParams(),
        n_trials=1000, seed=0,
    )
    names = [f["name"] for f in result["factors"]]
    assert "price basis (low vs. high)" in names
    assert isinstance(result["robust"], bool)


def _add_unpriced_sealed(db, seeded) -> SealedProduct:
    sealed = SealedProduct(
        set_id=seeded["set"].id, tcgplayer_product_id=2003, name="Unpriced Blister",
        packs_per_unit=1,
    )
    db.add(sealed)
    db.commit()
    return sealed


def _search(db, seeded, **kwargs):
    return run_search_and_cache(
        db, seeded["goal"].id, Objective.MIN_EXPECTED_COST, CostParams(), n_trials=1000, seed=0,
        **kwargs,
    )


def test_unpriced_sealed_product_is_reported_not_treated_as_free(db):
    seeded = _seed(db)
    unpriced = _add_unpriced_sealed(db, seeded)
    result = _search(db, seeded)
    assert {
        "sealed_product_id": unpriced.id, "name": "Unpriced Blister", "reason": "no current price"
    } in result.unsimulatable
    assert all(str(unpriced.id) not in map(str, r.strategy_json) for r in result.runs)


def test_simulating_an_unpriced_product_directly_is_refused(db):
    seeded = _seed(db)
    strategy = Strategy(units={_add_unpriced_sealed(db, seeded).id: 1})
    with pytest.raises(UnsimulatableStrategyError, match="no current price"):
        run_and_cache(db, seeded["goal"].id, strategy, CostParams(), n_trials=100)
    with pytest.raises(UnsimulatableStrategyError, match="no current price"):
        run_sensitivity(db, seeded["goal"].id, strategy, CostParams(), n_trials=100)


def _baseline_mean(result) -> float:
    return next(r for r in result.runs if not r.strategy_json).results_json["mean"]


def test_search_reflects_cards_acquired_since_the_last_run(db):
    seeded = _seed(db)
    assert _baseline_mean(_search(db, seeded)) == pytest.approx(21.29)  # $20 card + shipping
    db.add(
        CollectionItem(
            collection_id=seeded["collection"].id, card_variant_id=seeded["rare_holo"].id
        )
    )
    db.commit()
    assert _baseline_mean(_search(db, seeded)) == 0


def test_run_and_cache_misses_when_pack_count_changes(db):
    seeded = _seed(db)
    strategy = Strategy(units={seeded["sealed"].id: 1})
    first = run_and_cache(db, seeded["goal"].id, strategy, CostParams(), n_trials=100)
    seeded["sealed"].packs_per_unit = 8
    db.commit()
    second = run_and_cache(db, seeded["goal"].id, strategy, CostParams(), n_trials=100)
    assert first.id != second.id


def test_repeated_search_reuses_rows_without_simulating(db, monkeypatch):
    seeded = _seed(db)
    first = _search(db, seeded)

    def fail(*args, **kwargs):
        raise AssertionError("simulated a cached strategy")

    monkeypatch.setattr("app.services.simulation_runs.simulate", fail)
    second = _search(db, seeded)
    assert [r.id for r in first.runs] == [r.id for r in second.runs]


def test_search_rows_record_the_trial_count_they_ran_at(db):
    seeded = _seed(db)
    result = run_search_and_cache(
        db, seeded["goal"].id, Objective.MIN_EXPECTED_COST, CostParams(), n_trials=6000, seed=0
    )
    assert all(r.n_trials == r.results_json["n_trials"] for r in result.runs)


def test_cards_packs_cannot_hold_are_in_every_total(db):
    seeded = _seed(db)
    promo = Card(
        ptcg_card_id="sv8-2", set_id=seeded["set"].id, number="2", number_sort=2, name="Promo",
        rarity="Promo",
    )
    db.add(promo)
    db.flush()
    db.add(
        CardVariant(
            card_id=promo.id, variant=Variant.NORMAL, tcgplayer_product_id=1002,
            tcgplayer_sub_type_name="Normal", is_canonical=True,
        )
    )
    db.add(
        PricePoint(
            tcgplayer_product_id=1002, sub_type_name="Normal", observed_on=date(2026, 8, 25),
            source="tcgcsv", market=Decimal("7.00"),
        )
    )
    db.commit()
    materialize_goal_items(db, seeded["goal"])
    result = _search(db, seeded)
    assert result.uncovered_needed_price_sum == Decimal("7.00")
    # Both cards in one order: the promo adds its price and no second shipping charge.
    assert _baseline_mean(result) == pytest.approx(20 + 7 + 1.29)


def test_condition_decides_what_counts_as_owned(db):
    seeded = _seed(db)
    db.add(
        CollectionItem(
            collection_id=seeded["collection"].id, card_variant_id=seeded["rare_holo"].id,
            quantity=1, condition=Condition.MP,
        )
    )
    db.commit()
    assert _baseline_mean(_search(db, seeded)) == 0
    seeded["goal"].target_condition = Condition.LP
    db.commit()
    assert _baseline_mean(_search(db, seeded)) == pytest.approx(21.29)
    detail = get_goal_need_list(db, seeded["goal"].id, seeded["collection"].id)
    assert [i.need_qty for i in detail.items] == [1]
