export const metadata = { title: "Choose a new password" };

/** Metadata only: the page itself is a client component, which cannot export a title. */
export default function Layout({ children }: { children: React.ReactNode }) {
  return <>{children}</>;
}
