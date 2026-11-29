"use client";

import { useRef } from "react";
import { DEPTHS } from "@/lib/depth";
import type { Depth } from "@/types";

/** A radio group the keyboard can use: one Tab stop, arrow keys move between the options. */
export default function DepthControl({ value, onChange, disabled }: { value: Depth; onChange: (depth: Depth) => void; disabled: boolean }) {
  const buttons = useRef<(HTMLButtonElement | null)[]>([]);
  function move(from: number, step: number) {
    const next = (from + step + DEPTHS.length) % DEPTHS.length;
    onChange(DEPTHS[next].key);
    buttons.current[next]?.focus();
  }
  return <div className="depth" role="radiogroup" aria-label="How detailed the answer should be">
    {DEPTHS.map((option, at) => <button key={option.key} ref={element => { buttons.current[at] = element; }} type="button" role="radio"
      aria-checked={value === option.key} tabIndex={value === option.key ? 0 : -1} disabled={disabled}
      className={`depth__opt ${value === option.key ? "depth__opt--on" : ""}`} onClick={() => onChange(option.key)}
      onKeyDown={event => {
        if (event.key === "ArrowRight" || event.key === "ArrowDown") { event.preventDefault(); move(at, 1); }
        else if (event.key === "ArrowLeft" || event.key === "ArrowUp") { event.preventDefault(); move(at, -1); }
      }}>{option.label}</button>)}
  </div>;
}
