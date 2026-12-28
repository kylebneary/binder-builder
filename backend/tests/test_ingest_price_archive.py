import json
from datetime import date
from decimal import Decimal

import py7zr
import respx
from app.ingest.price_archive import PriceArchiveClient, backfill_prices, tracked_set_ids
from app.models import Card, CardVariant, PricePoint, Set
from app.models.enums import GoalType, Variant
from app.services.goals import create_goal
from httpx import Response
from sqlalchemy import select

BASE_URL = "https://tcgcsv.test"


def _archive(tmp_path, day: str, market: float) -> bytes:
    def price(product_id: int) -> dict:
        return {"productId": product_id, "subTypeName": "Normal", "marketPrice": market}

    path = tmp_path / f"{day}.7z"
    with py7zr.SevenZipFile(path, "w") as archive:
        ours = {"results": [price(1), price(999)]}
        archive.writestr(json.dumps(ours), f"{day}/3/77/prices")
        archive.writestr(json.dumps({"results": [price(2)]}), f"{day}/3/78/prices")
        archive.writestr("not json", f"{day}/1/77/prices")
    return path.read_bytes()


def _seed(db) -> Set:
    set_row = Set(ptcg_set_id="sv8", name="Surging Sparks", tcgplayer_group_id=77)
    db.add(set_row)
    db.flush()
    card = Card(ptcg_card_id="sv8-1", set_id=set_row.id, number="1", number_sort=1, name="A")
    db.add(card)
    db.flush()
    db.add(
        CardVariant(
            card_id=card.id, variant=Variant.NORMAL, tcgplayer_product_id=1,
            tcgplayer_sub_type_name="Normal", is_canonical=True,
        )
    )
    db.commit()
    return set_row


def test_backfill_loads_sampled_days_and_resumes(db, tmp_path):
    set_row = _seed(db)
    with respx.mock(base_url=BASE_URL) as mock:
        def route(day: str, response: Response):
            return mock.get(f"/archive/tcgplayer/prices-{day}.ppmd.7z").mock(return_value=response)

        first = route("2025-01-01", Response(200, content=_archive(tmp_path, "2025-01-01", 1.5)))
        route("2025-01-08", Response(404))
        route("2025-01-15", Response(200, content=_archive(tmp_path, "2025-01-15", 2.25)))

        client = PriceArchiveClient(base_url=BASE_URL, category_id=3)
        days = date(2025, 1, 1), date(2025, 1, 20)
        result = backfill_prices(db, client, [set_row.id], *days, pause=0)
        assert result.loaded == [date(2025, 1, 1), date(2025, 1, 15)]
        assert result.unavailable == [date(2025, 1, 8)]

        again = backfill_prices(db, client, [set_row.id], *days, pause=0)
        assert again.already_loaded == [date(2025, 1, 1), date(2025, 1, 15)]
        assert first.call_count == 1

    # Only the tracked product: not the unknown one in its group, nor the other group's.
    rows = db.execute(select(PricePoint).order_by(PricePoint.observed_on)).scalars().all()
    assert [(r.tcgplayer_product_id, r.market) for r in rows] == [
        (1, Decimal("1.50")), (1, Decimal("2.25")),
    ]


def test_tracked_sets_are_those_owned_or_in_a_goal(db):
    set_row = _seed(db)
    assert tracked_set_ids(db) == []
    create_goal(db, "Set", GoalType.SET, set_id=set_row.id)
    assert tracked_set_ids(db) == [set_row.id]
