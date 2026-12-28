"""pokemontcg.io v2 adapter -- offline fallback.

Same parsing as app.ingest.pokemontcg.PokemonTcgCardSource, but reads JSON saved by hand (e.g.
via `Invoke-WebRequest`/`curl` against the same endpoints) instead of calling the API directly.
For when the live API is down for a specific set across every retry -- see
scripts/import_offline_cards.py for the CLI wrapper.

Expects one or more `<prefix>_page<N>.json` files per resource, each the raw JSON body of a
`GET /v2/sets` or `GET /v2/cards?q=set.id:<id>` response (i.e. `{"data": [...], ...}`), saved
with any page size. Pages are concatenated in filename order; nothing here re-paginates for you.
"""
import json
import re
from collections.abc import Iterable
from pathlib import Path

from app.ingest.base import CardDTO, SetDTO
from app.ingest.pokemontcg import card_dto, set_dto


def _load_pages(directory: Path, prefix: str) -> list[dict]:
    pattern = re.compile(rf"^{re.escape(prefix)}_page(\d+)\.json$")
    matches = sorted(
        (p for p in directory.glob(f"{prefix}_page*.json") if pattern.match(p.name)),
        key=lambda p: int(pattern.match(p.name).group(1)),  # type: ignore[union-attr]
    )
    if not matches:
        raise FileNotFoundError(f"no {prefix}_page*.json files found in {directory}")
    items: list[dict] = []
    for path in matches:
        payload = json.loads(path.read_text(encoding="utf-8"))
        items.extend(payload.get("data") or [])
    return items


class OfflineCardSource:
    """Reads manually-downloaded pokemontcg.io JSON instead of hitting the API.

    `directory` must contain `sets_page<N>.json` (from `GET /v2/sets`) and, for each set you
    want cards for, `<ptcg_set_id>_page<N>.json` (from `GET /v2/cards?q=set.id:<ptcg_set_id>`).
    """

    name = "pokemontcg-offline"

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def fetch_sets(self) -> Iterable[SetDTO]:
        return map(set_dto, _load_pages(self.directory, "sets"))

    def fetch_cards(self, set_ref: str) -> Iterable[CardDTO]:
        return (card_dto(raw, set_ref) for raw in _load_pages(self.directory, set_ref))
