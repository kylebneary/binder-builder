import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";
import { api } from "./api";
import type {
  AutoLayoutIn,
  AutoLayoutOut,
  BinderIn,
  BinderLayoutOut,
  BinderOut,
  CardFacetsOut,
  CardSearchIn,
  CardSearchOut,
  GoalItemsEditIn,
  GoalItemsEditOut,
  GoalDetailOut,
  GoalIn,
  GoalOut,
  HoldingGroupKey,
  HoldingOut,
  MichiLayoutIn,
  MichiLayoutOut,
  PlacementBatchIn,
  PlacementOut,
  PortfolioSummaryOut,
  PortfolioValuePointOut,
  SealedProductOut,
  MassEntryBatchOut,
  InsertAssetOut,
  SensitivityIn,
  SensitivityOut,
  SetDetailOut,
  SetOut,
  SimulateIn,
  SimulateResponseOut,
} from "./types";

export function useSets() {
  return useQuery({
    queryKey: ["sets"],
    queryFn: () => api<SetOut[]>("/sets"),
  });
}

export function useSetDetail(ptcgSetId: string | undefined) {
  return useQuery({
    queryKey: ["sets", ptcgSetId],
    queryFn: () => api<SetDetailOut>(`/sets/${ptcgSetId}`),
    enabled: !!ptcgSetId,
  });
}

export function usePortfolio() {
  return useQuery({
    queryKey: ["portfolio"],
    queryFn: () => api<PortfolioSummaryOut>("/collection/portfolio"),
  });
}

export function usePortfolioHistory() {
  return useQuery({
    queryKey: ["portfolio", "history"],
    queryFn: () => api<PortfolioValuePointOut[]>("/collection/portfolio/history"),
  });
}

/** Everything that shows what is owned or what it is worth. Call after the collection changes. */
export function refreshOwned(queryClient: QueryClient) {
  for (const key of [
    "sets",
    "portfolio",
    "collection",
    "goals",
    "cards",
    "binders",
    "mass-entry",
  ]) {
    // The filter lists come from the catalogue, not the collection, and are slow to rebuild.
    void queryClient.invalidateQueries({
      queryKey: [key],
      predicate: (query) => query.queryKey[1] !== "facets",
    });
  }
}

/** Set how many copies of a printing are owned in total. What is recorded about them is kept. */
export function useSetOwnedQuantity() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ variantId, quantity }: { variantId: number; quantity: number }) =>
      api<{ quantity: number }>(`/collection/variants/${variantId}/quantity`, {
        method: "PUT",
        body: JSON.stringify({ quantity }),
      }),
    onSuccess: () => refreshOwned(queryClient),
  });
}

export function useDeleteHolding() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (itemId: number) => api<void>(`/collection/items/${itemId}`, { method: "DELETE" }),
    onSuccess: () => refreshOwned(queryClient),
  });
}

export function useGoals(enabled = true) {
  return useQuery({
    queryKey: ["goals"],
    queryFn: () => api<GoalOut[]>("/goals"),
    enabled,
  });
}

export function useGoalDetail(goalId: number | undefined) {
  return useQuery({
    queryKey: ["goals", goalId],
    queryFn: () => api<GoalDetailOut>(`/goals/${goalId}`),
    enabled: goalId !== undefined,
  });
}

export function useCreateGoal() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: GoalIn) =>
      api<GoalOut>("/goals", { method: "POST", body: JSON.stringify(body) }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["goals"] });
    },
  });
}

export function useDeleteGoal() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (goalId: number) => api<void>(`/goals/${goalId}`, { method: "DELETE" }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["goals"] });
    },
  });
}

/** Goal edits change the goal's item list (and, for the set it infers, its simulatability), so
 * every goal query is invalidated rather than picking out the one detail. */
export function useEditGoalItems(goalId: number | undefined) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: GoalItemsEditIn) =>
      api<GoalItemsEditOut>(`/goals/${goalId}/items`, {
        method: "POST",
        body: JSON.stringify(body),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["goals"] });
      void queryClient.invalidateQueries({ queryKey: ["cards", "search"] });
    },
  });
}

export function useConvertGoalToCustom() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (goalId: number) =>
      api<GoalOut>(`/goals/${goalId}/convert-to-custom`, { method: "POST" }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["goals"] });
    },
  });
}

export function useResyncGoal() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (goalId: number) => api<GoalOut>(`/goals/${goalId}/resync`, { method: "POST" }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["goals"] });
    },
  });
}

/* ------------------------------------------------------------- card search */

/** A read despite being a POST -- the filter body is too list-heavy for a query string. Keyed
 * on the whole body, and `keepPreviousData` keeps the grid on screen while the next page or
 * filter loads instead of flashing empty. */
export function useCardSearch(body: CardSearchIn, enabled = true) {
  return useQuery({
    queryKey: ["cards", "search", body],
    queryFn: () =>
      api<CardSearchOut>("/cards/search", { method: "POST", body: JSON.stringify(body) }),
    placeholderData: keepPreviousData,
    enabled,
  });
}

/** Distinct filter values. Only changes on ingest, so it is fetched once per session. */
export function useCardFacets() {
  return useQuery({
    queryKey: ["cards", "facets"],
    queryFn: () => api<CardFacetsOut>("/cards/facets"),
    staleTime: Infinity,
  });
}

export function useSealedProducts(ptcgSetId: string | undefined) {
  return useQuery({
    queryKey: ["sets", ptcgSetId, "sealed-products"],
    queryFn: () => api<SealedProductOut[]>(`/sets/${ptcgSetId}/sealed-products`),
    enabled: !!ptcgSetId,
  });
}

/** A real compute call, not a cached read -- a mutation even though it doesn't change server
 * state, so each "Run optimizer" click is explicit and re-triggerable rather than memoized. */
export function useRunSimulation(goalId: number | undefined) {
  return useMutation({
    mutationFn: (body: SimulateIn) =>
      api<SimulateResponseOut>(`/goals/${goalId}/simulate`, {
        method: "POST",
        body: JSON.stringify(body),
      }),
  });
}

/** Fetched when the shopping list is opened; always fresh, since it depends on what is owned. */
export function useMassEntry(goalId: number | undefined, enabled: boolean) {
  return useQuery({
    queryKey: ["mass-entry", goalId],
    queryFn: () => api<MassEntryBatchOut[]>(`/goals/${goalId}/export/mass-entry`),
    enabled: enabled && goalId !== undefined,
    staleTime: 0,
    gcTime: 0,
  });
}

export function useRunSensitivity(goalId: number | undefined) {
  return useMutation({
    mutationFn: (body: SensitivityIn) =>
      api<SensitivityOut>(`/goals/${goalId}/sensitivity`, {
        method: "POST",
        body: JSON.stringify(body),
      }),
  });
}

/* ------------------------------------------------------------------- binder */

export function useBinders() {
  return useQuery({
    queryKey: ["binders"],
    queryFn: () => api<BinderOut[]>("/binders"),
  });
}

export function useBinderLayout(binderId: number | undefined) {
  return useQuery({
    queryKey: ["binders", binderId, "layout"],
    queryFn: () => api<BinderLayoutOut>(`/binders/${binderId}/layout`),
    enabled: binderId !== undefined && !Number.isNaN(binderId),
  });
}

export function useCreateBinder() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: BinderIn) =>
      api<BinderOut>("/binders", { method: "POST", body: JSON.stringify(body) }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["binders"] });
    },
  });
}

export function useDeleteBinder() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (binderId: number) => api<void>(`/binders/${binderId}`, { method: "DELETE" }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["binders"] });
    },
  });
}

/** Name, page count, notes. The grid can change too, if every placement still fits. */
export function useUpdateBinder(binderId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: BinderIn) =>
      api<BinderOut>(`/binders/${binderId}`, { method: "PATCH", body: JSON.stringify(body) }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["binders"] });
    },
  });
}

export function useInserts(enabled = true) {
  return useQuery({
    queryKey: ["inserts"],
    queryFn: () => api<InsertAssetOut[]>("/binders/inserts"),
    enabled,
  });
}

export function useUploadInsert() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (upload: { file: File; name: string; width: number; height: number }) => {
      const body = new FormData();
      body.append("file", upload.file);
      body.append("name", upload.name);
      body.append("width_pockets", String(upload.width));
      body.append("height_pockets", String(upload.height));
      return api<InsertAssetOut>("/binders/inserts", { method: "POST", body });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["inserts"] });
    },
  });
}

export function useDeleteInsert() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (insertId: number) =>
      api<void>(`/binders/inserts/${insertId}`, { method: "DELETE" }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["inserts"] });
    },
  });
}

/** One gesture, one request. The undo stack in BinderDesignerPage holds inverse batches and
 * replays them through this same mutation, so undo needs no special server support. */
export function useSetPlacements(binderId: number | undefined) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: PlacementBatchIn) =>
      api<PlacementOut[]>(`/binders/${binderId}/placements`, {
        method: "PUT",
        body: JSON.stringify(body),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["binders", binderId, "layout"] });
    },
  });
}

export function useAutoLayout(binderId: number | undefined) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: AutoLayoutIn) =>
      api<AutoLayoutOut>(`/binders/${binderId}/auto-layout`, {
        method: "POST",
        body: JSON.stringify(body),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["binders", binderId, "layout"] });
    },
  });
}

/** Michi auto-layout. Separate from useAutoLayout: different inputs, and a result carrying a
 * score breakdown the other modes have nothing to say about. */
export function useMichiLayout(binderId: number | undefined) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: MichiLayoutIn) =>
      api<MichiLayoutOut>(`/binders/${binderId}/michi-layout`, {
        method: "POST",
        body: JSON.stringify(body),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["binders", binderId, "layout"] });
    },
  });
}

/** The whole collection in one request. Sorting and filtering happen client-side -- see
 * services/portfolio.list_holdings for why the payload is returned whole.
 *
 * Grouping is *not* client-side: what counts as one holding decides what a row's quantity and
 * value mean, so the server does it and the client asks for the shape it wants. Changing the
 * keys refetches, which is why they are part of the query key. */
export function useHoldings(groupBy: HoldingGroupKey[]) {
  const key = [...groupBy].sort().join(",");
  return useQuery({
    queryKey: ["collection", "holdings", key],
    queryFn: () => api<HoldingOut[]>(`/collection/holdings?group_by=${encodeURIComponent(key)}`),
  });
}
