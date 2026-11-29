"use client";

import { useState } from "react";
import { MODES, useThemeMode, type ThemeMode } from "@/lib/theme";

const NEXT: Record<ThemeMode, ThemeMode> = { system: "light", light: "dark", dark: "system" };
const LABEL = Object.fromEntries(MODES.map(mode => [mode.key, mode.label])) as Record<ThemeMode, string>;

function Icon({ mode }: { mode: ThemeMode }) {
  const common = { viewBox: "0 0 24 24", "aria-hidden": true, focusable: false, fill: "none", stroke: "currentColor",
    strokeWidth: 1.8, strokeLinecap: "round" as const, strokeLinejoin: "round" as const };
  if (mode === "light") return <svg {...common}><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></svg>;
  if (mode === "dark") return <svg {...common}><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z" /></svg>;
  return <svg {...common}><circle cx="12" cy="12" r="9" /><path d="M12 3v18" fill="currentColor" /><path d="M12 3a9 9 0 0 0 0 18z" fill="currentColor" /></svg>;
}

/** The only theme control: one button that cycles Match system, Light, Dark, and says what it switched to. */
export default function ThemeToggle() {
  const [mode, choose] = useThemeMode();
  const [said, setSaid] = useState("");
  const label = `Theme: ${LABEL[mode]}. Switch to ${LABEL[NEXT[mode]]}.`;
  return <>
    <button type="button" className="icon-button" aria-label={label} onClick={() => { setSaid(`Theme is now ${LABEL[NEXT[mode]]}.`); choose(NEXT[mode]); }}>
      <Icon mode={mode} /></button>
    <span className="sr-only" role="status">{said}</span>
  </>;
}
