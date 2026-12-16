import { useEffect, useMemo, useState } from "react";
import { compareExpiries, resolveCMEActiveExpiryScope } from "../components/cme-options/cmeExpiryScope";
import type { CMEOptionsDecisionResponse, CMEOptionsResponse } from "../types/cme-options";

export function useCMEModelExpiries(snapshot: CMEOptionsResponse, decision: CMEOptionsDecisionResponse | null) {
  const [showAllExpiries, setShowAllExpiries] = useState(false);

  useEffect(() => {
    setShowAllExpiries(false);
  }, [snapshot.trade_date]);

  const allByExpiry = useMemo(
    () =>
      Object.entries(snapshot.gex?.by_expiry ?? {}).sort(
        ([a], [b]) => compareExpiries(a, b),
      ),
    [snapshot.gex?.by_expiry],
  );
  const expiryScope = useMemo(
    () =>
      resolveCMEActiveExpiryScope(snapshot, decision, {
        candidateExpiries: allByExpiry.map(([exp]) => exp),
      }),
    [snapshot, decision, allByExpiry],
  );
  const activeSet = useMemo(() => new Set(expiryScope.activeExpiries), [expiryScope.activeExpiries]);
  const activeByExpiry = useMemo(() => {
    const matched = allByExpiry.filter(([exp]) => activeSet.has(exp));
    return matched.length > 0 ? matched : allByExpiry.slice(0, 3);
  }, [allByExpiry, activeSet]);
  const hiddenCount = Math.max(0, allByExpiry.length - activeByExpiry.length);

  return { allByExpiry, activeByExpiry, hiddenCount, showAllExpiries, setShowAllExpiries,
    byExpiry: showAllExpiries ? allByExpiry : activeByExpiry };
}
