import type { MetadataRoute } from "next";

/** Lets a phone add Job-Hunter to its home screen; it opens on Easy apply, full screen. */
export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "Job-Hunter", short_name: "Job-Hunter", start_url: "/apply", display: "standalone",
    background_color: "#f6f7fb", theme_color: "#3b5bdb",
    icons: [{ src: "/icon.png", sizes: "128x128", type: "image/png" }],
  };
}
