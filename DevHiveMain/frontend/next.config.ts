import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  poweredByHeader: false,
  // A second instance (for example a test run beside your dev server) sets NEXT_DIST_DIR so the two
  // never share build output.
  distDir: process.env.NEXT_DIST_DIR || ".next",
  // No page may be shown inside another site's frame. A full Content-Security-Policy comes later: the theme boot
  // script in the root layout is inline.
  async headers() {
    return [{ source: "/:path*", headers: [
      { key: "X-Frame-Options", value: "DENY" },
      { key: "Content-Security-Policy", value: "frame-ancestors 'none'" },
      { key: "X-Content-Type-Options", value: "nosniff" },
      { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
      { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
    ] }];
  },
};

export default nextConfig;
