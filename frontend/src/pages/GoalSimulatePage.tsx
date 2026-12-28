import { useMemo, useState } from "react";
import { useParams } from "react-router-dom";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  useGoalDetail,
  useRunSensitivity,
  useRunSimulation,
  useSealedProducts,
  useSets,
} from "../lib/queries";
import type {
  Objective,
  RankedStrategyOut,
  SealedProductOut,
  SensitivityOut,
  SimulateIn,
} from "../lib/types";
import { formatMoney, parseMoney } from "../lib/types";
import { tooltipStyles, useChartColors } from "../lib/chartTheme";
import {
  AccentPanel,
  Button,
  Callout,
  ErrorState,
  Field,
  Input,
  LoadingState,
  Page,
  PageHeader,
  Panel,
  SectionLabel,
  Select,
  Table,
  Tag,
  Td,
  Th,
  Tr,
} from "../components/ui";

const OBJECTIVES: { value: Objective; label: string; answer: string }[] = [
  { value: "min_expected_cost", label: "Lowest average cost", answer: "Cheapest path" },
  {
    value: "min_p90_cost",
    label: "Lowest cost when luck is bad (P90)",
    answer: "Safest path",
  },
  {
    value: "max_completion_under_budget",
    label: "Best chance to finish within a budget",
    answer: "Best chance within budget",
  },
  {
    value: "min_cost_for_target_completion",
    label: "Pull most of it from packs, as cheaply as possible",
    answer: "Cheapest way to pull it",
  },
];

/** Cost assumptions behind every total, as typed. Empty means "not set". */
const DEFAULT_COSTS = {
  liquidationRate: "0.7",
  resaleFloor: "2",
  shippingPerOrder: "1.29",
  cardsPerOrder: "12",
  salesTaxPercent: "0",
  bulkLotPrice: "",
};

function toNumber(text: string): number | undefined {
  const n = Number(text);
  return text.trim() === "" || !Number.isFinite(n) ? undefined : n;
}

function strategyLabel(
  strategy: RankedStrategyOut["strategy"],
  products: SealedProductOut[],
): string {
  const entries = Object.entries(strategy.units);
  if (entries.length === 0) return "Singles only";
  return entries
    .map(([id, qty]) => {
      const name = products.find((p) => p.id === Number(id))?.name ?? `product ${id}`;
      return `${qty}x ${name}`;
    })
    .join(" + ");
}

export default function GoalSimulatePage() {
  const { goalId } = useParams<{ goalId: string }>();
  const id = goalId ? Number(goalId) : undefined;
  const { data: goal, isLoading: goalLoading } = useGoalDetail(id);
  const { data: sets } = useSets();
  const ptcgSetId = useMemo(
    () => sets?.find((s) => s.id === goal?.set_id)?.ptcg_set_id,
    [sets, goal],
  );
  const { data: sealedProducts, isLoading: productsLoading } = useSealedProducts(ptcgSetId);
  const runSimulation = useRunSimulation(id);
  const runSensitivity = useRunSensitivity(id);

  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());
  const [objective, setObjective] = useState<Objective>("min_expected_cost");
  const [budget, setBudget] = useState("");
  const [targetPercent, setTargetPercent] = useState("80");
  const [costs, setCosts] = useState(DEFAULT_COSTS);

  const needsBudget = objective === "max_completion_under_budget" && !(Number(budget) > 0);

  function costField(key: keyof typeof DEFAULT_COSTS) {
    return {
      type: "number",
      min: "0",
      value: costs[key],
      onChange: (e: React.ChangeEvent<HTMLInputElement>) =>
        setCosts((prev) => ({ ...prev, [key]: e.target.value })),
    };
  }

  function costParams() {
    const tax = toNumber(costs.salesTaxPercent);
    return {
      liquidation_rate: toNumber(costs.liquidationRate),
      resale_floor: toNumber(costs.resaleFloor),
      shipping_per_order: toNumber(costs.shippingPerOrder),
      cards_per_order: toNumber(costs.cardsPerOrder),
      sales_tax_rate: tax === undefined ? undefined : tax / 100,
      bulk_lot_price: toNumber(costs.bulkLotPrice),
    };
  }

  function toggle(productId: number) {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(productId)) next.delete(productId);
      else next.add(productId);
      return next;
    });
  }

  function runOptimizer() {
    const body: SimulateIn = {
      objective,
      budget: toNumber(budget),
      target_completion: (toNumber(targetPercent) ?? 80) / 100,
      ...costParams(),
      sealed_product_ids: selectedIds.size > 0 ? Array.from(selectedIds) : undefined,
    };
    runSimulation.mutate(body, { onSuccess: () => runSensitivity.reset() });
  }

  function checkSensitivity(best: RankedStrategyOut) {
    const unitsAsNumbers: Record<number, number> = {};
    for (const [pid, qty] of Object.entries(best.strategy.units)) {
      unitsAsNumbers[Number(pid)] = qty;
    }
    runSensitivity.mutate({
      sealed_product_ids: unitsAsNumbers,
      ...costParams(),
    });
  }

  if (goalLoading) return <LoadingState />;
  if (!goal) return <ErrorState message="Goal not found." />;

  const response = runSimulation.data;
  const baseline = response?.ranked.find((r) => Object.keys(r.strategy.units).length === 0);
  const best = response?.ranked[0];
  // Singles cost what they cost, so the charts are about the best strategy that opens something:
  // how much luck is in it, and how wrong an estimate must be before it changes the answer.
  const sealed = response?.ranked.find((r) => Object.keys(r.strategy.units).length > 0);
  const products = sealedProducts ?? [];
  const showsBudget = response?.ranked.some((r) => r.p_within_budget !== null) ?? false;

  return (
    <Page>
      <PageHeader
        title="Completion solver"
        subtitle={`${goal.cost.n_cards} cards left · ${goal.name}`}
        back={{ to: `/goals/${goal.id}`, label: goal.name }}
      />

      <div className="grid gap-4 lg:grid-cols-12">
        {/* ------------------------------------------------ sealed product picker */}
        <Panel className="flex flex-col p-4 lg:col-span-7">
          <SectionLabel className="mb-3">Sealed products to consider</SectionLabel>
          {productsLoading ? (
            <p className="text-[12.5px] text-ink-3">Loading sealed products...</p>
          ) : products.length === 0 ? (
            <p className="text-[12.5px] text-ink-3">No sealed products found for this set.</p>
          ) : (
            <div className="max-h-72 space-y-0.5 overflow-y-auto rounded-lg border border-line p-1">
              {products.map((p) => {
                const unpriced = parseMoney(p.market_price) === null;
                const disabled = !p.has_pull_rate_profile || unpriced;
                return (
                  <label
                    key={p.id}
                    className={`flex items-center justify-between gap-3 rounded-lg px-2.5 py-2 text-[13px] transition-colors ${
                      disabled ? "opacity-45" : "cursor-pointer hover:bg-inset"
                    }`}
                  >
                    <span className="flex min-w-0 items-center gap-2.5">
                      <input
                        type="checkbox"
                        disabled={disabled}
                        checked={selectedIds.has(p.id)}
                        onChange={() => toggle(p.id)}
                        className="h-3.5 w-3.5 flex-none accent-[var(--accent)]"
                      />
                      <span className="truncate text-ink-2">{p.name}</span>
                      {disabled && (
                        <Tag>
                          {p.packs_per_unit === null
                            ? "NO PACK COUNT"
                            : p.has_pull_rate_profile
                              ? "NO PRICE"
                              : "NO PULL RATES"}
                        </Tag>
                      )}
                    </span>
                    <span className="flex-none font-mono text-[12px] text-ink-3">
                      {formatMoney(p.market_price)}
                    </span>
                  </label>
                );
              })}
            </div>
          )}
          <p className="mt-3 text-[11.5px] leading-[1.55] text-ink-4">
            Leave everything unchecked to consider every simulatable product for this set.
          </p>
        </Panel>

        {/* ---------------------------------------------------------- constraints */}
        <Panel className="flex flex-col gap-3.5 p-4 lg:col-span-5">
          <SectionLabel>Constraints</SectionLabel>
          <Field label="Objective">
            <Select
              value={objective}
              onChange={(e) => setObjective(e.target.value as Objective)}
            >
              {OBJECTIVES.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </Select>
          </Field>
          {objective === "max_completion_under_budget" && (
            <Field label="Budget ($)">
              <Input
                type="number"
                min="1"
                step="10"
                value={budget}
                onChange={(e) => setBudget(e.target.value)}
                placeholder="Everything included"
              />
            </Field>
          )}
          {objective === "min_cost_for_target_completion" && (
            <Field
              label="Share of the missing cards to pull (%)"
              hint="Reached at least 9 times out of 10. The rest is bought as singles."
            >
              <Input
                type="number"
                min="1"
                max="100"
                step="5"
                value={targetPercent}
                onChange={(e) => setTargetPercent(e.target.value)}
              />
            </Field>
          )}
          <div className="grid grid-cols-2 gap-3">
            <Field label="Resale, share of price">
              <Input step="0.05" max="1" {...costField("liquidationRate")} />
            </Field>
            <Field label="Resale floor ($)">
              <Input step="0.5" {...costField("resaleFloor")} />
            </Field>
          </div>
          <details className="group">
            <summary className="cursor-pointer text-[12px] font-medium text-ink-3 hover:text-ink">
              Shipping, tax and bulk lots
            </summary>
            <div className="mt-3 grid grid-cols-2 gap-3">
              <Field label="Shipping per order ($)">
                <Input step="0.1" {...costField("shippingPerOrder")} />
              </Field>
              <Field label="Cards per order">
                <Input step="1" {...costField("cardsPerOrder")} min="1" />
              </Field>
              <Field label="Sales tax (%)">
                <Input step="0.25" {...costField("salesTaxPercent")} />
              </Field>
              <Field label="Bulk lot price ($)" hint="One lot of every card at $0.35 or less.">
                <Input step="1" {...costField("bulkLotPrice")} placeholder="Not used" />
              </Field>
            </div>
          </details>
          <Button
            onClick={runOptimizer}
            disabled={runSimulation.isPending || needsBudget}
            className="mt-1 w-full"
          >
            {runSimulation.isPending ? "Solving..." : "Solve"}
          </Button>
          <p className="text-[10.5px] leading-[1.5] text-ink-4">
            Pull rates are community estimates, not published odds — read every number below as an
            estimate with a confidence interval.
          </p>
        </Panel>
      </div>

      {runSimulation.isError && (
        <Callout tone="danger" className="mt-4">
          {(runSimulation.error as Error).message}
        </Callout>
      )}

      {response && (
        <div className="mt-8 flex flex-col gap-4">
          {response.unsimulatable.length > 0 && (
            <Callout>
              Not simulatable:{" "}
              {response.unsimulatable.map((u) => `${u.name} (${u.reason})`).join(", ")}
            </Callout>
          )}
          {Number(response.uncovered_needed_price_sum) > 0 && (
            <Callout>
              {formatMoney(response.uncovered_needed_price_sum)} of every total below is cards that
              packs can&rsquo;t contain under these pull rates, such as promos. They are always
              bought as singles.
            </Callout>
          )}
          {response.unpriced_needed_count > 0 && (
            <Callout>
              {response.unpriced_needed_count} needed{" "}
              {response.unpriced_needed_count === 1 ? "card has" : "cards have"} no price and{" "}
              {response.unpriced_needed_count === 1 ? "is" : "are"} not in any total below.
            </Callout>
          )}

          {best && (
            <CheapestPath
              title={OBJECTIVES.find((o) => o.value === response.objective)?.answer ?? "Best path"}
              best={best}
              baseline={baseline}
              runnerUp={sealed}
              products={products}
              nTrials={best.result.n_trials}
            />
          )}

          <div>
            <h2 className="mb-3 text-[14px] font-semibold text-ink">
              Ranked strategies{" "}
              <span className="font-normal text-ink-3">
                · best {response.ranked.length} of {response.n_evaluated} compared
              </span>
            </h2>
            <Table
              head={
                <>
                  <Th>Strategy</Th>
                  <Th className="text-right">Mean cost</Th>
                  <Th className="text-right">P90 cost</Th>
                  {showsBudget && <Th className="text-right">Within budget</Th>}
                  <Th className="text-right">Cards left to buy</Th>
                  <Th className="text-right">vs. singles</Th>
                </>
              }
            >
              {response.ranked.map((item) => {
                const delta =
                  baseline && item !== baseline ? item.result.mean - baseline.result.mean : null;
                return (
                  <Tr key={item.simulation_run_id} highlight={item === best}>
                    <Td className="font-medium text-ink">
                      {strategyLabel(item.strategy, products)}
                    </Td>
                    <Td className="text-right font-mono text-[12px] font-medium text-ink">
                      ${item.result.mean.toFixed(2)}
                    </Td>
                    <Td className="text-right font-mono text-[12px]">
                      ${item.result.p90.toFixed(2)}
                    </Td>
                    {showsBudget && (
                      <Td className="text-right font-mono text-[12px]">
                        {((item.p_within_budget ?? 0) * 100).toFixed(0)}%
                      </Td>
                    )}
                    <Td className="text-right font-mono text-[12px]">
                      {item.result.expected_cards_remaining.toFixed(0)}
                    </Td>
                    <Td
                      className={`text-right font-mono text-[12px] ${
                        delta !== null && delta < 0 ? "text-accent-text" : "text-ink-3"
                      }`}
                    >
                      {delta === null ? "—" : `${delta >= 0 ? "+" : ""}${delta.toFixed(2)}`}
                    </Td>
                  </Tr>
                );
              })}
            </Table>
          </div>

          {sealed && (
            <Panel className="p-4">
              <SectionLabel className="mb-4">
                Cost distribution · {strategyLabel(sealed.strategy, products)}
              </SectionLabel>
              <CostHistogram result={sealed.result} />
            </Panel>
          )}

          {sealed && (
            <Panel className="p-4">
              <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
                <SectionLabel>
                  Sensitivity · {strategyLabel(sealed.strategy, products)} vs. singles
                </SectionLabel>
                <Button
                  variant="secondary"
                  onClick={() => checkSensitivity(sealed)}
                  disabled={runSensitivity.isPending}
                  className="px-3 py-1.5 text-[12px]"
                >
                  {runSensitivity.isPending ? "Checking..." : "Check sensitivity"}
                </Button>
              </div>
              {runSensitivity.isError && (
                <Callout tone="danger">{(runSensitivity.error as Error).message}</Callout>
              )}
              {runSensitivity.data && <SensitivityPanel sensitivity={runSensitivity.data} />}
              {!runSensitivity.data && !runSensitivity.isPending && !runSensitivity.isError && (
                <p className="text-[12.5px] leading-[1.6] text-ink-3">
                  Perturbs pull rates, liquidation rate, sealed price, and price basis by plausible
                  amounts to check whether this recommendation still holds.
                </p>
              )}
            </Panel>
          )}
        </div>
      )}
    </Page>
  );
}

/** The mockup's "cheapest path" hero: one big mono number, the singles baseline it beats, and
 *  the sealed units that make it up. */
function CheapestPath({
  title,
  best,
  baseline,
  runnerUp,
  products,
  nTrials,
}: {
  title: string;
  best: RankedStrategyOut;
  baseline?: RankedStrategyOut;
  /** The best strategy that opens anything, to compare against when singles win. */
  runnerUp?: RankedStrategyOut;
  products: SealedProductOut[];
  nTrials: number;
}) {
  const units = Object.entries(best.strategy.units);
  const saving = baseline ? baseline.result.mean - best.result.mean : null;

  return (
    <AccentPanel className="flex flex-col gap-4 p-5">
      <div className="flex flex-col gap-1">
        <SectionLabel className="text-accent-text">{title}</SectionLabel>
        <span className="font-mono text-[30px] font-bold leading-none tracking-[-1px] text-ink">
          ${best.result.mean.toFixed(2)}
        </span>
        {units.length === 0 && (
          <span className="text-[12.5px] text-ink-2">
            Buy singles.
            {runnerUp &&
              ` The best sealed option, ${strategyLabel(runnerUp.strategy, products)}, averages $${(
                runnerUp.result.mean - best.result.mean
              ).toFixed(2)} more.`}
          </span>
        )}
        {baseline && units.length > 0 && (
          <span className="text-[11.5px] text-ink-3">
            vs ${baseline.result.mean.toFixed(2)} buying every card as a single
            {saving !== null && saving > 0 ? ` · saves $${saving.toFixed(2)}` : ""}
          </span>
        )}
      </div>

      <div className="grid grid-cols-3 gap-3 border-t border-accent-line pt-3.5">
        <HeroStat label="P50" value={`$${best.result.p50.toFixed(0)}`} />
        <HeroStat label="P90" value={`$${best.result.p90.toFixed(0)}`} />
        <HeroStat
          label="Cards left to buy"
          value={best.result.expected_cards_remaining.toFixed(0)}
        />
      </div>

      {units.length > 0 && (
        <div className="flex flex-col gap-2 border-t border-accent-line pt-3.5">
          {units.map(([pid, qty]) => {
            const product = products.find((p) => p.id === Number(pid));
            const unitPrice = parseMoney(product?.market_price ?? null);
            return (
              <div key={pid} className="flex items-center gap-2.5">
                <span aria-hidden="true" className="h-6 w-[3px] flex-none rounded-sm bg-warn" />
                <div className="flex min-w-0 flex-1 flex-col">
                  <span className="truncate text-[12.5px] font-medium text-ink">
                    {product?.name ?? `Product ${pid}`} &times;{qty}
                  </span>
                  {product?.packs_per_unit && (
                    <span className="text-[11px] text-ink-3">
                      {product.packs_per_unit * qty} packs
                    </span>
                  )}
                </div>
                <span className="flex-none font-mono text-[12.5px] text-ink">
                  {unitPrice === null ? "—" : `$${(unitPrice * qty).toFixed(2)}`}
                </span>
              </div>
            );
          })}
        </div>
      )}

      <p className="font-mono text-[10.5px] leading-[1.5] text-ink-4">
        {nTrials.toLocaleString()} pull simulations · prices from last sync · pull rates are
        estimates
      </p>
    </AccentPanel>
  );
}

function HeroStat({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex flex-col gap-1">
      <span className="font-mono text-[10px] font-medium uppercase tracking-[0.08em] text-ink-3">
        {label}
      </span>
      <span className="font-mono text-[16px] font-bold text-ink">{value}</span>
    </div>
  );
}

function SensitivityPanel({ sensitivity }: { sensitivity: SensitivityOut }) {
  const c = useChartColors();
  const t = tooltipStyles(c);
  const data = sensitivity.factors.map((f) => ({
    name: f.name,
    base: Math.min(f.low_cost, f.high_cost),
    range: Math.abs(f.high_cost - f.low_cost),
    low: f.low_cost,
    high: f.high_cost,
  }));

  return (
    <div>
      {!sensitivity.robust && (
        <Callout className="mb-4">
          This recommendation is not robust: at least one plausible pull-rate or pricing
          perturbation flips which of these two options is actually cheaper.
        </Callout>
      )}
      <div className="h-64">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data} layout="vertical" margin={{ left: 8, right: 16 }}>
            <CartesianGrid strokeDasharray="3 3" stroke={c.grid} horizontal={false} />
            <XAxis
              type="number"
              tick={{ fontSize: 11, fill: c.axis }}
              stroke={c.grid}
              tickLine={false}
              tickFormatter={(v: number) => `$${v.toFixed(0)}`}
            />
            <YAxis
              type="category"
              dataKey="name"
              tick={{ fontSize: 11, fill: c.axis }}
              stroke={c.grid}
              tickLine={false}
              width={170}
            />
            <Tooltip
              formatter={(
                _value: number,
                _key: string,
                item: { payload?: { low: number; high: number } },
              ) => {
                const p = item.payload;
                return p ? [`$${p.low.toFixed(2)} - $${p.high.toFixed(2)}`, "Range"] : ["", ""];
              }}
              contentStyle={t.contentStyle}
              labelStyle={t.labelStyle}
              itemStyle={t.itemStyle}
              cursor={t.cursor}
            />
            <ReferenceLine x={sensitivity.strategy_mean} stroke={c.reference} strokeDasharray="4 4" />
            <Bar dataKey="base" stackId="a" fill="transparent" />
            <Bar dataKey="range" stackId="a" fill={c.warn} radius={2} />
          </BarChart>
        </ResponsiveContainer>
      </div>
      <p className="mt-2.5 text-[11px] text-ink-4">
        Dashed line: this strategy&rsquo;s mean cost (${sensitivity.strategy_mean.toFixed(2)}). Bars
        show the cost range under each perturbation.
      </p>
    </div>
  );
}

function CostHistogram({ result }: { result: RankedStrategyOut["result"] }) {
  const c = useChartColors();
  const t = tooltipStyles(c);
  const { histogram_counts, histogram_edges } = result;
  const data = histogram_counts.map((count, i) => ({
    bucket: `$${histogram_edges[i].toFixed(0)}`,
    count,
  }));

  return (
    <div className="h-56">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
          <CartesianGrid strokeDasharray="3 3" stroke={c.grid} vertical={false} />
          <XAxis
            dataKey="bucket"
            tick={{ fontSize: 10, fill: c.axis }}
            stroke={c.grid}
            tickLine={false}
            interval={Math.ceil(data.length / 8)}
          />
          <YAxis
            tick={{ fontSize: 11, fill: c.axis }}
            stroke={c.grid}
            tickLine={false}
            width={48}
          />
          <Tooltip
            formatter={(v: number) => [`${v} trials`, "Count"]}
            contentStyle={t.contentStyle}
            labelStyle={t.labelStyle}
            itemStyle={t.itemStyle}
            cursor={t.cursor}
          />
          <Bar dataKey="count" fill={c.accent} radius={[2, 2, 0, 0]} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
