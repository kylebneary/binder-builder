"""How many copies of each printing are owned. The one definition, shared by the set grid, goals,
the card search and the optimizer so they cannot disagree."""
from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import CollectionItem
from app.models.enums import Condition

# Best to worst, the order the enum is declared in.
_CONDITIONS = list(Condition)


def owned_quantities(
    db: Session,
    collection_id: int,
    card_variant_ids: Iterable[int] | None = None,
    worst_condition: Condition = Condition.DMG,
) -> dict[int, int]:
    """{card_variant_id: copies}, summed over every place a printing is stored.

    `worst_condition` leaves out copies in worse shape than that. The default counts everything.
    Without `card_variant_ids` the whole collection is returned.
    """
    stmt = (
        select(CollectionItem.card_variant_id, func.sum(CollectionItem.quantity))
        .where(CollectionItem.collection_id == collection_id)
        .group_by(CollectionItem.card_variant_id)
    )
    if card_variant_ids is not None:
        stmt = stmt.where(CollectionItem.card_variant_id.in_(list(card_variant_ids)))
    if worst_condition != Condition.DMG:
        accepted = _CONDITIONS[: _CONDITIONS.index(worst_condition) + 1]
        stmt = stmt.where(CollectionItem.condition.in_(accepted))
    return {variant_id: int(quantity) for variant_id, quantity in db.execute(stmt)}
