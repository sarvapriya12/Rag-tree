"use client";

import Link from "next/link";
import { useDrawerToggle } from "@/lib/drawer";
import { BrandMark } from "@/components/common/Brand";
import PageNav from "@/components/shell/PageNav";
import AvatarMenu from "@/components/shell/AvatarMenu";

/** The one bar on every signed-in page: the page's drawer toggle (when it has a drawer), the brand, the six pages
 *  and the person's menu. Sticky, 52px. Below 760px the word DevHive and the page links shrink to a mark and a menu. */
export default function Header() {
  const { available, open, label, toggle } = useDrawerToggle();
  const action = `${open ? "Hide" : "Show"} ${label}`;
  return <header className="app-header">
    {available && <button type="button" className="icon-button" aria-controls="page-drawer" aria-expanded={open}
      aria-label={action} title={action} onClick={toggle}>
      <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
        <path d="M4 6h16M4 12h16M4 18h16" /></svg></button>}
    <Link href="/" className="brand"><BrandMark /><span className="brand-name">DevHive</span></Link>
    <PageNav />
    <AvatarMenu />
  </header>;
}
