from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.routers.cards import to_card_query
from app.api.schemas import (
    GoalDetailOut,
    GoalIn,
    GoalItemsEditIn,
    GoalItemsEditOut,
    GoalOut,
    MassEntryBatchOut,
    RankedStrategyOut,
    SensitivityIn,
    SensitivityOut,
    SimResultOut,
    SimulateIn,
    SimulateResponseOut,
    StrategyOut,
    UnsimulatableProductOut,
)
from app.models.enums import Condition, GoalType
from app.services import goals as goals_service
from app.services.cards import variant_ids
from app.services.collection import get_or_create_default_collection
from app.services.goals import GoalEditError, GoalTypeError
from app.services.simulation_runs import (
    UnsimulatableStrategyError,
    run_search_and_cache,
    run_sensitivity,
    sim_result_from_dict,
)
from app.sim.optimizer import Target, p_cost_within
from app.sim.types import Strategy

router = APIRouter(prefix="/goals", tags=["goals"])


@router.get("", response_model=list[GoalOut])
def list_goals(db: Session = Depends(get_db)) -> list[GoalOut]:
    return [GoalOut.model_validate(g) for g in goals_service.list_goals(db)]


@router.post("", response_model=GoalOut, status_code=201)
def create_goal(body: GoalIn, db: Session = Depends(get_db)) -> GoalOut:
    try:
        goal_type = GoalType(body.goal_type)
        target_condition = Condition(body.target_condition)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    filter_json = body.filter_json
    card_variant_ids = list(body.card_variant_ids)
    if body.query is not None:
        query = to_card_query(body.query)
        if goal_type == GoalType.FILTER:
            filter_json = query.to_goal_filter()
        elif goal_type == GoalType.CUSTOM:
            # A snapshot: the search's matches as of now, ownership filter included -- "the
            # Charizards I am missing today" is a fine fixed list, unlike a live one.
            collection = get_or_create_default_collection(db)
            card_variant_ids += variant_ids(db, query, collection_id=collection.id)

    try:
        goal = goals_service.create_goal(
            db,
            name=body.name,
            goal_type=goal_type,
            set_id=body.set_id,
            filter_json=filter_json,
            target_condition=target_condition,
            card_variant_ids=card_variant_ids,
        )
    except GoalEditError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return GoalOut.model_validate(goal)


@router.get("/{goal_id}", response_model=GoalDetailOut)
def get_goal_detail(goal_id: int, db: Session = Depends(get_db)) -> GoalDetailOut:
    collection = get_or_create_default_collection(db)
    detail = goals_service.get_goal_need_list(db, goal_id, collection.id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Goal {goal_id} not found")
    return GoalDetailOut.model_validate(detail)


@router.delete("/{goal_id}", status_code=204)
def delete_goal(goal_id: int, db: Session = Depends(get_db)) -> None:
    deleted = goals_service.delete_goal(db, goal_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Goal {goal_id} not found")


@router.post("/{goal_id}/items", response_model=GoalItemsEditOut)
def edit_goal_items(
    goal_id: int, body: GoalItemsEditIn, db: Session = Depends(get_db)
) -> GoalItemsEditOut:
    """Add and remove cards on a custom goal. 409 for any other type -- see
    services.goals.edit_goal_items for why rule-built goals refuse hand edits."""
    add = list(body.add)
    if body.add_query is not None:
        collection = get_or_create_default_collection(db)
        add += variant_ids(db, to_card_query(body.add_query), collection_id=collection.id)
    try:
        result = goals_service.edit_goal_items(db, goal_id, add=add, remove=body.remove)
    except GoalTypeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except GoalEditError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(status_code=404, detail=f"Goal {goal_id} not found")
    return GoalItemsEditOut.model_validate(result)


@router.post("/{goal_id}/convert-to-custom", response_model=GoalOut)
def convert_goal_to_custom(goal_id: int, db: Session = Depends(get_db)) -> GoalOut:
    goal = goals_service.convert_to_custom(db, goal_id)
    if goal is None:
        raise HTTPException(status_code=404, detail=f"Goal {goal_id} not found")
    return GoalOut.model_validate(goal)


@router.post("/{goal_id}/resync", response_model=GoalOut)
def resync_goal(goal_id: int, db: Session = Depends(get_db)) -> GoalOut:
    """Re-run a set or filter goal's rule, e.g. after ingesting a new set. A no-op for custom
    goals."""
    goal = goals_service.resync_goal(db, goal_id)
    if goal is None:
        raise HTTPException(status_code=404, detail=f"Goal {goal_id} not found")
    return GoalOut.model_validate(goal)


@router.post("/{goal_id}/simulate", response_model=SimulateResponseOut)
def simulate_goal(
    goal_id: int, body: SimulateIn, db: Session = Depends(get_db)
) -> SimulateResponseOut:
    try:
        target = Target(
            objective=body.objective,
            budget=body.budget,
            target_completion=body.target_completion,
            confidence=body.confidence,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        result = run_search_and_cache(
            db,
            goal_id,
            target,
            body.cost_params(),
            n_trials=body.n_trials,
            seed=body.seed,
            sealed_product_ids=set(body.sealed_product_ids) if body.sealed_product_ids else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    ranked = [
        RankedStrategyOut(
            simulation_run_id=run.id,
            strategy=StrategyOut(units=run.strategy_json),
            result=SimResultOut(
                **{k: v for k, v in run.results_json.items() if k in SimResultOut.model_fields}
            ),
            p_within_budget=(
                None
                if body.budget is None
                else p_cost_within(sim_result_from_dict(run.results_json), body.budget)
            ),
        )
        for run in result.runs
    ]
    return SimulateResponseOut(
        goal_id=goal_id,
        objective=target.objective.value,
        ranked=ranked,
        unsimulatable=[UnsimulatableProductOut(**u) for u in result.unsimulatable],
        uncovered_needed_price_sum=result.uncovered_needed_price_sum,
        unpriced_needed_count=result.unpriced_needed_count,
        n_evaluated=result.n_evaluated,
    )


@router.post("/{goal_id}/sensitivity", response_model=SensitivityOut)
def sensitivity_goal(
    goal_id: int, body: SensitivityIn, db: Session = Depends(get_db)
) -> SensitivityOut:
    try:
        result = run_sensitivity(
            db,
            goal_id,
            Strategy(units=body.sealed_product_ids),
            body.cost_params(),
            n_trials=body.n_trials,
            seed=body.seed,
        )
    except UnsimulatableStrategyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return SensitivityOut(**result)


@router.get("/{goal_id}/export/mass-entry", response_model=list[MassEntryBatchOut])
def export_goal_mass_entry(
    goal_id: int, db: Session = Depends(get_db)
) -> list[MassEntryBatchOut]:
    """Still-needed cards as TCGplayer Mass Entry lists, one per printing to select there."""
    collection = get_or_create_default_collection(db)
    detail = goals_service.get_goal_need_list(db, goal_id, collection.id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Goal {goal_id} not found")
    return [
        MassEntryBatchOut.model_validate(b) for b in goals_service.mass_entry_batches(detail)
    ]
