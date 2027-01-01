// Adapted from ADEMark (Apache-2.0), changed for RedeliverBench. See README.md.
import { defineConfig } from "astro/config";

export default defineConfig({
  // Link previews need it for the address of their picture. Change it with the domain.
  site: "https://redeliverbench.vercel.app",
  // One page: its CSS goes inline, so the first paint does not wait for a stylesheet request.
  build: { inlineStylesheets: "always" },
});
