import Link from "next/link";
import { BrandMark } from "@/components/common/Brand";
import PageFrame from "@/components/shell/PageFrame";

export const metadata = { title: "Page not found" };

/** A page inside the signed-in app that asks for something that is not there. The header stays. */
export default function AppNotFound() {
  return <PageFrame page="overview" title="This page does not exist" documentTitle={["Page not found"]}>
    <section className="not-found">
      <BrandMark />
      <Link href="/" className="button button-primary">Go to DevHive</Link>
    </section>
  </PageFrame>;
}
