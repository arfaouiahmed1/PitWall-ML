const path = require("path");

/** @type {import('next').NextConfig} */
const isExport =
  process.env.STATIC_EXPORT === "true" ||
  process.env.GITHUB_PAGES === "true";

// Derive basePath for GitHub Pages project sites: https://<user>.github.io/<repo>/
// Override manually with NEXT_PUBLIC_BASE_PATH if you use a custom domain or user site.
const repoName = process.env.GITHUB_REPOSITORY?.split("/")[1] ?? "";
const isUserSite = repoName.endsWith(".github.io");
const derivedBasePath =
  isUserSite || !repoName ? "" : `/${repoName}`;
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? (isExport ? derivedBasePath : "");

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  output: isExport ? "export" : "standalone",
  outputFileTracingRoot: path.join(__dirname),
  // GitHub Pages serves static export from /out with no image optimizer
  images: isExport ? { unoptimized: true } : undefined,
  // Required for project pages (e.g. /PitWall-ML); empty for custom domain / user site
  basePath: basePath || undefined,
  assetPrefix: basePath ? `${basePath}/` : undefined,
  trailingSlash: isExport ? true : undefined,
  typescript: { ignoreBuildErrors: false },
  // Expose commit info to client for dashboard footer
  env: {
    NEXT_PUBLIC_GIT_SHA: process.env.GITHUB_SHA?.slice(0, 7) ?? "",
    NEXT_PUBLIC_BASE_PATH: basePath,
    // A static build with no API to call shows the saved race instead.
    NEXT_PUBLIC_DEMO: isExport && !process.env.NEXT_PUBLIC_API_URL ? "true" : "",
  },
  // In server mode (local dev / Vercel), proxy /api/* to the FastAPI backend so
  // client-side fetches stay same-origin and avoid CORS entirely.
  // Static export (GitHub Pages) skips rewrites; NEXT_PUBLIC_API_URL is used directly.
  async rewrites() {
    if (isExport) return [];
    const apiUrl = process.env.API_URL ?? process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
    return [
      { source: "/api/:path*", destination: `${apiUrl}/:path*` },
    ];
  },
};

module.exports = nextConfig;
