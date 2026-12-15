const nextConfig = {
  ...(process.env.PROOFLOOP_STANDALONE === "1" ? { output: "standalone" } : {}),
  poweredByHeader: false,
  devIndicators: false,
  experimental: { cpus: 2 },
  async redirects() {
    return [
      {
        source: "/",
        has: [{ type: "query", key: "challenge" }],
        destination: "/assessments",
        permanent: false,
      },
      {
        source: "/practice",
        has: [{ type: "query", key: "challenge" }],
        destination: "/assessments",
        permanent: false,
      },
    ];
  },
  async headers() {
    const staticAssets = [
      "/home/:asset",
      "/doodles/:asset",
      "/mail/:asset",
      "/avatars/:asset",
      "/labs/:asset(.*\\.webp)",
      "/game/solstice/:asset",
      "/monaco/vs/:asset*",
      "/proctor/:asset*",
    ];
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          // No page may be framed by another site (clickjacking on staff and proctoring pages).
          // Only frame-ancestors is set: a script policy would need wasm and blob workers for
          // MediaPipe, Tesseract and Monaco and must be rolled out report-only first.
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Content-Security-Policy", value: "frame-ancestors 'none'" },
          // Proctoring needs camera, microphone and screen capture on this origin only.
          {
            key: "Permissions-Policy",
            value: "camera=(self), microphone=(self), display-capture=(self), geolocation=(), payment=(), usb=()",
          },
          { key: "Strict-Transport-Security", value: "max-age=31536000" },
        ],
      },
      ...staticAssets.map((source) => ({
        source,
        headers: [{ key: "Cache-Control", value: "public, max-age=86400" }],
      })),
    ];
  },
};
export default nextConfig;
