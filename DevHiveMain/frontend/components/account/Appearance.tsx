"use client";

import { MODES, useThemeMode } from "@/lib/theme";

/** The same three choices as the Theme items in the avatar menu. Both read and write one stored value, so changing
 *  one changes the other at once. */
export default function Appearance() {
  const [mode, choose] = useThemeMode();
  return <section className="panel" aria-labelledby="appearance-title">
    <h2 id="appearance-title">Appearance</h2>
    <p className="muted">Match system follows your device and changes with it. Your choice is kept in this browser.</p>
    <fieldset className="appearance">
      <legend className="sr-only">Theme</legend>
      {MODES.map(option => <label key={option.key} className="appearance__option">
        <input type="radio" name="theme" value={option.key} checked={mode === option.key} onChange={() => choose(option.key)} />
        {option.label}
      </label>)}
    </fieldset>
  </section>;
}
