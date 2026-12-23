"use client";

import { useEffect, useState } from "react";
import { listApplicationKeys } from "../../lib/api";
import type { ApplicationKeyInventory } from "../../lib/types";

/** Fetch only for an authenticated browser. A failed lookup is never presented as no access. */
export function useApplicationKeys(userId: string | undefined) {
  const [revision, setRevision] = useState(0);
  const [snapshot, setSnapshot] = useState<{
    owner: string; version: number; items?: ApplicationKeyInventory[];
  } | null>(null);
  useEffect(() => {
    if (!userId) return;
    let active = true;
    void listApplicationKeys().then(items => {
      if (active) setSnapshot({owner: userId, version: revision, items});
    }).catch(() => {
      if (active) setSnapshot({owner: userId, version: revision});
    });
    /** Recheck server-side grants after returning to a previously hidden tab. */
    function refresh() {
      if (document.visibilityState === "visible") setRevision(previous => previous + 1);
    }
    document.addEventListener("visibilitychange", refresh);
    return () => {
      active = false;
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [userId, revision]);

  const current = snapshot?.owner === userId && snapshot?.version === revision ? snapshot : null;
  return {
    loading: Boolean(userId && !current),
    failed: Boolean(current && !current.items),
    items: current?.items ?? [],
    refresh: () => setRevision(previous => previous + 1),
  };
}
