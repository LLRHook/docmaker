import { defineConfig } from "vitest/config";
import preact from "@preact/preset-vite";

export default defineConfig({
  plugins: [preact({ devToolsEnabled: false })],
  // Test with the renderer that the app ships with. Testing Library's CommonJS
  // build would load React itself and skip the Preact alias.
  resolve: {
    alias: { "@testing-library/react": "@testing-library/react/dist/@testing-library/react.esm.js" },
  },
  test: {
    globals: true,
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    exclude: ["src/e2e/**", "node_modules/**"],
    css: true,
    server: { deps: { inline: [/@testing-library\/react/, "react-cytoscapejs"] } },
    coverage: {
      provider: "v8",
      reporter: ["text", "json", "html"],
    },
  },
});
