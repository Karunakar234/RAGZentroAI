import type { MetadataRoute } from "next";

export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "RAGZentro AI",
    short_name: "RAGZentro",
    description: "One Platform. Unlimited AI Intelligence.",
    start_url: "/",
    display: "standalone",
    background_color: "#070a14",
    theme_color: "#070a14",
    icons: [
      { src: "/icon.svg", sizes: "any", type: "image/svg+xml", purpose: "any" },
      { src: "/favicon.ico", sizes: "48x48", type: "image/x-icon" },
    ],
  };
}
