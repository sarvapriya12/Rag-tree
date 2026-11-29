"use client";

import { useEffect } from "react";

/** Sets document.title to "Part · Part · DevHive" for pages whose names come from the API. Parts that are still
 *  empty (a name that has not loaded yet) are left out. */
export function useDocumentTitle(parts: (string | null | undefined)[]): void {
  const title = [...parts.filter(Boolean), "DevHive"].join(" · ");
  useEffect(() => { document.title = title; }, [title]);
}
