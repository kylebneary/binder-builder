import csv
import io
from datetime import date
from decimal import Decimal

from app.models import Card, CardVariant, PricePoint, Set
from app.models.enums import Variant
from app.services.collection import (
    CollectionItemData,
    get_or_create_default_collection,
    list_collection_items,
    upsert_collection_item,
    upsert_collection_items,
)
from app.services.csv_export import export_collection_csv
from app.services.csv_import import apply_import, parse_csv


def test_export_empty_collection_is_header_only(db):
    collection = get_or_create_default_collection(db)
    content = export_collection_csv(db, collection.id)
    rows = list(csv.reader(io.StringIO(content)))
    assert len(rows) == 1  # header only


def test_export_round_trips_holding_fields(db):
    set_row = Set(ptcg_set_id="sv8", name="Surging Sparks", ptcgo_code="SSP")
    db.add(set_row)
    db.flush()
    card = Card(
        ptcg_card_id="sv8-122",
        set_id=set_row.id,
        number="122",
        number_sort=122,
        name="Alolan Diglett",
    )
    db.add(card)
    db.flush()
    variant = CardVariant(
        card_id=card.id,
        variant=Variant.NORMAL,
        tcgplayer_product_id=589855,
        tcgplayer_sub_type_name="Normal",
        is_canonical=True,
    )
    db.add(variant)
    db.add(
        PricePoint(
            tcgplayer_product_id=589855,
            sub_type_name="Normal",
            observed_on=date(2026, 8, 25),
            source="tcgcsv",
            market=1.23,
        )
    )
    db.commit()

    collection = get_or_create_default_collection(db)
    upsert_collection_item(
        db,
        collection.id,
        CollectionItemData(
            card_variant_id=variant.id,
            quantity=4,
            condition="LP",
            acquired_price=Decimal("0.10"),
            acquired_on=date(2026, 1, 15),
            storage_location="Binder 1",
        ),
    )

    content = export_collection_csv(db, collection.id)
    rows = list(csv.DictReader(io.StringIO(content)))
    assert len(rows) == 1
    row = rows[0]
    assert row["Set"] == "Surging Sparks"
    assert row["Set Code"] == "SSP"
    assert row["Number"] == "122"
    assert row["Name"] == "Alolan Diglett"
    assert row["Printing"] == "Normal"
    assert row["Condition"] == "LP"
    assert row["Quantity"] == "4"
    assert row["Price"] == "0.10"
    assert row["Acquired On"] == "2026-01-15"
    assert row["Storage Location"] == "Binder 1"
    assert row["Current Market Price"] == "1.23"


def test_export_then_import_restores_everything(db):
    """Every field survives, including a tagged printing and a graded copy."""
    set_row = Set(ptcg_set_id="base1", name="Base", ptcgo_code="BS")
    db.add(set_row)
    db.flush()
    card = Card(
        ptcg_card_id="base1-4", set_id=set_row.id, number="4", number_sort=4, name="Charizard"
    )
    db.add(card)
    db.flush()
    # Two printings the price feed calls by the same sub type, and one tagged one.
    variants = [
        CardVariant(
            card_id=card.id, variant=name, tcgplayer_product_id=pid,
            tcgplayer_sub_type_name="Unlimited Holofoil", is_canonical=pid == 1,
        )
        for pid, name in enumerate(
            [Variant.UNLIMITED_HOLOFOIL, Variant.SHADOWLESS_HOLOFOIL, "stamp_prerelease"], start=1
        )
    ]
    db.add_all(variants)
    db.commit()
    collection = get_or_create_default_collection(db)
    originals = [
        CollectionItemData(variants[0].id, storage_location="Box 1 - A3", notes="off-centre, ok"),
        CollectionItemData(variants[1].id, quantity=2, condition="MP", language="JP",
                           acquired_price=Decimal("80.00"), acquired_on=date(2025, 3, 1)),
        CollectionItemData(variants[2].id, is_graded=True, grade="9", grader="PSA"),
    ]
    upsert_collection_items(db, collection.id, originals)

    _, rows = parse_csv(export_collection_csv(db, collection.id))
    for item in list_collection_items(db, collection.id):
        db.delete(item)
    db.commit()
    assert {r.status for r in apply_import(db, rows)} == {"matched"}

    restored = list_collection_items(db, collection.id)
    fields = CollectionItemData.__dataclass_fields__
    assert [{f: getattr(r, f) for f in fields} for r in restored] == [
        {f: getattr(o, f) for f in fields} for o in originals
    ]
