// Plain module (no "use client") so the server layout can embed the boot script as text.
export const THEME_KEY = "devhive_theme";

/**
 * The same logic as `applyTheme`, as text, so layout.tsx can run it before the page paints.
 * Without it a dark-theme visitor would see a flash of the light theme on every load.
 */
export const THEME_BOOT = `(function(){try{var m=localStorage.getItem("${THEME_KEY}");var d=m==="dark"||(m!=="light"&&window.matchMedia("(prefers-color-scheme: dark)").matches);var r=document.documentElement;r.dataset.theme=d?"dark":"light";r.dataset.themeMode=m==="light"||m==="dark"?m:"system";}catch(e){var s=false;try{s=window.matchMedia("(prefers-color-scheme: dark)").matches}catch(x){}document.documentElement.dataset.theme=s?"dark":"light";document.documentElement.dataset.themeMode="system";}})();`;
