import Link from "next/link";
import { BrandMark } from "@/components/common/Brand";

export const metadata = { title: "Page not found" };

/** Any address that matches nothing. It sits outside the signed-in layout, so it has no header and works signed out. */
export default function NotFound() {
  return <main className="not-found" id="main">
    <BrandMark />
    <h1>This page does not exist</h1>
    <Link href="/" className="button button-primary">Go to DevHive</Link>
  </main>;
}
