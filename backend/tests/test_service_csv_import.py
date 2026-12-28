from datetime import date
from decimal import Decimal

from app.models import Card, CardVariant, CollectionItem, Set
from app.models.enums import Variant
from app.services.csv_import import apply_import, detect_columns, dry_run_import, parse_csv
from sqlalchemy import select


def _seed_sv8(db) -> Set:
    set_row = Set(ptcg_set_id="sv8", name="Surging Sparks", ptcgo_code="SSP")
    db.add(set_row)
    db.flush()
    diglett = Card(
        ptcg_card_id="sv8-122",
        set_id=set_row.id,
        number="122",
        number_sort=122,
        name="Alolan Diglett",
    )
    db.add(diglett)
    db.flush()
    db.add_all(
        [
            CardVariant(card_id=diglett.id, variant=Variant.NORMAL, is_canonical=True),
            CardVariant(card_id=diglett.id, variant=Variant.REVERSE_HOLOFOIL, is_canonical=False),
        ]
    )
    db.commit()
    return set_row


COLLECTR_STYLE_CSV = (
    "Set,Card Number,Card Name,Printing,Condition,Quantity,Price Paid,Purchase Date\n"
    "Surging Sparks,122,Alolan Diglett,Normal,NM,4,0.10,2026-01-15\n"
)


def test_detect_columns_maps_common_header_variants():
    columns = detect_columns(["Set", "Card Number", "Card Name", "Printing", "Quantity"])
    assert columns == {
        "set": "Set",
        "number": "Card Number",
        "name": "Card Name",
        "printing": "Printing",
        "quantity": "Quantity",
    }


def test_parse_csv_extracts_typed_fields():
    _columns, rows = parse_csv(COLLECTR_STYLE_CSV)
    assert len(rows) == 1
    row = rows[0]
    assert row.set_name == "Surging Sparks"
    assert row.number == "122"
    assert row.quantity == 4
    assert row.price == Decimal("0.10")
    assert row.acquired_on == date(2026, 1, 15)


def test_dry_run_import_matches_without_writing(db):
    _seed_sv8(db)
    _columns, rows = parse_csv(COLLECTR_STYLE_CSV)
    results = dry_run_import(db, rows)
    assert len(results) == 1
    assert results[0].status == "matched"
    assert db.execute(select(CollectionItem)).scalars().all() == []


def test_apply_import_writes_collection_item(db):
    _seed_sv8(db)
    _columns, rows = parse_csv(COLLECTR_STYLE_CSV)
    results = apply_import(db, rows)
    assert results[0].status == "matched"
    items = db.execute(select(CollectionItem)).scalars().all()
    assert len(items) == 1
    assert items[0].quantity == 4
    assert items[0].acquired_price == Decimal("0.10")
    assert items[0].acquired_on == date(2026, 1, 15)


def test_import_unknown_set_is_reported_not_skipped(db):
    _seed_sv8(db)
    csv_text = "Set,Card Number,Card Name,Quantity\nNot A Real Set,122,Alolan Diglett,1\n"
    _columns, rows = parse_csv(csv_text)
    results = dry_run_import(db, rows)
    assert results[0].status == "no_set"
    assert "Not A Real Set" in results[0].detail


def test_import_unknown_card_number_is_reported(db):
    _seed_sv8(db)
    csv_text = "Set,Card Number,Card Name,Quantity\nSurging Sparks,999,Made Up,1\n"
    _columns, rows = parse_csv(csv_text)
    results = dry_run_import(db, rows)
    assert results[0].status == "no_card"


def test_import_reverse_holo_printing_resolves_to_correct_variant(db):
    set_row = _seed_sv8(db)
    csv_text = (
        "Set,Card Number,Card Name,Printing,Quantity\n"
        "Surging Sparks,122,Alolan Diglett,Reverse Holo,2\n"
    )
    _columns, rows = parse_csv(csv_text)
    results = apply_import(db, rows)
    assert results[0].status == "matched"
    card = db.execute(select(Card).where(Card.set_id == set_row.id)).scalar_one()
    reverse = next(v for v in card.variants if v.variant == Variant.REVERSE_HOLOFOIL)
    assert results[0].card_variant_id == reverse.id


def test_import_unrecognized_printing_falls_back_to_canonical_and_says_so(db):
    _seed_sv8(db)
    csv_text = (
        "Set,Card Number,Card Name,Printing,Quantity\n"
        "Surging Sparks,122,Alolan Diglett,Some Weird Foil,1\n"
    )
    _columns, rows = parse_csv(csv_text)
    results = dry_run_import(db, rows)
    assert results[0].status == "matched"
    assert "not recognized" in results[0].detail


def test_box_row_position_becomes_a_storage_location():
    """The owner's own export carries Box/Row/Position, and dropping them on import is what made
    "where is this card?" unanswerable in the holdings table."""
    content = (
        "Box,Row,Position,Set,Card Num,Rarity,Condition\n"
        "1,A,3,Base Set,44,B,MP\n"
    )
    _, rows = parse_csv(content)
    assert rows[0].storage_location == "Box 1 - A3"


def test_a_partial_location_still_records_what_it_has():
    _, rows = parse_csv("Box,Set,Card Num\n7,Base Set,44\n")
    assert rows[0].storage_location == "Box 7"


def test_no_location_columns_leaves_it_unset():
    _, rows = parse_csv("Set,Card Num,Quantity\nBase Set,44,2\n")
    assert rows[0].storage_location is None


def test_location_columns_are_detected_case_insensitively():
    _, rows = parse_csv("BOX,ROW,POSITION,Set,Card Num\n2,C,9,Base Set,44\n")
    assert rows[0].storage_location == "Box 2 - C9"


OWNER_HEADER = "Box,Row,Position,Set,Card Num,Rarity,Condition\n"


def _imported_variants(db, content: str) -> list[str]:
    _, rows = parse_csv(content)
    results = apply_import(db, rows)
    assert all(r.status == "matched" for r in results)
    return [str(db.get(CardVariant, r.card_variant_id).variant) for r in results]


def test_rarity_codes_select_the_printing(db):
    """The owner's spreadsheet records the printing as B / R / H in its Rarity column."""
    set_row = _seed_sv8(db)
    card = db.execute(select(Card).where(Card.set_id == set_row.id)).scalar_one()
    db.add(CardVariant(card_id=card.id, variant=Variant.HOLOFOIL, is_canonical=False))
    db.commit()
    variants = _imported_variants(
        db,
        OWNER_HEADER
        + "1,A,1,Surging Sparks,122,B,NM\n"
        + "1,A,2,Surging Sparks,122,R,NM\n"
        + "1,A,3,Surging Sparks,122,H,NM\n"
        + "1,A,4,Surging Sparks,122,IR,NM\n",
    )
    assert variants == ["normal", "reverse_holofoil", "holofoil", "normal"]


def test_reimport_corrects_the_printing_in_place(db):
    """Slots imported before the codes were understood are fixed by importing the file again."""
    _seed_sv8(db)
    before = "Set,Card Num,Box,Row,Position\nSurging Sparks,122,1,A,1\nSurging Sparks,122,1,A,2\n"
    assert _imported_variants(db, before) == ["normal", "normal"]
    after = OWNER_HEADER + "1,A,1,Surging Sparks,122,R,NM\n1,A,2,Surging Sparks,122,B,NM\n"
    _imported_variants(db, after)
    items = db.execute(select(CollectionItem)).scalars().all()
    by_slot = {i.storage_location: str(db.get(CardVariant, i.card_variant_id).variant)
               for i in items}
    assert by_slot == {"Box 1 - A1": "reverse_holofoil", "Box 1 - A2": "normal"}


def test_r_means_rare_when_the_file_does_not_use_printing_codes(db):
    _seed_sv8(db)
    assert _imported_variants(db, "Set,Card Num,Rarity\nSurging Sparks,122,R\n") == ["normal"]


def test_a_printing_column_wins_over_rarity_codes(db):
    _seed_sv8(db)
    content = (
        "Set,Card Num,Rarity,Printing\n"
        "Surging Sparks,122,B,Reverse Holo\n"
        "Surging Sparks,122,R,Normal\n"
    )
    assert _imported_variants(db, content) == ["reverse_holofoil", "normal"]


def _items(db) -> list[CollectionItem]:
    return list(db.execute(select(CollectionItem).order_by(CollectionItem.id)).scalars())


def test_repeated_lines_without_a_location_add_up(db):
    """Two purchases of one card are two lines of a Collectr file, and three copies owned."""
    _seed_sv8(db)
    _, rows = parse_csv(
        "Set,Number,Condition,Quantity,Price\n"
        "Surging Sparks,122,Near Mint,1,1.00\n"
        "Surging Sparks,122,NM,2,4.00\n"
        "Surging Sparks,122,LP,5,\n"
    )
    for _ in range(2):  # and importing the file again must not double them
        apply_import(db, rows)
        assert [(i.condition, i.quantity, i.acquired_price) for i in _items(db)] == [
            ("NM", 3, Decimal("3.00")),
            ("LP", 5, None),
        ]


def test_two_cards_in_one_slot_are_reported(db):
    _seed_sv8(db)
    _, rows = parse_csv(
        "Set,Number,Printing,Box,Row,Position\n"
        "Surging Sparks,122,Normal,1,A,3\n"
        "Surging Sparks,122,Reverse Holo,1,A,3\n"
    )
    results = apply_import(db, rows)
    assert [r.status for r in results] == ["matched", "duplicate_slot"]
    assert "line 2" in results[1].detail
    assert len(_items(db)) == 1


def test_grade_makes_a_card_graded(db):
    _seed_sv8(db)
    _, rows = parse_csv(
        "Set,Number,Grade,Grader,Notes\nSurging Sparks,122,10,PSA,gift\nSurging Sparks,122, ,,\n"
    )
    apply_import(db, rows)
    assert [(i.is_graded, i.grade, i.grader, i.notes) for i in _items(db)] == [
        (True, "10", "PSA", "gift"),
        (False, None, None, None),
    ]


def test_a_plain_number_finds_a_prefixed_card(db):
    """Spreadsheets drop the letters in "TG11"; empty slots are not problems to report."""
    set_row = Set(ptcg_set_id="swsh12tg", name="Silver Tempest Trainer Gallery")
    db.add(set_row)
    db.flush()
    card = Card(
        ptcg_card_id="swsh12tg-TG11", set_id=set_row.id, number="TG11", number_sort=11, name="A"
    )
    db.add(card)
    db.flush()
    db.add(CardVariant(card_id=card.id, variant=Variant.HOLOFOIL, is_canonical=True))
    db.commit()
    _, rows = parse_csv(
        "Set,Number\nSilver Tempest (Trainer Gallery),11\n"
        "Silver Tempest (Trainer Gallery),12\n,\n"
    )
    assert [r.status for r in dry_run_import(db, rows)] == ["matched", "no_card", "empty"]
