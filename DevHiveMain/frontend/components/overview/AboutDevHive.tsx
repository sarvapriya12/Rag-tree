import Link from "next/link";

/** Two sentences on what DevHive is, shown while the getting-started list still has something to do. */
export default function AboutDevHive() {
  return <p className="muted about">DevHive reads your repositories and answers questions with the code, commits and authors it used, so you can check every answer.{" "}
    <Link href="/how-it-works">How it works</Link></p>;
}
