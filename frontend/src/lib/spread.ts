/**
 * Where things go on a spread, and what a drop there would replace.
 *
 * Columns follow `backend/app/binder/layout.py`: a placement's `col` counts within its own page,
 * except for one that crosses the gutter, which belongs to the left page and counts across both.
 */
import type { PlacementBatchIn, PlacementIn, PlacementOut } from "./types";

export interface Cell {
  page_index: number;
  row: number;
  col: number;
}

/** What is being placed: the content of a pocket, without its position. */
export type Content = Omit<PlacementIn, "page_index" | "row" | "col" | "spans_gutter">;

interface Grid {
  rows: number;
  cols: number;
  is_side_loading: boolean;
}

export function cellOf(p: Cell): Cell {
  return { page_index: p.page_index, row: p.row, col: p.col };
}

export function sameCell(a: Cell, b: Cell): boolean {
  return a.page_index === b.page_index && a.row === b.row && a.col === b.col;
}

/** The pockets something covers, as "spread:row:column across the spread". */
function covered(p: Cell & { row_span?: number; col_span?: number }, cols: number): string[] {
  const spread = Math.floor(p.page_index / 2);
  const left = p.col + (p.page_index % 2) * cols;
  const out: string[] = [];
  for (let row = p.row; row < p.row + (p.row_span ?? 1); row++) {
    for (let col = left; col < left + (p.col_span ?? 1); col++) out.push(`${spread}:${row}:${col}`);
  }
  return out;
}

/**
 * The placement for dropping `content` on a pocket. Art wider than what is left of the page moves
 * back to fit, or, from the left page of a side-loading binder, runs on across the gutter.
 */
export function fitAt(content: Content, at: Cell, grid: Grid): PlacementIn {
  const width = content.col_span ?? 1;
  const row = Math.max(0, Math.min(at.row, grid.rows - (content.row_span ?? 1)));
  const overflows = at.col + width > grid.cols;
  const crosses = overflows && at.page_index % 2 === 0 && grid.is_side_loading && width > 1;
  const col = overflows && !crosses ? Math.max(0, grid.cols - width) : at.col;
  return { ...content, page_index: at.page_index, row, col, spans_gutter: crosses };
}

/** A placement as the upsert that would recreate it, or that puts it somewhere else. */
export function asUpsert(p: PlacementOut): PlacementIn {
  return {
    ...cellOf(p),
    kind: p.kind,
    row_span: p.row_span,
    col_span: p.col_span,
    card_variant_id: p.card_variant_id,
    insert_asset_id: p.insert_asset_id,
    spans_gutter: p.spans_gutter,
    z_order: p.z_order,
  };
}

/**
 * The gesture "put this here", with its exact inverse.
 *
 * `from` is the placement being moved, if it was already in the binder. Dropping one card on
 * another swaps them. Anything else in the way is taken out, and undo puts it back.
 */
export function placeEdit(
  placement: PlacementIn,
  placements: PlacementOut[],
  grid: Grid,
  from?: PlacementOut,
): { apply: PlacementBatchIn; invert: PlacementBatchIn } {
  const target = new Set(covered(placement, grid.cols));
  const inTheWay = placements.filter(
    (p) => p.id !== from?.id && covered(p, grid.cols).some((pocket) => target.has(pocket)),
  );
  const single = (p: { row_span?: number; col_span?: number }) =>
    (p.row_span ?? 1) === 1 && (p.col_span ?? 1) === 1;

  if (from && inTheWay.length === 1 && single(from) && single(inTheWay[0])) {
    const other = inTheWay[0];
    return {
      apply: { upserts: [placement, { ...asUpsert(other), ...cellOf(from) }] },
      invert: { upserts: [asUpsert(from), asUpsert(other)] },
    };
  }

  const replaced = from ? [...inTheWay, from] : inTheWay;
  const homes = replaced.map(cellOf);
  return {
    apply: {
      upserts: [placement],
      clears: homes.filter((home) => !sameCell(home, placement)),
    },
    invert: {
      upserts: replaced.map(asUpsert),
      clears: homes.some((home) => sameCell(home, placement)) ? [] : [cellOf(placement)],
    },
  };
}
