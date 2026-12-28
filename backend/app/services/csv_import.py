"""CSV import (roadmap 1.11): Collectr / TCG Collector / Deckbox exports.

None of these three tools publishes a stable CSV schema, and I don't have a verified real
export from any of them to test against (no live accounts, no sample files this session) -- so
rather than pretend precision with three rigid hardcoded per-tool profiles, this detects columns
by a flexible header-alias table covering the header names each tool plausibly uses (drawn from
general knowledge of these apps, NOT verified against a real export -- same "estimate, not fact"
posture the pull-rate YAML gets in docs/03-data-sources.md). The dry-run diff exists specifically
to let a real import be checked against that uncertainty before anything is written: it always
reports which CSV column was detected for which canonical field, and every row that couldn't be
matched -- never silently skipped, per the project's "never let a mismatch be silent" rule.
"""
import csv
import io
import logging
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.ingest.mapping import normalize_name, normalize_number
from app.ingest.printing_tags import printing_name
from app.models import Card, CardVariant, Set
from app.models.enums import Variant
from app.services.collection import (
    CollectionItemData,
    get_or_create_default_collection,
    holding_identity,
    upsert_collection_items,
)

log = logging.getLogger(__name__)

# canonical field -> header names (lowercased) that plausibly map to it across these tools.
HEADER_ALIASES: dict[str, list[str]] = {
    "set": ["set", "set name", "expansion", "edition"],
    "set_code": ["set code", "set abbreviation", "edition code", "ptcgo code"],
    "number": ["number", "card number", "collector number", "#", "no.", "card #", "card num"],
    "name": ["name", "card name", "card"],
    "printing": ["printing", "foil", "variant", "treatment", "finish", "rarity variant"],
    "condition": ["condition", "card condition"],
    "quantity": ["quantity", "qty", "count", "have", "have qty"],
    "price": ["price", "paid price", "purchase price", "cost", "price paid", "buy price"],
    "acquired_on": ["purchase date", "date acquired", "added", "date added", "acquired on"],
    "language": ["language", "lang"],
    "grade": ["grade"],
    "grader": ["grader", "grading company"],
    # Physical storage coordinates. The owner's own export carries Box/Row/Position, and losing
    # them on import is what made "where is this card?" unanswerable -- see storage_location in
    # docs/02-data-model.md. Each part is optional; whichever are present get composed.
    # A file that already has the whole location in one column (our own export) uses that as is.
    "location": ["storage location", "location"],
    "box": ["box", "binder", "container"],
    "row": ["row", "page", "shelf"],
    "position": ["position", "slot", "pocket", "index"],
    "notes": ["notes", "note", "comments", "comment"],
}

# Set names as they commonly appear in third-party collection spreadsheets/exports, mapped to
# the canonical `set.name` this project ingests from pokemontcg.io. Discovered empirically against
# a real user export (see data/pokemon_cards.csv) -- not exhaustive, extend as new mismatches show
# up. Keys and values are compared case-insensitively.
SET_NAME_ALIASES: dict[str, str] = {
    "base set": "base",
    "sword and shield": "sword & shield",
    "sword and shield promos": "swsh black star promos",
    "pokemon go": "pokémon go",
    "guardian's rising": "guardians rising",
    "dragons exhaulted": "dragons exalted",
    "undaunted": "hs—undaunted",
    "brilliant stars (trainer gallery)": "brilliant stars trainer gallery",
    "lost origin (trainer gallery)": "lost origin trainer gallery",
    "silver tempest (trainer gallery)": "silver tempest trainer gallery",
    "crown zenith (galarian gallery)": "crown zenith galarian gallery",
    "celebrations classic collection": "celebrations: classic collection",
    "swsh promos": "swsh black star promos",
    "scarlet & violet energy": "scarlet & violet energies",
    **{f"mcdonald's ({year})": f"mcdonald's collection {year}" for year in range(2011, 2030)},
}

PRINTING_ALIASES: dict[str, Variant] = {
    "normal": Variant.NORMAL,
    "non holo": Variant.NORMAL,
    "non-holo": Variant.NORMAL,
    "holo": Variant.HOLOFOIL,
    "holofoil": Variant.HOLOFOIL,
    "reverse holo": Variant.REVERSE_HOLOFOIL,
    "reverse holofoil": Variant.REVERSE_HOLOFOIL,
    "reverse": Variant.REVERSE_HOLOFOIL,
    "1st edition holofoil": Variant.FIRST_EDITION_HOLOFOIL,
    "1st edition holo": Variant.FIRST_EDITION_HOLOFOIL,
    "1st edition normal": Variant.FIRST_EDITION_NORMAL,
    "1st edition": Variant.FIRST_EDITION_NORMAL,
    "unlimited holofoil": Variant.UNLIMITED_HOLOFOIL,
    "unlimited holo": Variant.UNLIMITED_HOLOFOIL,
    "unlimited normal": Variant.UNLIMITED_NORMAL,
    "unlimited": Variant.UNLIMITED_NORMAL,
    "shadowless holofoil": Variant.SHADOWLESS_HOLOFOIL,
    "shadowless holo": Variant.SHADOWLESS_HOLOFOIL,
    "shadowless normal": Variant.SHADOWLESS_NORMAL,
    "shadowless": Variant.SHADOWLESS_NORMAL,
}


# Written-out conditions, mapped to the short codes the rest of the app uses. Anything else is kept
# as written, since there is no telling what a private code means.
CONDITION_ALIASES: dict[str, str] = {
    "MINT": "NM",
    "NEAR MINT": "NM",
    "LIGHTLY PLAYED": "LP",
    "EXCELLENT": "LP",
    "MODERATELY PLAYED": "MP",
    "HEAVILY PLAYED": "HP",
    "DAMAGED": "DMG",
}

# The owner's own spreadsheet has no printing column; its Rarity column carries the printing as a
# one-letter code. B (the base print) needs no entry: it is the canonical printing, the default.
# Codes that really are rarities (IR, SIR, UR...) have no entry either, for the same reason.
RARITY_PRINTING_CODES: dict[str, str] = {
    "R": "reverse holo",
    "H": "holo",
}


@dataclass(slots=True)
class ParsedRow:
    line_number: int
    set_name: str | None
    set_code: str | None
    number: str | None
    name: str | None
    printing: str | None
    condition: str
    quantity: int
    price: Decimal | None
    acquired_on: date | None
    language: str
    grade: str | None
    grader: str | None
    storage_location: str | None = None
    notes: str | None = None


def _text(raw: str | None) -> str | None:
    return (raw or "").strip() or None


def _parse_condition(raw: str | None) -> str:
    text = (raw or "").strip().upper()
    return CONDITION_ALIASES.get(text, text[:8]) or "NM"


def _compose_location(box: str | None, row: str | None, position: str | None) -> str | None:
    """Join whatever storage coordinates the file provides into one readable label.

    "1", "A", "3" -> "Box 1 - A3"; a file with only a box gives "Box 1". Stored as text rather
    than three columns because collections are organised in wildly different ways (boxes and
    rows here, binders and pages elsewhere) and the schema commits to a single free-text
    `storage_location`.
    """
    box = (box or "").strip()
    row = (row or "").strip()
    position = (position or "").strip()
    if not any((box, row, position)):
        return None
    cell = f"{row}{position}" if row and position else row or position
    if box and cell:
        return f"Box {box} - {cell}"
    return f"Box {box}" if box else cell


def _parse_int(raw: str | None, default: int = 1) -> int:
    if not raw or not raw.strip():
        return default
    try:
        return int(float(raw.strip()))
    except ValueError:
        return default


def _parse_price(raw: str | None) -> Decimal | None:
    if not raw or not raw.strip():
        return None
    cleaned = raw.strip().replace("$", "").replace(",", "")
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _parse_date(raw: str | None) -> date | None:
    if not raw or not raw.strip():
        return None
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(raw.strip(), fmt).date()
        except ValueError:
            continue
    return None


def detect_columns(fieldnames: Sequence[str]) -> dict[str, str]:
    """canonical field -> the actual CSV column name detected for it in this file."""
    normalized = {f.strip().lower(): f for f in fieldnames}
    mapping: dict[str, str] = {}
    for canonical, aliases in HEADER_ALIASES.items():
        for alias in aliases:
            if alias in normalized:
                mapping[canonical] = normalized[alias]
                break
    return mapping


def _rarity_code_column(columns: dict[str, str], raw_rows: list[dict]) -> str | None:
    """The Rarity column, if this file uses it for printing codes.

    "R" means Rare in most tools' exports, so the codes are only trusted when there is no real
    printing column and the file also uses "B", which is not a rarity anywhere.
    """
    if "printing" in columns or not raw_rows:
        return None
    column = next((c for c in raw_rows[0] if c and c.strip().lower() == "rarity"), None)
    if column is None:
        return None
    uses_codes = any((r.get(column) or "").strip().upper() == "B" for r in raw_rows)
    return column if uses_codes else None


def parse_csv(content: str) -> tuple[dict[str, str], list[ParsedRow]]:
    reader = csv.DictReader(io.StringIO(content))
    columns = detect_columns(reader.fieldnames or [])
    raw_rows = list(reader)
    code_column = _rarity_code_column(columns, raw_rows)
    if code_column is not None:
        columns["printing"] = code_column

    def get(row: dict, field: str) -> str | None:
        col = columns.get(field)
        return row.get(col) if col else None

    def printing(row: dict) -> str | None:
        if code_column is None:
            return get(row, "printing")
        return RARITY_PRINTING_CODES.get((row.get(code_column) or "").strip().upper())

    rows: list[ParsedRow] = []
    for line_number, raw_row in enumerate(raw_rows, start=2):  # header is line 1
        rows.append(
            ParsedRow(
                line_number=line_number,
                set_name=get(raw_row, "set"),
                set_code=get(raw_row, "set_code"),
                number=get(raw_row, "number"),
                name=get(raw_row, "name"),
                printing=printing(raw_row),
                condition=_parse_condition(get(raw_row, "condition")),
                quantity=_parse_int(get(raw_row, "quantity")),
                price=_parse_price(get(raw_row, "price")),
                acquired_on=_parse_date(get(raw_row, "acquired_on")),
                language=(get(raw_row, "language") or "EN").strip().upper() or "EN",
                grade=_text(get(raw_row, "grade")),
                grader=_text(get(raw_row, "grader")),
                notes=_text(get(raw_row, "notes")),
                storage_location=_text(get(raw_row, "location"))
                or _compose_location(
                    get(raw_row, "box"), get(raw_row, "row"), get(raw_row, "position")
                ),
            )
        )
    return columns, rows


@dataclass(slots=True)
class ImportRowResult:
    line_number: int
    # "matched", or why not: "empty", "no_set", "ambiguous_set", "no_card", "no_variant",
    # "duplicate_slot"
    status: str
    detail: str
    card_variant_id: int | None = None
    quantity: int = 0


class _Catalogue:
    """The sets and cards a file's rows are looked up in, each read from the database once."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.by_code: dict[str, list[Set]] = {}
        self.by_name: dict[str, list[Set]] = {}
        for set_row in db.execute(select(Set)).scalars():
            if set_row.ptcgo_code:
                self.by_code.setdefault(set_row.ptcgo_code, []).append(set_row)
            self.by_name.setdefault(set_row.name.strip().lower(), []).append(set_row)
        self._cards: dict[int, dict[str | None, list[Card]]] = {}
        self._cards_by_digits: dict[int, dict[int, list[Card]]] = {}

    def sets_matching(self, row: ParsedRow) -> list[Set]:
        """One set for a match, several if the name is ambiguous, none if nothing matches."""
        by_code = self.by_code.get(row.set_code or "", [])
        if len(by_code) == 1:
            return by_code
        if not row.set_name:
            return []
        name = row.set_name.strip().lower()
        return self.by_name.get(SET_NAME_ALIASES.get(name, name), [])

    def cards_numbered(self, set_id: int, number: str) -> list[Card]:
        if set_id not in self._cards:
            by_number: dict[str | None, list[Card]] = {}
            by_digits: dict[int, list[Card]] = {}
            for card in self.db.execute(
                select(Card).where(Card.set_id == set_id).options(selectinload(Card.variants))
            ).scalars():
                by_number.setdefault(normalize_number(card.number), []).append(card)
                by_digits.setdefault(card.number_sort, []).append(card)
            self._cards[set_id] = by_number
            self._cards_by_digits[set_id] = by_digits
        exact = self._cards[set_id].get(normalize_number(number), [])
        if exact or not number.strip().isdigit():
            return exact
        # Trainer Gallery and promo sets print "TG11" or "SWSH010"; spreadsheets often say 11.
        return self._cards_by_digits[set_id].get(int(number), [])


def _find_printing(card: Card, printing: str) -> CardVariant | None:
    """The card's printing a file means by `printing`: a name from PRINTING_ALIASES, or the label
    of a tagged printing ("Prerelease stamp") as our own export writes it."""
    text = printing.strip().lower()
    wanted: list[str] = []
    if text in PRINTING_ALIASES:
        wanted.append(PRINTING_ALIASES[text])
        # A bare "1st Edition" or "Unlimited" names a print run, not a finish.
        if f"{text} holofoil" in PRINTING_ALIASES:
            wanted.append(PRINTING_ALIASES[f"{text} holofoil"])
    by_name = {str(v.variant): v for v in card.variants}
    for name in wanted:
        if name in by_name:
            return by_name[name]
    return next((v for v in card.variants if printing_name(str(v.variant)).lower() == text), None)


def _match_row(row: ParsedRow, catalogue: _Catalogue) -> ImportRowResult:
    def problem(status: str, detail: str) -> ImportRowResult:
        return ImportRowResult(row.line_number, status, detail)

    if not any((_text(row.set_name), _text(row.set_code), _text(row.number), _text(row.name))):
        return problem("empty", "no card on this line")
    sets = catalogue.sets_matching(row)
    if not sets:
        return problem("no_set", f"no Set matches {row.set_name!r}")
    if len(sets) > 1:
        ids = [s.ptcg_set_id for s in sets]
        return problem("ambiguous_set", f"multiple sets match {row.set_name!r}: {ids}")
    if not row.number:
        return problem("no_card", "row has no card number")

    cards = catalogue.cards_numbered(sets[0].id, row.number)
    ambiguous = len(cards) > 1
    if ambiguous and row.name:
        name = normalize_name(row.name)
        cards = [c for c in cards if normalize_name(c.name) == name]
    if len(cards) != 1:
        return problem(
            "no_card",
            f"no card #{row.number!r} in {sets[0].ptcg_set_id!r}"
            + (" (ambiguous)" if ambiguous else ""),
        )
    card = cards[0]

    variant = _find_printing(card, row.printing) if row.printing else None
    note = ""
    if variant is None:
        if row.printing:
            note = f" (printing {row.printing!r} not recognized/available, used canonical)"
        variant = next((v for v in card.variants if v.is_canonical), None)
    if variant is None:
        return problem(
            "no_variant",
            f"card {card.ptcg_card_id} has no card_variant rows yet -- "
            "run `bb ingest prices` for this set first",
        )
    return ImportRowResult(
        row.line_number,
        "matched",
        f"{card.ptcg_card_id} ({variant.variant}){note}",
        card_variant_id=variant.id,
        quantity=row.quantity,
    )


def match_rows(db: Session, rows: list[ParsedRow]) -> list[ImportRowResult]:
    catalogue = _Catalogue(db)
    results: list[ImportRowResult] = []
    line_by_slot: dict[str, int] = {}
    for row in rows:
        result = _match_row(row, catalogue)
        if result.status == "matched" and row.storage_location is not None:
            first = line_by_slot.setdefault(row.storage_location, row.line_number)
            if first != row.line_number:
                result = ImportRowResult(
                    row.line_number,
                    "duplicate_slot",
                    f"line {first} already puts a card in {row.storage_location}",
                )
        results.append(result)
    return results


def dry_run_import(db: Session, rows: list[ParsedRow]) -> list[ImportRowResult]:
    return match_rows(db, rows)


def _merge(first: CollectionItemData, second: CollectionItemData) -> CollectionItemData:
    """Two lines of one file that describe the same holding: add the copies up, and average the
    price paid over the copies it is known for."""
    paid = [d for d in (first, second) if d.acquired_price is not None and d.quantity > 0]
    copies = sum(d.quantity for d in paid)
    if copies:
        spent = sum((d.acquired_price or Decimal(0)) * d.quantity for d in paid)
        price: Decimal | None = (Decimal(spent) / copies).quantize(Decimal("0.01"))
    else:
        price = first.acquired_price or second.acquired_price
    return replace(
        first,
        quantity=first.quantity + second.quantity,
        acquired_price=price,
        acquired_on=first.acquired_on or second.acquired_on,
        notes=first.notes or second.notes,
    )


def apply_import(db: Session, rows: list[ParsedRow]) -> list[ImportRowResult]:
    """Write every matched row, all in one transaction. Importing the same file again changes
    nothing: a file's totals replace what is recorded, they are not added to it."""
    results = match_rows(db, rows)
    collection = get_or_create_default_collection(db)
    items: dict[tuple[object, ...], CollectionItemData] = {}
    for result, row in zip(results, rows, strict=True):
        if result.status != "matched" or result.card_variant_id is None:
            continue
        data = CollectionItemData(
            card_variant_id=result.card_variant_id,
            quantity=row.quantity,
            condition=row.condition,
            language=row.language,
            is_graded=bool(row.grade),
            grade=row.grade,
            grader=row.grader,
            acquired_price=row.price,
            acquired_on=row.acquired_on,
            storage_location=row.storage_location,
            notes=row.notes,
        )
        key = holding_identity(data)
        items[key] = _merge(items[key], data) if key in items else data
    upsert_collection_items(db, collection.id, list(items.values()))
    return results
