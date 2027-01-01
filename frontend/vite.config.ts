import { defineConfig, type Plugin } from "vite";
import preact from "@preact/preset-vite";

// Emit the module worker in the app build so both realms can import the same
// hashed Cytoscape/fCoSE chunk. Vite handles the worker URL normally in dev.
const layoutWorker: Plugin = {
  name: "docmaker-layout-worker",
  apply: "build",
  enforce: "pre",
  resolveId(source) {
    if (source.endsWith("/layout.worker.ts?worker&url")) return "\0layout-url";
  },
  load(id) {
    if (id !== "\0layout-url") return;
    const ref = this.emitFile({ type: "chunk", id: "src/workers/layout.worker.ts" });
    return `export default import.meta.ROLLUP_FILE_URL_${ref};`;
  },
};

export default defineConfig({
  // Keep the React API used by the graph adapter, with one small renderer in both builds.
  plugins: [preact({ devToolsEnabled: false }), layoutWorker],
  base: "./",
  build: {
    outDir: "dist",
    emptyOutDir: true,
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [{ name: "cytoscape", test: /[\\/]node_modules[\\/]cytoscape[\\/]/ }],
        },
      },
    },
  },
  server: {
    port: 5173,
    strictPort: true,
  },
});
