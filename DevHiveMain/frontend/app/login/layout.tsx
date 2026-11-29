export const metadata = { title: "Sign in" };

/** Metadata only: the page itself is a client component, which cannot export a title. */
export default function Layout({ children }: { children: React.ReactNode }) {
  return <>{children}</>;
}
