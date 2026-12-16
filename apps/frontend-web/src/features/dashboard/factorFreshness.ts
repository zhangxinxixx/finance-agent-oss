import type { GoldFact } from "@/types/gold-workspace";

export interface FactorFreshnessCensus {
  valued: number;
  fresh: number;
  stale: number;
  total: number;
}

/** A finite value is not freshness. Stale observations stay in the stale count. */
export function factorFreshnessCensus(factors: GoldFact[]): FactorFreshnessCensus {
  let valued = 0;
  let fresh = 0;
  let stale = 0;
  for (const fact of factors) {
    if (fact.value !== null && Number.isFinite(fact.value)) valued += 1;
    if (fact.status === "fresh" || fact.status === "recent") fresh += 1;
    else if (fact.status === "stale") stale += 1;
  }
  return { valued, fresh, stale, total: factors.length };
}
