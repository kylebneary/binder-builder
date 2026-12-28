// Mirrors backend/app/api/schemas.py. Money fields are strings on the wire (Pydantic
// serializes Decimal as a string), parsed with parseMoney below rather than Number() directly.

export interface VariantOut {
  id: number;
  variant: string;
  tcgplayer_product_id: number | null;
  tcgplayer_sub_type_name: string | null;
  is_canonical: boolean;
  market_price: string | null;
  owned_quantity: number;
  /** A stamp or promo printing: counted by a Grand Master Set, not a Master Set. */
  is_special?: boolean;
  /** Collector-facing name for a tagged printing ("Prerelease stamp"); null for base ones. */
  label?: string | null;
}

export interface CardOut {
  id: number;
  ptcg_card_id: string;
  number: string;
  number_sort: number;
  name: string;
  supertype: string | null;
  rarity: string | null;
  artist: string | null;
  image_small: string | null;
  image_large: string | null;
  variants: VariantOut[];
  is_owned: boolean;
}

export interface SetOut {
  id: number;
  ptcg_set_id: string;
  name: string;
  series: string | null;
  printed_total: number | null;
  total: number | null;
  release_date: string | null;
  symbol_url: string | null;
  logo_url: string | null;
}

export interface SetDetailOut extends SetOut {
  cards: CardOut[];
  owned_count: number;
  needed_count: number;
}

export interface CollectionItemIn {
  card_variant_id: number;
  quantity?: number;
  condition?: string;
  language?: string;
  is_graded?: boolean;
  grader?: string | null;
  grade?: string | null;
  acquired_price?: string | null;
  acquired_on?: string | null;
  storage_location?: string | null;
  notes?: string | null;
}

export interface CollectionItemOut {
  id: number;
  collection_id: number;
  card_variant_id: number;
  quantity: number;
  condition: string;
  language: string;
  is_graded: boolean;
  grader: string | null;
  grade: string | null;
  acquired_price: string | null;
  acquired_on: string | null;
  storage_location: string | null;
  notes: string | null;
}

export interface PortfolioSummaryOut {
  collection_id: number;
  total_market_value: string;
  total_cost_basis: string;
  unrealized_gain: string;
  item_count: number;
  priced_item_count: number;
  price_date: string | null;
}

export interface PortfolioValuePointOut {
  observed_on: string;
  total_market_value: string;
}

/* ------------------------------------------------------------- card search */

/** Mirrors CardQueryIn. Empty lists and null mean "no constraint". */
export interface CardQuery {
  q?: string | null;
  set_ids?: number[];
  series?: string[];
  rarities?: string[];
  supertypes?: string[];
  types?: string[];
  subtypes?: string[];
  artists?: string[];
  pokedex_numbers?: number[];
  variants?: string[];
  variant_scope?: "canonical" | "all";
  owned?: "owned" | "missing" | null;
  min_price?: string | null;
  max_price?: string | null;
  year_from?: number | null;
  year_to?: number | null;
  goal_id?: number | null;
}

export type CardSort = "newest" | "oldest" | "name" | "price";

export interface CardSearchIn extends CardQuery {
  sort?: CardSort;
  offset?: number;
  limit?: number;
}

export interface CardSearchItem {
  id: number;
  ptcg_card_id: string;
  number: string;
  number_sort: number;
  name: string;
  supertype: string | null;
  rarity: string | null;
  artist: string | null;
  types: string[];
  subtypes: string[];
  national_pokedex_numbers: number[];
  image_small: string | null;
  image_large: string | null;
  set_id: number;
  ptcg_set_id: string;
  set_name: string;
  series: string | null;
  release_date: string | null;
  /** Only the variants that matched the query. */
  variants: VariantOut[];
  is_owned: boolean;
}

export interface CardSearchOut {
  total: number;
  offset: number;
  limit: number;
  cards: CardSearchItem[];
  /** Matching cards with no priced variant -- they cannot go in a goal or a binder yet. */
  unplaceable_count: number;
}

export interface FacetValue {
  value: string;
  count: number;
  label?: string | null;
}

export interface SpeciesFacet {
  pokedex_number: number;
  name: string;
  count: number;
}

export interface CardFacetsOut {
  rarities: FacetValue[];
  supertypes: FacetValue[];
  types: FacetValue[];
  subtypes: FacetValue[];
  artists: FacetValue[];
  series: FacetValue[];
  variants: FacetValue[];
  species: SpeciesFacet[];
}

export type GoalType = "set" | "master_set" | "grand_master_set" | "filter" | "custom";

export interface GoalIn {
  name: string;
  goal_type: GoalType;
  set_id?: number | null;
  filter_json?: Record<string, unknown> | null;
  target_condition?: string;
  card_variant_ids?: number[];
  query?: CardQuery | null;
}

export interface GoalItemsEditIn {
  add?: number[];
  remove?: number[];
  add_query?: CardQuery | null;
}

export interface GoalItemsEditOut {
  added: number;
  removed: number;
  item_count: number;
}

export interface GoalOut {
  id: number;
  name: string;
  goal_type: string;
  set_id: number | null;
  filter_json: Record<string, unknown> | null;
  target_condition: string;
}

export interface NeedItemOut {
  card_variant_id: number;
  card_name: string;
  number: string;
  rarity: string | null;
  variant: string;
  required_qty: number;
  owned_qty: number;
  need_qty: number;
  market_price: string | null;
  set_name: string;
  ptcg_set_id: string;
  image_small: string | null;
  variant_label?: string | null;
}

export interface SinglesCostOut {
  n_cards: number;
  subtotal: string;
  orders: number;
  shipping: string;
  tax: string;
  total: string;
}

export interface GoalDetailOut {
  id: number;
  name: string;
  goal_type: string;
  set_id: number | null;
  target_condition: string;
  filter_json: Record<string, unknown> | null;
  items: NeedItemOut[];
  cost: SinglesCostOut;
  unpriced_count: number;
}

export interface SealedProductOut {
  id: number;
  name: string;
  product_type: string;
  packs_per_unit: number | null;
  msrp: string | null;
  market_price: string | null;
  has_pull_rate_profile: boolean;
}

export type Objective =
  | "min_expected_cost"
  | "min_p90_cost"
  | "max_completion_under_budget"
  | "min_cost_for_target_completion";

export interface SimulateIn {
  objective?: Objective;
  /** Needed by max_completion_under_budget. */
  budget?: number;
  /** For min_cost_for_target_completion: at least this share from packs, this surely. */
  target_completion?: number;
  confidence?: number;
  n_trials?: number;
  seed?: number;
  sealed_product_ids?: number[] | null;
  shipping_per_order?: number;
  cards_per_order?: number;
  sealed_shipping?: number;
  sales_tax_rate?: number;
  liquidation_rate?: number;
  resale_floor?: number;
  bulk_threshold?: number;
  bulk_lot_price?: number;
}

export interface StrategyOut {
  units: Record<string, number>; // sealed_product_id (as string, JSON object key) -> qty
}

export interface SimResultOut {
  mean: number;
  sd: number;
  p10: number;
  p50: number;
  p90: number;
  p95: number;
  p_complete_from_sealed: number;
  expected_cards_remaining: number;
  n_trials: number;
  seed: number;
  histogram_counts: number[];
  histogram_edges: number[];
}

export interface RankedStrategyOut {
  simulation_run_id: number;
  strategy: StrategyOut;
  result: SimResultOut;
  p_within_budget: number | null;
}

export interface UnsimulatableProductOut {
  sealed_product_id: number;
  name: string;
  reason: string;
}

export interface SimulateResponseOut {
  goal_id: number;
  objective: string;
  ranked: RankedStrategyOut[];
  unsimulatable: UnsimulatableProductOut[];
  uncovered_needed_price_sum: string;
  unpriced_needed_count: number;
  n_evaluated: number;
}

export interface MassEntryBatchOut {
  key: string;
  label: string;
  can_paste: boolean;
  n_cards: number;
  text: string;
}

export interface SensitivityIn {
  sealed_product_ids: Record<number, number>;
  n_trials?: number;
  seed?: number;
  shipping_per_order?: number;
  cards_per_order?: number;
  sealed_shipping?: number;
  sales_tax_rate?: number;
  liquidation_rate?: number;
  resale_floor?: number;
  bulk_threshold?: number;
  bulk_lot_price?: number;
}

export interface SensitivityFactorOut {
  name: string;
  baseline_cost: number;
  low_cost: number;
  high_cost: number;
}

export interface SensitivityOut {
  robust: boolean;
  baseline_mean: number;
  strategy_mean: number;
  factors: SensitivityFactorOut[];
}

export function parseMoney(value: string | null): number | null {
  if (value === null) return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

export function formatMoney(value: string | null): string {
  const n = parseMoney(value);
  return n === null ? "—" : `$${n.toFixed(2)}`;
}

/** A single card's or printing's price: "Unpriced" rather than a dash when the feed has none, so
 * a known printing with no price reads as such rather than as missing data. */
export function formatPrice(value: string | null): string {
  return parseMoney(value) === null ? "Unpriced" : formatMoney(value);
}

/* ------------------------------------------------------------------- binder */

export interface BinderIn {
  name: string;
  rows?: number;
  cols?: number;
  pages?: number;
  is_side_loading?: boolean;
  gutter_mm?: number;
  notes?: string | null;
}

export interface BinderOut {
  id: number;
  name: string;
  rows: number;
  cols: number;
  pages: number;
  is_side_loading: boolean;
  gutter_mm: number;
  notes: string | null;
}

export type PlacementKind = "card" | "insert" | "empty";

export interface PlacementIn {
  page_index: number;
  row: number;
  col: number;
  kind?: PlacementKind;
  row_span?: number;
  col_span?: number;
  card_variant_id?: number | null;
  insert_asset_id?: number | null;
  spans_gutter?: boolean;
  z_order?: number;
}

export interface PlacementCellIn {
  page_index: number;
  row: number;
  col: number;
}

export interface PlacementBatchIn {
  upserts?: PlacementIn[];
  clears?: PlacementCellIn[];
}

export interface PlacementOut {
  id: number;
  page_index: number;
  row: number;
  col: number;
  row_span: number;
  col_span: number;
  kind: PlacementKind;
  card_variant_id: number | null;
  insert_asset_id: number | null;
  spans_gutter: boolean;
  z_order: number;
  card_name: string | null;
  number: string | null;
  rarity: string | null;
  variant: string | null;
  image_small: string | null;
  image_large: string | null;
  is_owned: boolean;
  insert_name?: string | null;
}

export interface InsertAssetOut {
  id: number;
  name: string;
  width_pockets: number;
  height_pockets: number;
  dpi: number | null;
  source_note: string | null;
}

export interface BinderLayoutOut extends BinderOut {
  placements: PlacementOut[];
  not_owned_count: number;
}

/** Exactly one of set_id / goal_id. */
export interface AutoLayoutIn {
  set_id?: number;
  goal_id?: number;
  mode?: "set_order" | "rarity_tiered";
  canonical_only?: boolean;
  skip_reverse_holos?: boolean;
  group_by_rarity?: boolean;
  start_subset_on_new_page?: boolean;
  replace?: boolean;
}

export interface AutoLayoutOut {
  placed: number;
  unplaced: number;
  pages_used: number;
  /** Cards in the set with no priced variant, so nothing could be placed for them at all. */
  skipped_no_variant: number;
}

/** The fields that can make a holding distinct. Mirrors HoldingGroupKey. The card variant is
 * always part of the key, so it is not listed here. */
export type HoldingGroupKey = "condition" | "language" | "graded" | "grade" | "location";

/** What the backend groups by when the request says nothing. Mirrors DEFAULT_GROUP_KEYS. */
export const DEFAULT_GROUP_KEYS: HoldingGroupKey[] = ["condition", "language", "graded", "grade"];

/** What makes cards belong together in a Michi layout. Mirrors ClusterKey. */
export type ClusterKey = "species" | "artist" | "colour" | "evolution";

/** Score weights from docs/05-binder-spec.md. Mirrors MichiWeightsIn. */
export interface MichiWeights {
  symmetry: number;
  colour: number;
  hero: number;
  fill: number;
  orphan: number;
}

export const DEFAULT_MICHI_WEIGHTS: MichiWeights = {
  symmetry: 0.3,
  colour: 0.25,
  hero: 0.2,
  fill: 0.15,
  orphan: 0.1,
};

/** Exactly one of set_id / goal_id. */
export interface MichiLayoutIn {
  set_id?: number;
  goal_id?: number;
  cluster_key: ClusterKey;
  trials?: number;
  seed?: number;
  canonical_only?: boolean;
  weights: MichiWeights;
}

/** A term is null when it could not be measured at all -- colour needs extracted card colours,
 * hero needs a template with a hero slot. Shown as "not measured", never as zero. */
export interface MichiScoreOut {
  total: number;
  symmetry: number | null;
  colour: number | null;
  hero: number | null;
  fill: number | null;
  orphan: number;
  measured: string[];
  unmeasured: string[];
}

export interface MichiLayoutOut {
  placed: number;
  unplaced: number;
  groups: number;
  trials: number;
  score: MichiScoreOut;
}


/** One holding -- a group of physical cards, not necessarily one card. Mirrors HoldingOut. */
export interface HoldingOut {
  item_id: number;
  item_ids: number[];
  copies: number;
  locations: string[];
  card_variant_id: number;
  card_id: number;
  ptcg_card_id: string;
  name: string;
  number: string;
  number_sort: number;
  set_id: number;
  set_name: string;
  ptcg_set_id: string;
  rarity: string | null;
  variant: string;
  condition: string;
  language: string;
  quantity: number;
  is_graded: boolean;
  grade: string | null;
  storage_location: string | null;
  acquired_price: string | null;
  market_price: string | null;
  market_value: string | null;
  image_small: string | null;
}
