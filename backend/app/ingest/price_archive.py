"""Past prices from tcgcsv's daily archives -- `bb ingest prices --backfill`.

tcgcsv keeps one 7-Zip file per day since 2024-02-08, holding that day's prices for every
category as `<date>/<categoryId>/<groupId>/prices`. Only the wanted groups are unpacked, and only
prices of products already in the catalogue are kept: history is for charting cards that are
tracked, and every product of every day would be hundreds of millions of rows.

Reading 7-Zip needs `py7zr`, an optional dependency (`pip install -e ".[backfill]"`).
"""
import json
import logging
import tempfile
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import httpx
from sqlalchemy import select, union
from sqlalchemy.orm import Session

from app.config import get_settings
from app.ingest.base import PricePointDTO
from app.ingest.prices import upsert_price_points
from app.ingest.printing_tags import default_registry
from app.ingest.tcgcsv import USER_AGENT, parse_prices, rows_of
from app.models import Card, CardVariant, CollectionItem, GoalItem, PricePoint, SealedProduct, Set

log = logging.getLogger(__name__)

FIRST_ARCHIVE = date(2024, 2, 8)
# tcgcsv is a free service run by one person. Archives are large, so leave a gap between them.
SECONDS_BETWEEN_DOWNLOADS = 2.0


class PriceArchiveClient:
    def __init__(self, base_url: str | None = None, category_id: int | None = None) -> None:
        settings = get_settings()
        self.base_url = (base_url or settings.tcgcsv_base_url).rstrip("/")
        self.category_id = category_id or settings.tcgcsv_pokemon_category_id
        self._client = httpx.Client(
            timeout=300.0, follow_redirects=True, headers={"User-Agent": USER_AGENT}
        )

    def fetch_day(self, day: date, group_ids: Iterable[int]) -> list[PricePointDTO] | None:
        """That day's prices for the given groups, or None if tcgcsv has no archive for it."""
        try:
            import py7zr
        except ImportError as exc:
            raise RuntimeError(
                "Reading price archives needs py7zr: pip install -e \".[backfill]\""
            ) from exc

        with tempfile.TemporaryDirectory() as tmp:
            archive_path = Path(tmp) / "prices.7z"
            url = f"{self.base_url}/archive/tcgplayer/prices-{day.isoformat()}.ppmd.7z"
            with self._client.stream("GET", url) as response:
                if response.status_code == 404:
                    return None
                response.raise_for_status()
                with archive_path.open("wb") as out:
                    for chunk in response.iter_bytes():
                        out.write(chunk)

            wanted = {f"{day.isoformat()}/{self.category_id}/{g}/prices" for g in group_ids}
            with py7zr.SevenZipFile(archive_path) as archive:
                present = [name for name in archive.getnames() if name in wanted]
                if present:
                    archive.extract(path=tmp, targets=present)
            return [
                price
                for name in present
                for price in parse_prices(
                    rows_of(json.loads((Path(tmp) / name).read_text(encoding="utf-8"))), day
                )
            ]

    def close(self) -> None:
        self._client.close()


def tracked_set_ids(db: Session) -> list[int]:
    """Sets with a card that is owned or that a goal wants."""
    wanted = union(select(CollectionItem.card_variant_id), select(GoalItem.card_variant_id))
    return list(
        db.execute(
            select(Card.set_id)
            .join(CardVariant)
            .where(CardVariant.id.in_(wanted))
            .distinct()
            .order_by(Card.set_id)
        ).scalars()
    )


@dataclass(slots=True)
class BackfillResult:
    n_prices: int = 0
    loaded: list[date] = field(default_factory=list)
    already_loaded: list[date] = field(default_factory=list)
    unavailable: list[date] = field(default_factory=list)


def backfill_prices(
    db: Session,
    client: PriceArchiveClient,
    set_ids: list[int],
    start: date,
    end: date,
    every_days: int = 7,
    on_day: Callable[[date, int], None] | None = None,
    pause: float = SECONDS_BETWEEN_DOWNLOADS,
) -> BackfillResult:
    """Record prices for `set_ids` on every `every_days`th day from `start` through `end`.

    A day already on record for every one of the sets is skipped, so an interrupted run can
    simply be started again. Each day is its own transaction. `on_day` hears about each loaded
    day and how many prices it gave.
    """
    groups_by_set: dict[int, set[int]] = {
        set_row.id: {set_row.tcgplayer_group_id or 0}
        | {
            g.group_id
            for g in default_registry().edition_groups.values()
            if g.ptcg_set_id == set_row.ptcg_set_id
        }
        for set_row in db.execute(
            select(Set).where(Set.id.in_(set_ids), Set.tcgplayer_group_id.is_not(None))
        ).scalars()
    }
    products_by_set = {
        set_id: set(
            db.execute(
                union(
                    select(CardVariant.tcgplayer_product_id)
                    .join(Card)
                    .where(Card.set_id == set_id, CardVariant.tcgplayer_product_id.is_not(None)),
                    select(SealedProduct.tcgplayer_product_id).where(
                        SealedProduct.set_id == set_id
                    ),
                )
            ).scalars()
        )
        for set_id in groups_by_set
    }
    days_by_set = {
        set_id: set(
            db.execute(
                select(PricePoint.observed_on)
                .where(PricePoint.tcgplayer_product_id.in_(products))
                .distinct()
            ).scalars()
        )
        for set_id, products in products_by_set.items()
    }

    result = BackfillResult()
    downloads = 0
    day = max(start, FIRST_ARCHIVE)
    while day <= end:
        missing = [set_id for set_id, days in days_by_set.items() if day not in days]
        if not missing:
            result.already_loaded.append(day)
            day += timedelta(days=every_days)
            continue
        if downloads:
            time.sleep(pause)
        downloads += 1
        prices = client.fetch_day(day, {g for s in missing for g in groups_by_set[s]})
        if prices is None:
            log.warning("tcgcsv has no archive for %s", day)
            result.unavailable.append(day)
        else:
            tracked = {p for s in missing for p in products_by_set[s]}
            prices = [p for p in prices if p.tcgplayer_product_id in tracked]
            upsert_price_points(db, prices, day)
            db.commit()
            result.n_prices += len(prices)
            result.loaded.append(day)
            if on_day is not None:
                on_day(day, len(prices))
        day += timedelta(days=every_days)
    return result
