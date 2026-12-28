"""Collection CRUD. Plain dataclasses in/out -- see docs/01-architecture.md layer rules."""
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Collection, CollectionItem


@dataclass(slots=True)
class CollectionItemData:
    card_variant_id: int
    quantity: int = 1
    condition: str = "NM"
    language: str = "EN"
    is_graded: bool = False
    grader: str | None = None
    grade: str | None = None
    acquired_price: Decimal | None = None
    acquired_on: date | None = None
    storage_location: str | None = None
    notes: str | None = None


def get_or_create_default_collection(db: Session) -> Collection:
    row = db.execute(select(Collection).where(Collection.is_default.is_(True))).scalars().first()
    if row is not None:
        return row
    row = Collection(name="My Collection", is_default=True)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def list_collection_items(db: Session, collection_id: int) -> list[CollectionItem]:
    return list(
        db.execute(
            select(CollectionItem).where(CollectionItem.collection_id == collection_id)
        ).scalars()
    )


def holding_identity(item: CollectionItem | CollectionItemData) -> tuple[object, ...]:
    """What makes two records the same holding -- see `upsert_collection_items`."""
    if item.storage_location is not None:
        return ("slot", item.storage_location)
    return (
        "held",
        item.card_variant_id,
        str(item.condition),
        item.language,
        item.is_graded or bool(item.grade),
        item.grade,
    )


def upsert_collection_items(
    db: Session, collection_id: int, items: Sequence[CollectionItemData]
) -> list[CollectionItem]:
    """Upsert holdings, keyed on the physical slot where one is known.

    `collection_item` is one row per physical card (see the model docstring), so identity is
    `(collection_id, storage_location)` whenever `storage_location` is set: the slot is the
    thing that is unique, and keying on it is what lets the same file be re-imported without
    duplicating every row. Fifteen copies of a card in fifteen slots are fifteen rows.

    Without a location there is nothing physical to key on, so this falls back to the old natural
    key -- (collection_id, card_variant_id, condition, language, is_graded, grade) -- and quantity
    carries the count. That is the right shape for a Collectr or Deckbox export, which knows you
    own four of a card but not where any of them sit.

    Setting quantity to 0 keeps the row (a deliberate zero-of-this-variant is different from never
    having recorded it) -- use delete_collection_item to actually remove a holding.
    """
    stmt = select(CollectionItem).where(CollectionItem.collection_id == collection_id)
    if len(items) == 1:  # a single edit in the UI need not read the whole collection
        only = items[0]
        stmt = stmt.where(
            CollectionItem.card_variant_id == only.card_variant_id
            if only.storage_location is None
            else CollectionItem.storage_location == only.storage_location
        )
    by_identity = {holding_identity(row): row for row in db.execute(stmt).scalars()}

    rows: list[CollectionItem] = []
    for data in items:
        row = by_identity.get(holding_identity(data))
        if row is None:
            row = CollectionItem(collection_id=collection_id)
            db.add(row)
            by_identity[holding_identity(data)] = row
        # Keyed by slot, the card in it can change when a collection is reorganised, so every
        # field is written on update rather than only at insert.
        for name, value in asdict(data).items():
            setattr(row, name, value)
        rows.append(row)
    db.commit()
    return rows


def upsert_collection_item(
    db: Session, collection_id: int, data: CollectionItemData
) -> CollectionItem:
    """`upsert_collection_items` for one holding."""
    [row] = upsert_collection_items(db, collection_id, [data])
    db.refresh(row)
    return row


class QuantityError(ValueError):
    """The asked-for count cannot be reached without removing a card recorded one by one."""


def set_owned_quantity(
    db: Session, collection_id: int, card_variant_id: int, quantity: int
) -> int:
    """Make the collection hold `quantity` copies of a printing in total, and return that count.

    This is what bulk entry means by typing "3": three copies all told, however they are recorded.
    Copies added go on the plain near-mint row. Copies removed come off rows that are only a
    count, and what those rows say about price and notes is left alone. A graded card or one in a
    named slot is a specific physical card, so this refuses rather than pick one to drop.
    """
    rows = list(
        db.execute(
            select(CollectionItem).where(
                CollectionItem.collection_id == collection_id,
                CollectionItem.card_variant_id == card_variant_id,
            )
        ).scalars()
    )
    plain_identity = holding_identity(CollectionItemData(card_variant_id=card_variant_id))
    plain = next((r for r in rows if holding_identity(r) == plain_identity), None)
    change = quantity - sum(r.quantity for r in rows)

    if change > 0:
        if plain is None:
            plain = CollectionItem(
                collection_id=collection_id, card_variant_id=card_variant_id, quantity=0
            )
            db.add(plain)
        plain.quantity += change
    elif change < 0:
        counts = [r for r in rows if r.storage_location is None and not (r.is_graded or r.grade)]
        fixed = quantity - change - sum(r.quantity for r in counts)
        if quantity < fixed:
            raise QuantityError(
                f"{fixed} of these are recorded as graded or in a storage slot. "
                "Remove those from the portfolio first."
            )
        for row in sorted(counts, key=lambda r: r is not plain):
            taken = min(row.quantity, -change)
            row.quantity -= taken
            change += taken
    db.commit()
    return quantity


def delete_collection_item(db: Session, collection_id: int, item_id: int) -> bool:
    row = db.execute(
        select(CollectionItem).where(
            CollectionItem.id == item_id, CollectionItem.collection_id == collection_id
        )
    ).scalar_one_or_none()
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True
