from datetime import date

import pytest
from app.api.deps import get_db
from app.main import app
from app.models import Card, CardVariant, PricePoint, Set
from app.models.enums import Variant
from conftest import create_test_schema
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool


# Mirrors backend/migrations/versions/c8364ca2a717_baseline_schema.py -- see the same note in
# conftest.py's db fixture.
@pytest.fixture
def client():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_test_schema(engine)
    TestSessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def override_get_db():
        db = TestSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with Session(engine) as seed_session:
        set_row = Set(ptcg_set_id="sv8", name="Surging Sparks", release_date=date(2024, 11, 8))
        seed_session.add(set_row)
        seed_session.flush()
        card = Card(
            ptcg_card_id="sv8-122",
            set_id=set_row.id,
            number="122",
            number_sort=122,
            name="Alolan Diglett",
        )
        seed_session.add(card)
        seed_session.flush()
        variant = CardVariant(
            card_id=card.id,
            variant=Variant.NORMAL,
            tcgplayer_product_id=589855,
            tcgplayer_sub_type_name="Normal",
            is_canonical=True,
        )
        seed_session.add(variant)
        seed_session.add(
            PricePoint(
                tcgplayer_product_id=589855,
                sub_type_name="Normal",
                observed_on=date(2026, 8, 25),
                source="tcgcsv",
                market=0.06,
            )
        )
        seed_session.commit()

    yield TestClient(app)
    app.dependency_overrides.clear()
    engine.dispose()


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_list_sets(client):
    r = client.get("/api/v1/sets")
    assert r.status_code == 200
    body = r.json()
    assert len(body) == 1
    assert body[0]["ptcg_set_id"] == "sv8"


def test_get_set_detail(client):
    r = client.get("/api/v1/sets/sv8")
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == "Surging Sparks"
    assert len(body["cards"]) == 1
    assert body["cards"][0]["variants"][0]["market_price"] == "0.06"
    assert body["owned_count"] == 0
    assert body["needed_count"] == 1


def test_get_set_detail_404(client):
    r = client.get("/api/v1/sets/does-not-exist")
    assert r.status_code == 404


def test_collection_crud_and_portfolio_roundtrip(client):
    r = client.get("/api/v1/sets/sv8")
    variant_id = r.json()["cards"][0]["variants"][0]["id"]

    r = client.put(
        "/api/v1/collection/items",
        json={"card_variant_id": variant_id, "quantity": 3, "acquired_price": "1.00"},
    )
    assert r.status_code == 200
    item = r.json()
    assert item["quantity"] == 3

    r = client.get("/api/v1/collection/items")
    assert len(r.json()) == 1

    r = client.get("/api/v1/collection/portfolio")
    summary = r.json()
    assert summary["total_market_value"] == "0.18"  # 3 * 0.06
    assert summary["total_cost_basis"] == "3.00"  # 3 * 1.00

    r = client.get("/api/v1/collection/portfolio/history")
    history = r.json()
    assert history == [{"observed_on": "2026-08-25", "total_market_value": "0.18"}]

    # Owned/needed reflects the new holding now.
    r = client.get("/api/v1/sets/sv8")
    assert r.json()["owned_count"] == 1

    r = client.delete(f"/api/v1/collection/items/{item['id']}")
    assert r.status_code == 204
    assert client.get("/api/v1/collection/items").json() == []


def test_set_owned_quantity(client):
    variant_id = client.get("/api/v1/sets/sv8").json()["cards"][0]["variants"][0]["id"]
    url = f"/api/v1/collection/variants/{variant_id}/quantity"
    assert client.put(url, json={"quantity": 2}).json() == {"quantity": 2}
    slot = {"card_variant_id": variant_id, "storage_location": "Binder 1/1/1"}
    client.put("/api/v1/collection/items", json=slot)

    refused = client.put(url, json={"quantity": 0})
    assert refused.status_code == 409
    assert "storage slot" in refused.json()["detail"]
    assert client.put(url, json={"quantity": -1}).status_code == 422
    missing = client.put("/api/v1/collection/variants/999999/quantity", json={"quantity": 1})
    assert missing.status_code == 404


def test_delete_missing_item_404(client):
    r = client.delete("/api/v1/collection/items/999999")
    assert r.status_code == 404


def test_goal_create_list_detail_delete_roundtrip(client):
    r = client.get("/api/v1/sets/sv8")
    set_id = r.json()["id"]

    r = client.post(
        "/api/v1/goals", json={"name": "Surging Sparks set", "goal_type": "set", "set_id": set_id}
    )
    assert r.status_code == 201
    goal = r.json()
    assert goal["goal_type"] == "set"

    r = client.get("/api/v1/goals")
    assert len(r.json()) == 1

    r = client.get(f"/api/v1/goals/{goal['id']}")
    assert r.status_code == 200
    detail = r.json()
    assert len(detail["items"]) == 1
    assert detail["items"][0]["market_price"] == "0.06"
    assert detail["cost"]["subtotal"] == "0.06"

    r = client.delete(f"/api/v1/goals/{goal['id']}")
    assert r.status_code == 204
    assert client.get(f"/api/v1/goals/{goal['id']}").status_code == 404


def test_goal_create_invalid_type_422(client):
    r = client.post("/api/v1/goals", json={"name": "Bad", "goal_type": "not-a-type"})
    assert r.status_code == 422


def test_goal_detail_404(client):
    r = client.get("/api/v1/goals/999999")
    assert r.status_code == 404


def test_holdings_group_by_changes_the_shape(client):
    """Two copies of one card in two slots: one row or two, depending on what the caller asks."""
    variant_id = client.get("/api/v1/sets/sv8").json()["cards"][0]["variants"][0]["id"]
    for slot in ("Box 1 - A3", "Box 1 - A4"):
        r = client.put(
            "/api/v1/collection/items",
            json={"card_variant_id": variant_id, "quantity": 1, "storage_location": slot},
        )
        assert r.status_code == 200

    rows = client.get("/api/v1/collection/holdings").json()
    assert len(rows) == 1
    assert rows[0]["quantity"] == 2
    assert rows[0]["copies"] == 2
    assert rows[0]["locations"] == ["Box 1 - A3", "Box 1 - A4"]
    assert rows[0]["storage_location"] is None

    rows = client.get("/api/v1/collection/holdings?group_by=condition,location").json()
    assert len(rows) == 2
    assert sorted(r["storage_location"] for r in rows) == ["Box 1 - A3", "Box 1 - A4"]

    # An empty value is "group by variant alone", not "use the default".
    rows = client.get("/api/v1/collection/holdings?group_by=").json()
    assert len(rows) == 1


def test_holdings_group_by_rejects_an_unknown_field(client):
    r = client.get("/api/v1/collection/holdings?group_by=condition,shelf")
    assert r.status_code == 422
    assert "group_by accepts" in r.json()["detail"]
