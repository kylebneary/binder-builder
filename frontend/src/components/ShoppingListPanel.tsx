import { useState } from "react";
import { useMassEntry } from "../lib/queries";
import type { MassEntryBatchOut } from "../lib/types";
import { Button, Callout, Panel, SectionLabel } from "./ui";

/** A goal's still-needed cards as TCGplayer Mass Entry lists. One list per printing, because
 *  Mass Entry applies its printing preference to everything pasted at once. */
export default function ShoppingListPanel({ goalId, name }: { goalId: number; name: string }) {
  const { data, isLoading, error } = useMassEntry(goalId, true);

  return (
    <Panel className="mb-4 p-4">
      <SectionLabel className="mb-2">TCGplayer shopping list</SectionLabel>
      <p className="mb-3 text-[12.5px] leading-[1.6] text-ink-3">
        Paste each list into{" "}
        <a
          href="https://www.tcgplayer.com/massentry"
          target="_blank"
          rel="noreferrer"
          className="text-accent-text underline"
        >
          Mass Entry
        </a>{" "}
        separately. Before adding a list to your cart, open the preferences there and select only
        the printing it is named for.
      </p>
      {isLoading && <p className="text-[12.5px] text-ink-3">Loading...</p>}
      {error && <Callout tone="danger">{(error as Error).message}</Callout>}
      <div className="flex flex-col gap-2">
        {data?.map((batch) => <BatchRow key={batch.key} batch={batch} name={name} />)}
      </div>
    </Panel>
  );
}

function BatchRow({ batch, name }: { batch: MassEntryBatchOut; name: string }) {
  const [status, setStatus] = useState<"idle" | "copied" | "failed">("idle");

  async function copy() {
    try {
      await navigator.clipboard.writeText(batch.text);
      setStatus("copied");
    } catch {
      setStatus("failed");
    }
  }

  function download() {
    const url = URL.createObjectURL(new Blob([batch.text], { type: "text/plain" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `${name.replace(/[^a-z0-9]+/gi, "-").toLowerCase()}-${batch.key}.txt`;
    a.click();
    URL.revokeObjectURL(url);
  }

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-line px-3 py-2">
      <span className="text-[13px] text-ink">
        {batch.label}{" "}
        <span className="text-ink-3">
          · {batch.n_cards} card{batch.n_cards === 1 ? "" : "s"}
        </span>
      </span>
      <span className="flex gap-2">
        {batch.can_paste && (
          <Button variant="secondary" onClick={copy}>
            {status === "copied" ? "Copied" : status === "failed" ? "Copy failed" : "Copy"}
          </Button>
        )}
        <Button variant="secondary" onClick={download}>
          Download
        </Button>
      </span>
    </div>
  );
}
