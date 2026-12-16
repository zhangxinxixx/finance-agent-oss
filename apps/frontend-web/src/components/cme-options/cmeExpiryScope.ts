import type {
  CMEOptionsDecisionResponse,
  CMEOptionsObservedOpenInterestItem,
  CMEOptionsResponse,
} from "../../types/cme-options";

const EXPIRY_MONTH_ORDER: Record<string, number> = {
  JAN: 1,
  FEB: 2,
  MAR: 3,
  APR: 4,
  MAY: 5,
  JUN: 6,
  JUL: 7,
  AUG: 8,
  SEP: 9,
  OCT: 10,
  NOV: 11,
  DEC: 12,
};

const DEFAULT_MAX_ACTIVE_EXPIRIES = 3;
const ACTIVE_OI_SHARE_THRESHOLD = 0.1;

export function normalizeExpiryCode(code: string | null | undefined): string {
  if (!code) return "";
  const trimmed = code.trim().toUpperCase();
  if (!trimmed || trimmed === "—" || trimmed === "UNAVAILABLE") return "";
  return trimmed;
}

export function expirySortKey(code: string): number {
  const m = code.trim().toUpperCase().match(/^(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)(\d{2})$/);
  if (!m) return 999999;
  return (2000 + Number(m[2])) * 100 + (EXPIRY_MONTH_ORDER[m[1]] ?? 99);
}

export function compareExpiries(a: string, b: string): number {
  return expirySortKey(a) - expirySortKey(b) || a.localeCompare(b);
}

export interface AggregatedObservedExpiry {
  expiry: string;
  putOi: number | null;
  callOi: number | null;
  totalOi: number | null;
  putContracts: number | null;
  callContracts: number | null;
  totalContracts: number | null;
}

function addNullable(prev: number | null, next: number | null): number | null {
  if (typeof next !== "number" || !Number.isFinite(next)) return prev;
  return (prev ?? 0) + next;
}

export function aggregateObservedOpenInterest(
  rows: readonly CMEOptionsObservedOpenInterestItem[] | null | undefined,
): AggregatedObservedExpiry[] {
  if (!Array.isArray(rows) || rows.length === 0) return [];
  const byExpiry = new Map<string, AggregatedObservedExpiry>();

  for (const row of rows) {
    const expiry = normalizeExpiryCode(row.expiry);
    if (!expiry) continue;
    const prev = byExpiry.get(expiry) ?? {
      expiry,
      putOi: null,
      callOi: null,
      totalOi: null,
      putContracts: null,
      callContracts: null,
      totalContracts: null,
    };
    const sideUpper = String(row.side ?? "").trim().toUpperCase();
    const isPut = sideUpper.includes("PUT") || sideUpper === "P";
    const isCall = sideUpper.includes("CALL") || sideUpper === "C";

    if (isPut) {
      prev.putOi = addNullable(prev.putOi, row.open_interest);
      prev.putContracts = addNullable(prev.putContracts, row.contracts);
    } else if (isCall) {
      prev.callOi = addNullable(prev.callOi, row.open_interest);
      prev.callContracts = addNullable(prev.callContracts, row.contracts);
    }
    prev.totalOi = addNullable(prev.totalOi, row.open_interest);
    prev.totalContracts = addNullable(prev.totalContracts, row.contracts);
    byExpiry.set(expiry, prev);
  }

  return [...byExpiry.values()].sort((a, b) => compareExpiries(a.expiry, b.expiry));
}

export function sumObservedOpenInterest(
  rows: readonly AggregatedObservedExpiry[],
  targetExpiries?: readonly string[],
): {
  putOi: number | null;
  callOi: number | null;
  totalOi: number | null;
  totalContracts: number | null;
  expiryCount: number;
} {
  const filterSet = targetExpiries && targetExpiries.length > 0
    ? new Set(targetExpiries.map(normalizeExpiryCode).filter(Boolean))
    : null;
  const scoped = filterSet ? rows.filter((row) => filterSet.has(row.expiry)) : rows;

  let putOi: number | null = null;
  let callOi: number | null = null;
  let totalOi: number | null = null;
  let totalContracts: number | null = null;

  for (const row of scoped) {
    putOi = addNullable(putOi, row.putOi);
    callOi = addNullable(callOi, row.callOi);
    totalOi = addNullable(totalOi, row.totalOi);
    totalContracts = addNullable(totalContracts, row.totalContracts);
  }

  return {
    putOi,
    callOi,
    totalOi,
    totalContracts,
    expiryCount: scoped.length,
  };
}

export interface CMEActiveExpiryScope {
  activeExpiries: string[];
  allExpiries: string[];
  hiddenExpiries: string[];
  hiddenCount: number;
  totalCount: number;
  fromBackend: boolean;
  oiByExpiry: Map<string, number>;
}

export interface ResolveCMEActiveExpiryOptions {
  candidateExpiries?: readonly string[];
  maxActive?: number;
}

export function dedupeSortedExpiries(items: Iterable<string>): string[] {
  const set = new Set<string>();
  for (const item of items) {
    const normalized = normalizeExpiryCode(item);
    if (normalized) set.add(normalized);
  }
  return [...set].sort(compareExpiries);
}

/**
 * Resolve the focused active expiries (2–3 front/high-OI months, max 3) consistently across
 * CME options tabs, honoring backend `active_expiries` / `expiry_selection` when present and
 * falling back to nearest-two + >=10% OI share (capped at 3) on older responses.
 */
export function resolveCMEActiveExpiryScope(
  snapshot: CMEOptionsResponse,
  decision: CMEOptionsDecisionResponse | null = null,
  options: ResolveCMEActiveExpiryOptions = {},
): CMEActiveExpiryScope {
  const maxActive = Math.max(1, Math.min(3, options.maxActive ?? DEFAULT_MAX_ACTIVE_EXPIRIES));
  const hasCustomCandidates = Array.isArray(options.candidateExpiries);

  const observedAgg = aggregateObservedOpenInterest(
    (snapshot.observed_open_interest?.length ?? 0) > 0
      ? snapshot.observed_open_interest
      : snapshot.active_observed_open_interest,
  );

  const oiByExpiry = new Map<string, number>();
  for (const item of decision?.oi_by_expiry ?? []) {
    const exp = normalizeExpiryCode(item.expiry);
    if (exp && typeof item.total?.current === "number" && Number.isFinite(item.total.current)) {
      oiByExpiry.set(exp, item.total.current);
    }
  }
  for (const row of observedAgg) {
    if (!oiByExpiry.has(row.expiry) && row.totalOi !== null && Number.isFinite(row.totalOi)) {
      oiByExpiry.set(row.expiry, row.totalOi);
    }
  }

  const allExpiries = hasCustomCandidates
    ? dedupeSortedExpiries(options.candidateExpiries ?? [])
    : dedupeSortedExpiries([
        ...(snapshot.data_source?.expiries ?? []),
        ...(decision?.oi_by_expiry ?? []).map((item) => item.expiry),
        ...(snapshot.observed_open_interest ?? []).map((row) => row.expiry),
        ...(snapshot.active_observed_open_interest ?? []).map((row) => row.expiry),
        ...(snapshot.active_expiries ?? []),
        ...(snapshot.expiry_selection?.selected_expiries ?? []),
        ...Object.keys(snapshot.gex?.by_expiry ?? {}),
      ]);

  const rawBackendActive = (snapshot.active_expiries?.length ?? 0) > 0
    ? snapshot.active_expiries!
    : (snapshot.expiry_selection?.selected_expiries?.length ?? 0) > 0
      ? snapshot.expiry_selection!.selected_expiries
      : [];
  const backendActive = dedupeSortedExpiries(rawBackendActive).slice(0, maxActive);

  let activeExpiries: string[] = [];
  let fromBackend = false;

  if (backendActive.length > 0) {
    if (hasCustomCandidates) {
      const candidateSet = new Set(allExpiries);
      const intersected = backendActive.filter((exp) => candidateSet.has(exp));
      if (intersected.length > 0) {
        activeExpiries = intersected;
        fromBackend = true;
      }
    } else {
      activeExpiries = backendActive;
      fromBackend = true;
    }
  }

  if (activeExpiries.length === 0 && allExpiries.length > 0) {
    if (allExpiries.length <= 2) {
      activeExpiries = [...allExpiries];
    } else {
      const positiveExpiries = allExpiries.filter((exp) => (oiByExpiry.get(exp) ?? 0) > 0);
      if (positiveExpiries.length === 0) {
        activeExpiries = allExpiries.slice(0, maxActive);
      } else if (positiveExpiries.length <= 2) {
        activeExpiries = positiveExpiries.slice(0, maxActive);
      } else {
        // Align with backend select_nearest_two_expiries + >=10% OI rule, capped at maxActive (3)
        const selected = positiveExpiries.slice(0, Math.min(2, maxActive));
        const selectedSet = new Set(selected);
        const totalOi = positiveExpiries.reduce((acc, exp) => acc + (oiByExpiry.get(exp) ?? 0), 0);

        if (totalOi > 0 && selected.length < maxActive) {
          const highOiExtra = positiveExpiries
            .filter((exp) => !selectedSet.has(exp) && (oiByExpiry.get(exp) ?? 0) / totalOi >= ACTIVE_OI_SHARE_THRESHOLD)
            .sort((a, b) => (oiByExpiry.get(b) ?? 0) - (oiByExpiry.get(a) ?? 0) || compareExpiries(a, b));
          for (const exp of highOiExtra) {
            if (selected.length >= maxActive) break;
            selected.push(exp);
            selectedSet.add(exp);
          }
        }
        activeExpiries = selected.sort(compareExpiries);
      }
    }
  }

  const activeSet = new Set(activeExpiries);
  const hiddenExpiries = allExpiries.filter((exp) => !activeSet.has(exp));

  const backendAllCount = !hasCustomCandidates && typeof snapshot.expiry_selection?.all_expiry_count === "number"
    ? snapshot.expiry_selection.all_expiry_count
    : 0;
  const backendHiddenCount = !hasCustomCandidates && typeof snapshot.expiry_selection?.hidden_expiry_count === "number"
    ? snapshot.expiry_selection.hidden_expiry_count
    : 0;

  const totalCount = Math.max(allExpiries.length, backendAllCount);
  const hiddenCount = Math.max(hiddenExpiries.length, backendHiddenCount, Math.max(0, totalCount - activeExpiries.length));

  return {
    activeExpiries,
    allExpiries,
    hiddenExpiries,
    hiddenCount,
    totalCount,
    fromBackend,
    oiByExpiry,
  };
}
