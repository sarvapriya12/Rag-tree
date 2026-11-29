"use client";

import { useState } from "react";

/** A GitHub photo when there is one and it loads, else the first letter. Decorative: the name is always beside it. */
export default function Avatar({ name, url }: { name: string; url?: string | null }) {
  const [failed, setFailed] = useState(false);
  // eslint-disable-next-line @next/next/no-img-element
  if (url && !failed) return <img className="avatar avatar-small avatar--photo" src={url} alt="" width={28} height={28} loading="lazy" onError={() => setFailed(true)} />;
  return <span className="avatar avatar-small" aria-hidden="true">{name.slice(0, 1).toUpperCase()}</span>;
}
