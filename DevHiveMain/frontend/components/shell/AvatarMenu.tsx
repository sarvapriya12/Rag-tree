"use client";

import { useState } from "react";
import { useApp } from "@/lib/app";
import { MODES, useThemeMode } from "@/lib/theme";
import Menu, { type MenuItem } from "@/components/shell/Menu";

/** The person's menu: account, theme and sign out. It replaces the sidebar footer and the theme icon button. */
export default function AvatarMenu() {
  const { user, signOut } = useApp();
  const [mode, choose] = useThemeMode();
  const [photoFailed, setPhotoFailed] = useState(false);
  const photo = user.github_login && !photoFailed ? `https://github.com/${encodeURIComponent(user.github_login)}.png?size=64` : null;

  const items: MenuItem[] = [
    { kind: "heading", label: user.name, detail: user.email || undefined },
    { kind: "link", label: "Account", href: "/account" },
    { kind: "separator" },
    { kind: "heading", label: "Theme" },
    ...MODES.map(option => ({ kind: "radio" as const, label: option.label, checked: mode === option.key, onSelect: () => choose(option.key) })),
    { kind: "separator" },
    { kind: "action", label: "Sign out", onSelect: () => void signOut() },
  ];
  // The initial sits under the photo, so a photo that cannot load (offline, blocked) leaves the initial showing.
  return <Menu align="end" className="avatar-menu" label={`Account menu for ${user.name}`} items={items} buttonContent={
    <span className="avatar-menu__face" aria-hidden="true">
      {user.name.slice(0, 1).toUpperCase()}
      {photo && (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={photo} alt="" onError={() => setPhotoFailed(true)} />
      )}
    </span>} />;
}
