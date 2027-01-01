import type { Page } from "@playwright/test";

// Keep the real pyloid-js adapter. Supply just the desktop-side JSON responses.
export async function mockProject(
  page: Page, count = 4, firstRun = false,
  launch?: { folder?: string; remembered?: string },
) {
  await page.addInitScript(({ count, firstRun, launch }) => {
    const settings = {
      general: { firstRunCompleted: !firstRun },
      graphView: { largeGraphThreshold: 2 },
    };
    localStorage.setItem("docmaker-settings", JSON.stringify(settings));
    const nodes = Array.from({ length: count }, (_, i) => ({
      id: "card" + i,
      label: "Card" + i,
      type: "class",
      metadata: { fqn: "atlas.Card" + i, category: "backend", path: "/atlas/Card" + i + ".py" },
    }));
    const edges = nodes.slice(1).map(node => ({
      source: "card0", target: node.id, type: "imports",
    }));
    const requests: string[] = [];
    const api = {
      get_settings: async () => JSON.stringify({
        ...settings,
        general: {
          ...settings.general,
          openLastProjectOnStartup: !!launch?.remembered,
          lastProjectPath: launch?.remembered,
        },
        startupProject: launch?.folder,
      }),
      save_settings_ipc: async () => JSON.stringify({ success: true }),
      detect_ollama: async () => JSON.stringify({ available: false, models: [] }),
      select_folder: async () => JSON.stringify({ path: "/atlas" }),
      parse_only: async (path: string) => {
        requests.push(path);
        return JSON.stringify({
          success: true, projectPath: path, graph: { nodes, edges },
          stats: { filesParsed: count, filesScanned: count, classesFound: count, endpointsFound: 0 },
        });
      },
      get_class_details: async (fqn: string) => JSON.stringify({
        fqn, path: "/atlas/Card0.py", fields: [], interfaces: [],
        methods: [{ name: "draw", line: 2, endLine: 3, parameters: [], modifiers: [] }],
      }),
      get_source_snippet: async (path: string, startLine: number, endLine: number) =>
        JSON.stringify({ path, startLine, endLine, source: "def draw():\n    return 42" }),
    };
    Object.assign(window, { previewRequests: requests, __PYLOID__: {}, ipc: { DocmakerAPI: api }, __DOCMAKER_PERF: true });
  }, { count, firstRun, launch });
}
