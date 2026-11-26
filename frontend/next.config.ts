import type { NextConfig } from "next";

/**
 * Production (Vercel): the browser talks only to this site. /api/* is rewritten to the FastAPI backend on Render
 * (API_PROXY_TARGET), so the session cookie is first-party and SameSite=Lax works, with no third-party cookies.
 * Set NEXT_PUBLIC_API_URL=/api and API_PROXY_TARGET=https://<backend>.onrender.com in the Vercel project.
 * The demo build calls its own backend directly (NEXT_PUBLIC_API_URL=https://<demo backend>); it uses no cookies.
 */
const PROXY_TARGET = (process.env.API_PROXY_TARGET ?? "").replace(/\/+$/, "");
const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

/** The backend's origin when the browser calls it directly (the demo, local development); null for a relative /api. */
function apiOrigin(): string | null {
  if (!/^https?:\/\//i.test(API_URL)) return null;
  try {
    const origin = new URL(API_URL).origin;
    return origin === "null" ? null : origin;
  } catch {
    return null;
  }
}

/** Security headers for every page. The CSP only in production builds (the dev server needs eval and websockets). */
function securityHeaders() {
  const prod = process.env.NODE_ENV === "production";
  const headers = [
    { key: "X-Content-Type-Options", value: "nosniff" },
    { key: "X-Frame-Options", value: "DENY" },
    { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
    { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(), payment=()" },
  ];
  if (!prod) return headers;
  const connect = ["'self'", apiOrigin()].filter(Boolean).join(" ");
  const csp = [
    "default-src 'self'",
    // Next's inline bootstrap scripts and the theme script need inline; a per-request nonce would make every page dynamic.
    "script-src 'self' 'unsafe-inline'",
    "style-src 'self' 'unsafe-inline'", // charts and animations set inline styles
    "img-src 'self' data: blob: https://lh3.googleusercontent.com", // the Google profile photo
    "font-src 'self'",
    `connect-src ${connect}`,
    "frame-ancestors 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "object-src 'none'",
  ].join("; ");
  return [
    ...headers,
    { key: "Content-Security-Policy", value: csp },
    { key: "Strict-Transport-Security", value: "max-age=31536000; includeSubDomains" },
  ];
}

const nextConfig: NextConfig = {
  /* config options here */
  devIndicators: false,
  poweredByHeader: false,
  productionBrowserSourceMaps: false, // never publish source maps (also the default; stated so it stays that way)
  cacheComponents: true,
  partialPrefetching: true,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async rewrites() {
    return PROXY_TARGET ? [{ source: "/api/:path*", destination: `${PROXY_TARGET}/:path*` }] : [];
  },
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders() }];
  },
};

export default nextConfig;
