import path from "node:path";
import { fileURLToPath } from "node:url";
import { FlatCompat } from "@eslint/eslintrc";
import jsxA11y from "eslint-plugin-jsx-a11y";

const compat = new FlatCompat({ baseDirectory: path.dirname(fileURLToPath(import.meta.url)) });

// Next's own rules, plus the full jsx-a11y "recommended" set (Next only enables a handful of it).
// The browser journey runs axe on the rendered pages; this catches the same class of mistake in the source.
const config = [
  { ignores: [".next*/**", "node_modules/**", "screens/**", "scripts/**", "next-env.d.ts"] },
  ...compat.extends("next/core-web-vitals", "next/typescript"),
  { rules: {
    ...jsxA11y.flatConfigs.recommended.rules,
    // A scrollable region must take focus so a keyboard can scroll it (axe: scrollable-region-focusable).
    "jsx-a11y/no-noninteractive-tabindex": ["error", { roles: ["tabpanel", "region"] }],
  } },
];

export default config;
