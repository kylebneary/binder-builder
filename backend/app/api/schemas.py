"""Pydantic request/response models. Routers only -- services stay Pydantic-free so they're
reusable from the CLI (see docs/01-architecture.md)."""
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.sim.optimizer import Objective
from app.sim.types import CostParams


class VariantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    variant: str
    tcgplayer_product_id: int | None
    tcgplayer_sub_type_name: str | None
    is_canonical: bool
    market_price: Decimal | None
    owned_quantity: int
    is_special: bool = False
    label: str | None = None


class CardOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ptcg_card_id: str
    number: str
    number_sort: int
    name: str
    supertype: str | None
    rarity: str | None
    artist: str | None
    image_small: str | None
    image_large: str | None
    variants: list[VariantOut]
    is_owned: bool


class SetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ptcg_set_id: str
    name: str
    series: str | None
    printed_total: int | None
    total: int | None
    release_date: date | None
    symbol_url: str | None
    logo_url: str | None


class SetDetailOut(SetOut):
    cards: list[CardOut]
    owned_count: int
    needed_count: int


class SealedProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    product_type: str
    packs_per_unit: int | None
    msrp: Decimal | None
    market_price: Decimal | None
    has_pull_rate_profile: bool


class CollectionItemIn(BaseModel):
    card_variant_id: int
    quantity: int = Field(1, ge=0)
    condition: str = "NM"
    language: str = "EN"
    is_graded: bool = False
    grader: str | None = None
    grade: str | None = None
    acquired_price: Decimal | None = None
    acquired_on: date | None = None
    storage_location: str | None = None
    notes: str | None = None


class OwnedQuantity(BaseModel):
    """How many copies of one printing the collection holds, over every condition and slot."""

    quantity: int = Field(ge=0)


class CollectionItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    collection_id: int
    card_variant_id: int
    quantity: int
    condition: str
    language: str
    is_graded: bool
    grader: str | None
    grade: str | None
    acquired_price: Decimal | None
    acquired_on: date | None
    storage_location: str | None
    notes: str | None


class PortfolioValuePointOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    observed_on: str
    total_market_value: Decimal


class PortfolioSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    collection_id: int
    total_market_value: Decimal
    total_cost_basis: Decimal
    unrealized_gain: Decimal
    item_count: int
    priced_item_count: int
    price_date: str | None


class CardQueryIn(BaseModel):
    """Mirrors services.cards.CardQuery. Empty lists mean "no constraint"."""

    q: str | None = None
    set_ids: list[int] = []
    series: list[str] = []
    rarities: list[str] = []
    supertypes: list[str] = []
    types: list[str] = []
    subtypes: list[str] = []
    artists: list[str] = []
    pokedex_numbers: list[int] = []
    variants: list[str] = []
    variant_scope: Literal["canonical", "all"] = "canonical"
    owned: Literal["owned", "missing"] | None = None
    min_price: Decimal | None = None
    max_price: Decimal | None = None
    year_from: int | None = None
    year_to: int | None = None
    goal_id: int | None = None


class CardSearchIn(CardQueryIn):
    sort: Literal["newest", "oldest", "name", "price"] = "newest"
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=60, ge=1, le=500)


class CardSearchItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ptcg_card_id: str
    number: str
    number_sort: int
    name: str
    supertype: str | None
    rarity: str | None
    artist: str | None
    types: list[str]
    subtypes: list[str]
    national_pokedex_numbers: list[int]
    image_small: str | None
    image_large: str | None
    set_id: int
    ptcg_set_id: str
    set_name: str
    series: str | None
    release_date: date | None
    variants: list[VariantOut]
    is_owned: bool


class CardSearchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    total: int
    offset: int
    limit: int
    cards: list[CardSearchItemOut]
    unplaceable_count: int


class FacetValueOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    value: str
    count: int
    label: str | None = None


class SpeciesFacetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    pokedex_number: int
    name: str
    count: int


class CardFacetsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    rarities: list[FacetValueOut]
    supertypes: list[FacetValueOut]
    types: list[FacetValueOut]
    subtypes: list[FacetValueOut]
    artists: list[FacetValueOut]
    series: list[FacetValueOut]
    variants: list[FacetValueOut]
    species: list[SpeciesFacetOut]


class GoalIn(BaseModel):
    name: str
    goal_type: str
    set_id: int | None = None
    filter_json: dict | None = None
    # The worst condition that counts as owned. DMG counts every copy.
    target_condition: str = "DMG"
    # Custom goals: the hand-picked starting list, plus optionally every card a search matches
    # (a frozen snapshot). Filter goals: `query` is stored as the live filter instead of
    # `filter_json`, so the UI never has to know the stored key names.
    card_variant_ids: list[int] = []
    query: CardQueryIn | None = None


class GoalItemsEditIn(BaseModel):
    add: list[int] = []
    remove: list[int] = []
    # "Add every card this search matches" without the client paging through the results.
    add_query: CardQueryIn | None = None


class GoalItemsEditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    added: int
    removed: int
    item_count: int


class GoalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    goal_type: str
    set_id: int | None
    filter_json: dict | None
    target_condition: str


class NeedItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    card_variant_id: int
    card_name: str
    number: str
    rarity: str | None
    variant: str
    required_qty: int
    owned_qty: int
    need_qty: int
    market_price: Decimal | None
    set_name: str
    ptcg_set_id: str
    image_small: str | None
    variant_label: str | None = None


class SinglesCostOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    n_cards: int
    subtotal: Decimal
    orders: int
    shipping: Decimal
    tax: Decimal
    total: Decimal


class GoalDetailOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    goal_type: str
    set_id: int | None
    target_condition: str
    filter_json: dict | None
    items: list[NeedItemOut]
    cost: SinglesCostOut
    unpriced_count: int


class CostParamsIn(BaseModel):
    """Cost assumptions to override. Unset fields keep `CostParams`' own defaults."""

    shipping_per_order: float | None = Field(None, ge=0)
    cards_per_order: int | None = Field(None, ge=1)
    sealed_shipping: float | None = Field(None, ge=0)
    sales_tax_rate: float | None = Field(None, ge=0, le=1)
    liquidation_rate: float | None = Field(None, ge=0, le=1)
    resale_floor: float | None = Field(None, ge=0)
    bulk_threshold: float | None = Field(None, ge=0)
    bulk_lot_price: float | None = Field(None, ge=0)

    def cost_params(self) -> CostParams:
        given = self.model_dump(include=set(CostParamsIn.model_fields), exclude_none=True)
        return replace(CostParams(), **given)


class SimulateIn(CostParamsIn):
    objective: Objective = Objective.MIN_EXPECTED_COST
    # max_completion_under_budget needs a budget; min_cost_for_target_completion reads the other
    # two: "at least this share of the needed cards from packs, this surely".
    budget: float | None = Field(None, gt=0)
    target_completion: float = Field(0.8, gt=0, le=1)
    confidence: float = Field(0.9, gt=0, lt=1)
    n_trials: int = Field(20_000, ge=1, le=200_000)
    seed: int = Field(0, ge=0)
    sealed_product_ids: list[int] | None = None


class StrategyOut(BaseModel):
    units: dict[int, int]  # sealed_product_id -> qty


class SimResultOut(BaseModel):
    mean: float
    sd: float
    p10: float
    p50: float
    p90: float
    p95: float
    p_complete_from_sealed: float
    expected_cards_remaining: float
    n_trials: int
    seed: int
    histogram_counts: list[int]
    histogram_edges: list[float]


class MassEntryBatchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    key: str
    label: str
    can_paste: bool
    n_cards: int
    text: str


class RankedStrategyOut(BaseModel):
    simulation_run_id: int
    strategy: StrategyOut
    result: SimResultOut
    # The chance that finishing the goal costs no more than the requested budget.
    p_within_budget: float | None = None


class UnsimulatableProductOut(BaseModel):
    sealed_product_id: int
    name: str
    reason: str


class SimulateResponseOut(BaseModel):
    goal_id: int
    objective: str
    ranked: list[RankedStrategyOut]
    unsimulatable: list[UnsimulatableProductOut]
    uncovered_needed_price_sum: Decimal
    unpriced_needed_count: int
    n_evaluated: int


class SensitivityIn(CostParamsIn):
    sealed_product_ids: dict[int, int] = {}  # sealed_product_id -> qty; empty == singles only
    n_trials: int = Field(20_000, ge=1, le=200_000)
    seed: int = Field(0, ge=0)


class SensitivityFactorOut(BaseModel):
    name: str
    baseline_cost: float
    low_cost: float
    high_cost: float


class SensitivityOut(BaseModel):
    robust: bool
    baseline_mean: float
    strategy_mean: float
    factors: list[SensitivityFactorOut]


class BinderIn(BaseModel):
    name: str = Field(min_length=1)
    rows: int = Field(3, ge=1, le=10)
    cols: int = Field(3, ge=1, le=10)
    pages: int = Field(20, ge=1, le=1000)
    is_side_loading: bool = True
    gutter_mm: int = Field(6, ge=0, le=50)
    notes: str | None = None


class BinderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    rows: int
    cols: int
    pages: int
    is_side_loading: bool
    gutter_mm: int
    notes: str | None


class PlacementIn(BaseModel):
    page_index: int
    row: int
    col: int
    kind: str = "card"
    row_span: int = 1
    col_span: int = 1
    card_variant_id: int | None = None
    insert_asset_id: int | None = None
    spans_gutter: bool = False
    z_order: int = 0


class PlacementCellIn(BaseModel):
    page_index: int
    row: int
    col: int


class PlacementBatchIn(BaseModel):
    upserts: list[PlacementIn] = []
    clears: list[PlacementCellIn] = []


class PlacementOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    page_index: int
    row: int
    col: int
    row_span: int
    col_span: int
    kind: str
    card_variant_id: int | None
    insert_asset_id: int | None
    spans_gutter: bool
    z_order: int
    card_name: str | None = None
    number: str | None = None
    rarity: str | None = None
    variant: str | None = None
    image_small: str | None = None
    image_large: str | None = None
    is_owned: bool = False
    insert_name: str | None = None


class BinderLayoutOut(BinderOut):
    placements: list[PlacementOut]
    not_owned_count: int


class InsertAssetOut(BaseModel):
    """A stored insert. `dpi` is the measured effective DPI at the declared pocket span, not
    metadata read out of the file -- see services/inserts.py."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    image_path: str
    width_pockets: int
    height_pockets: int
    dpi: int | None
    source_note: str | None


class AutoLayoutIn(BaseModel):
    # Exactly one of the two: lay out a whole set, or exactly a goal's cards.
    set_id: int | None = None
    goal_id: int | None = None
    mode: str = "set_order"
    canonical_only: bool = True
    skip_reverse_holos: bool = False
    group_by_rarity: bool = False
    start_subset_on_new_page: bool = False
    replace: bool = True


class MichiWeightsIn(BaseModel):
    """The score weights from docs/05-binder-spec.md. User-adjustable because they encode taste."""

    symmetry: float = Field(default=0.30, ge=0.0, le=1.0)
    colour: float = Field(default=0.25, ge=0.0, le=1.0)
    hero: float = Field(default=0.20, ge=0.0, le=1.0)
    fill: float = Field(default=0.15, ge=0.0, le=1.0)
    orphan: float = Field(default=0.10, ge=0.0, le=1.0)


class MichiLayoutIn(BaseModel):
    # Exactly one of the two, as in AutoLayoutIn.
    set_id: int | None = None
    goal_id: int | None = None
    cluster_key: str = "species"
    trials: int = Field(default=24, ge=1, le=200)
    seed: int = 0
    canonical_only: bool = True
    weights: MichiWeightsIn = Field(default_factory=MichiWeightsIn)


class MichiScoreOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    total: float
    symmetry: float | None
    colour: float | None
    hero: float | None
    fill: float | None
    orphan: float
    # Which terms could be measured at all. Colour needs `bb binder extract-colors` to have run;
    # hero needs a template with a hero slot. The UI says so rather than showing a silent zero.
    measured: list[str]
    unmeasured: list[str]


class MichiLayoutOut(BaseModel):
    placed: int
    unplaced: int
    groups: int
    trials: int
    score: MichiScoreOut


class AutoLayoutOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    placed: int
    unplaced: int
    pages_used: int
    skipped_no_variant: int = 0


class HoldingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    item_id: int
    item_ids: list[int]
    copies: int
    locations: list[str]
    card_variant_id: int
    card_id: int
    ptcg_card_id: str
    name: str
    number: str
    number_sort: int
    set_id: int
    set_name: str
    ptcg_set_id: str
    rarity: str | None
    variant: str
    condition: str
    language: str
    quantity: int
    is_graded: bool
    grade: str | None
    storage_location: str | None
    acquired_price: Decimal | None
    market_price: Decimal | None
    market_value: Decimal | None
    image_small: str | None
