import type { MetadataRoute } from "next";

import { TAGLINE } from "@/lib/site";

export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "ApplTrack",
    short_name: "ApplTrack",
    description: TAGLINE,
    start_url: "/",
    display: "browser", // the address bar stays: people are told to check the address before they connect Gmail
    background_color: "#f8f9fb",
    theme_color: "#f8f9fb",
    icons: [
      { src: "/icons/icon-192.png", sizes: "192x192", type: "image/png" },
      { src: "/icons/icon-512.png", sizes: "512x512", type: "image/png" },
      { src: "/icons/icon-maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
    ],
  };
}
