import { useDraggable } from "@dnd-kit/core";
import { useState } from "react";
import { useDeleteInsert, useInserts, useUploadInsert } from "../lib/queries";
import type { InsertAssetOut } from "../lib/types";
import { Callout, Field, Input, SectionLabel } from "./ui";

/**
 * Art for the pockets between the cards: upload it, then drag it onto the spread.
 *
 * The size is chosen before uploading because it is what decides whether the picture is sharp
 * enough. The server measures that and refuses art that would print blurry, saying how many
 * pixels it needs.
 */

export function insertPreviewUrl(insertId: number) {
  return `/api/v1/binders/inserts/${insertId}/preview`;
}

function InsertTile({ asset, onDelete }: { asset: InsertAssetOut; onDelete: () => void }) {
  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({
    id: `insert:${asset.id}`,
    data: { insert: asset },
  });
  return (
    <div className="group/insert relative">
      <div
        ref={setNodeRef}
        {...listeners}
        {...attributes}
        role="button"
        aria-label={`${asset.name}, ${asset.width_pockets} by ${asset.height_pockets} pockets`}
        className={`flex cursor-grab touch-none items-center gap-2 rounded-lg border border-line bg-raised p-1.5 active:cursor-grabbing ${
          isDragging ? "opacity-25" : ""
        }`}
      >
        <img
          src={insertPreviewUrl(asset.id)}
          alt=""
          className="h-11 w-11 flex-none rounded-[3px] bg-well object-cover"
          draggable={false}
        />
        <div className="flex min-w-0 flex-col pr-5">
          <span className="truncate text-[11.5px] leading-tight text-ink-2">{asset.name}</span>
          <span className="font-mono text-[10px] text-ink-3">
            {asset.width_pockets}&times;{asset.height_pockets} pockets
            {asset.dpi !== null && ` · ${asset.dpi} DPI`}
          </span>
        </div>
      </div>
      <button
        type="button"
        onClick={onDelete}
        aria-label={`Delete ${asset.name}`}
        className="absolute right-1.5 top-1.5 rounded px-1 text-[13px] leading-none text-ink-4 hover:text-danger-text"
      >
        &times;
      </button>
    </div>
  );
}

export default function InsertsPanel({ rows, cols }: { rows: number; cols: number }) {
  const { data: inserts } = useInserts();
  const upload = useUploadInsert();
  const remove = useDeleteInsert();
  const [width, setWidth] = useState(1);
  const [height, setHeight] = useState(1);

  function handleFile(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = ""; // so choosing the same file again, at another size, is a change
    if (!file) return;
    upload.mutate({ file, name: file.name.replace(/\.[^.]+$/, ""), width, height });
  }

  const error = upload.error ?? remove.error;

  return (
    <div className="flex flex-col gap-3">
      <SectionLabel>Art inserts</SectionLabel>
      <div className="grid grid-cols-2 gap-2">
        <Field label="Pockets wide">
          <Input
            type="number"
            min={1}
            max={cols * 2}
            value={width}
            onChange={(e) => setWidth(Math.max(1, Number(e.target.value)))}
          />
        </Field>
        <Field label="Pockets high">
          <Input
            type="number"
            min={1}
            max={rows}
            value={height}
            onChange={(e) => setHeight(Math.max(1, Number(e.target.value)))}
          />
        </Field>
      </div>
      <label>
        <span className="sr-only">Choose an image to upload</span>
        <input
          type="file"
          accept=".png,.jpg,.jpeg,.webp,.tif,.tiff"
          onChange={handleFile}
          disabled={upload.isPending}
          className="w-full text-[11.5px] text-ink-3 file:mr-2 file:cursor-pointer file:rounded-lg file:border file:border-line-strong file:bg-raised file:px-3 file:py-1.5 file:text-[12px] file:font-semibold file:text-ink-2"
        />
      </label>
      {upload.isPending && <p className="text-[11.5px] text-ink-3">Uploading...</p>}
      {error && <Callout tone="danger">{error.message}</Callout>}

      {inserts && inserts.length === 0 && (
        <p className="text-[11.5px] leading-[1.55] text-ink-3">
          Upload a picture and drag it onto the spread. Dropped near the inner edge of a left page,
          wide art runs on across the gutter.
        </p>
      )}
      <div className="flex max-h-[60vh] flex-col gap-1.5 overflow-y-auto">
        {inserts?.map((asset) => (
          <InsertTile key={asset.id} asset={asset} onDelete={() => remove.mutate(asset.id)} />
        ))}
      </div>
    </div>
  );
}

/** The art under the pointer while it is dragged, at the shape it will have in the binder. */
export function InsertGhost({ asset }: { asset: InsertAssetOut }) {
  return (
    <img
      src={insertPreviewUrl(asset.id)}
      alt=""
      className="rounded-md border border-accent object-cover opacity-80 shadow-panel"
      style={{ width: 64 * asset.width_pockets, height: 87 * asset.height_pockets }}
    />
  );
}
