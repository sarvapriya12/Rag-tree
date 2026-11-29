"use client";

import AccountPage from "@/components/account/AccountPage";
import PageFrame from "@/components/shell/PageFrame";

/** Account: how you sign in, your own AI keys, appearance, sign out. Not a header page and it has no drawer.
 *  The frame writes the page's one h1. */
export default function AccountFrame() {
  return <PageFrame page="account" title="Account" documentTitle={["Account"]}>
    <AccountPage />
  </PageFrame>;
}
