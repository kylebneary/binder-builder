import { useState } from "react";
import { Link } from "react-router-dom";
import {
  Button,
  ConfirmButton,
  EmptyState,
  Field,
  Input,
  Page,
  PageHeader,
  Panel,
  SectionLabel,
  Segmented,
  Tag,
} from "../components/ui";
import { useBinders, useCreateBinder, useDeleteBinder, useUpdateBinder } from "../lib/queries";
import type { BinderOut } from "../lib/types";

/** The grid sizes docs/05-binder-spec.md commits to. Segmented was written for this switch. */
const GRIDS = [
  { value: "3x3", label: "3×3" },
  { value: "2x2", label: "2×2" },
  { value: "3x4", label: "3×4" },
  { value: "4x4", label: "4×4" },
] as const;

type Grid = (typeof GRIDS)[number]["value"];

function parseGrid(grid: Grid): { rows: number; cols: number } {
  const [rows, cols] = grid.split("x").map(Number);
  return { rows, cols };
}

/** One binder in the list: a link to its designer, or a form for its name and page count. */
function BinderRow({ binder }: { binder: BinderOut }) {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(binder.name);
  const [pages, setPages] = useState(binder.pages);
  const update = useUpdateBinder(binder.id);
  const remove = useDeleteBinder();

  function handleSave(e: React.FormEvent) {
    e.preventDefault();
    const { rows, cols, is_side_loading, gutter_mm, notes } = binder;
    update.mutate(
      { name: name.trim(), pages, rows, cols, is_side_loading, gutter_mm, notes },
      { onSuccess: () => setEditing(false) },
    );
  }

  const error = update.error ?? remove.error;

  return (
    <div className="rounded-[11px] border border-line bg-raised px-4 py-3.5 shadow-panel transition-colors hover:border-accent-line">
      {editing ? (
        <form onSubmit={handleSave} className="flex flex-wrap items-end gap-3">
          <div className="min-w-[180px] flex-1">
            <Field label="Name">
              <Input value={name} onChange={(e) => setName(e.target.value)} autoFocus />
            </Field>
          </div>
          <div className="w-24">
            <Field label="Pages">
              <Input
                type="number"
                min={1}
                value={pages}
                onChange={(e) => setPages(Number(e.target.value))}
              />
            </Field>
          </div>
          <Button type="submit" disabled={!name.trim() || pages < 1 || update.isPending}>
            Save
          </Button>
          <Button
            type="button"
            variant="secondary"
            onClick={() => {
              setName(binder.name);
              setPages(binder.pages);
              update.reset();
              setEditing(false);
            }}
          >
            Cancel
          </Button>
        </form>
      ) : (
        <div className="flex items-center gap-3">
          <Link to={`/binders/${binder.id}`} className="flex min-w-0 flex-1 flex-col gap-0.5">
            <span className="truncate text-[13.5px] font-semibold text-ink">{binder.name}</span>
            <span className="text-[11.5px] text-ink-3">
              {binder.rows}&times;{binder.cols} &middot; {binder.pages} pages &middot;{" "}
              {binder.is_side_loading ? "side-loading" : "top-loading"}
            </span>
          </Link>
          <Tag tone="accent">{binder.rows * binder.cols * binder.pages} POCKETS</Tag>
          <Button variant="secondary" onClick={() => setEditing(true)}>
            Edit
          </Button>
          <ConfirmButton
            confirmLabel="Delete for good?"
            onConfirm={() => remove.mutate(binder.id)}
            disabled={remove.isPending}
          >
            Delete
          </ConfirmButton>
        </div>
      )}
      {error && <p className="mt-2 text-[12px] text-danger-text">{error.message}</p>}
    </div>
  );
}

export default function BindersPage() {
  const { data: binders, isLoading } = useBinders();
  const createBinder = useCreateBinder();

  const [name, setName] = useState("");
  const [grid, setGrid] = useState<Grid>("3x3");
  const [pages, setPages] = useState(20);
  const [sideLoading, setSideLoading] = useState(true);

  const canSubmit = name.trim().length > 0 && pages > 0;

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!canSubmit) return;
    createBinder.mutate(
      { name: name.trim(), ...parseGrid(grid), pages, is_side_loading: sideLoading },
      { onSuccess: () => setName("") },
    );
  }

  return (
    <Page width="narrow">
      <PageHeader
        title="Binders"
        subtitle="Plan a physical binder page by page, then print the inserts"
      />

      <Panel className="mb-6 p-4">
        <SectionLabel className="mb-3.5">New binder</SectionLabel>
        <form onSubmit={handleSubmit} className="flex flex-col gap-3.5">
          <div className="flex flex-col gap-3.5 sm:flex-row sm:items-end">
            <div className="flex-1">
              <Field label="Name">
                <Input
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Surging Sparks master"
                />
              </Field>
            </div>
            <div className="sm:w-28">
              <Field label="Pages">
                <Input
                  type="number"
                  min={1}
                  value={pages}
                  onChange={(e) => setPages(Number(e.target.value))}
                />
              </Field>
            </div>
          </div>

          <div className="flex flex-wrap items-end gap-5">
            <div className="flex flex-col gap-1.5">
              <span className="text-[12.5px] font-medium text-ink-2">Pocket grid</span>
              <Segmented
                value={grid}
                onChange={(v) => setGrid(v)}
                options={GRIDS.map((g) => ({ value: g.value, label: g.label }))}
              />
            </div>

            <div className="flex flex-col gap-1.5">
              <span className="text-[12.5px] font-medium text-ink-2">Page loading</span>
              <Segmented
                value={sideLoading ? "side" : "top"}
                onChange={(v) => setSideLoading(v === "side")}
                options={[
                  { value: "side", label: "Side" },
                  { value: "top", label: "Top" },
                ]}
              />
            </div>

            <div className="flex-1" />
            <Button type="submit" disabled={!canSubmit || createBinder.isPending}>
              {createBinder.isPending ? "Creating..." : "Create binder"}
            </Button>
          </div>

          {!sideLoading && (
            <p className="text-[11.5px] text-ink-3">
              Top-loading pages cannot hold artwork that crosses the gutter &mdash; the pocket lip
              cuts across it, so those placements are refused.
            </p>
          )}
        </form>
        {createBinder.isError && (
          <p className="mt-3 text-[12px] text-danger-text">
            {(createBinder.error as Error).message}
          </p>
        )}
      </Panel>

      {isLoading ? (
        <p className="font-mono text-[12px] uppercase tracking-[0.08em] text-ink-3">
          Loading binders
        </p>
      ) : !binders || binders.length === 0 ? (
        <EmptyState title="No binders yet">
          Create one above, then drag cards into its pockets.
        </EmptyState>
      ) : (
        <div className="flex flex-col gap-2">
          {binders.map((b) => (
            <BinderRow key={b.id} binder={b} />
          ))}
        </div>
      )}
    </Page>
  );
}
