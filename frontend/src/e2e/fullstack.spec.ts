import { test, expect, type Page } from "@playwright/test";
import { spawn, type ChildProcess } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import { delimiter, resolve } from "node:path";

// Use a deterministic Java project when no external project was supplied.
// A real parser, symbol table and graph builder run on every test.
function createProject(directory: string) {
  mkdirSync(directory, { recursive: true });
  for (let i = 0; i < 125; i++) {
    const name = `Route${String(i).padStart(3, "0")}`;
    writeFileSync(resolve(directory, name + ".java"), `package demo.harbor;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
public class ${name} {
    @GetMapping("/piers/${i}")
    public String listPier${i}() {
        return "Pier ${i}";
    }
}
`);
  }
  return directory;
}

let projectPath: string;
let bridgeUrl: string;

// Path to the bridge server script (relative to repo root)
const BRIDGE_SCRIPT = resolve(
  import.meta.dirname,
  "..",
  "..",
  "..",
  "tests",
  "e2e",
  "bridge_server.py"
);

let bridgeProcess: ChildProcess;

test.beforeAll(async () => {
  const info = test.info();
  const root = resolve(info.project.outputDir, "bridge-" + info.workerIndex);
  const home = resolve(root, "settings");
  mkdirSync(home, { recursive: true });
  projectPath = process.env.DOCMAKER_E2E_PROJECT || createProject(resolve(root, "java"));
  const src = resolve(BRIDGE_SCRIPT, "../../../src");
  bridgeProcess = spawn(process.env.DOCMAKER_E2E_PYTHON || "python", [BRIDGE_SCRIPT, "0"], {
    stdio: ["ignore", "pipe", "pipe"],
    env: {
      ...process.env,
      HOME: home, USERPROFILE: home, APPDATA: home,
      PYTHONPATH: [src, process.env.PYTHONPATH].filter(Boolean).join(delimiter),
    },
  });

  // Wait for "Bridge server ready" on stdout
  await new Promise<void>((resolve, reject) => {
    const timeout = setTimeout(
      () => reject(new Error("Bridge server did not start within 10s")),
      10_000
    );

    bridgeProcess.stdout!.on("data", (chunk: Buffer) => {
      const text = chunk.toString();
      const match = /Bridge server ready on port (\d+)/.exec(text);
      if (match) {
        bridgeUrl = "http://127.0.0.1:" + match[1];
        clearTimeout(timeout);
        resolve();
      }
    });

    bridgeProcess.stderr!.on("data", (chunk: Buffer) => {
      console.error("[bridge stderr]", chunk.toString());
    });

    bridgeProcess.on("error", (err) => {
      clearTimeout(timeout);
      reject(err);
    });

    bridgeProcess.on("exit", (code) => {
      clearTimeout(timeout);
      if (code !== null && code !== 0) {
        reject(new Error(`Bridge server exited with code ${code}`));
      }
    });
  });
});

test.afterAll(async () => {
  if (bridgeProcess && !bridgeProcess.killed) {
    bridgeProcess.kill();
  }
});

/**
 * Inject a fake window.__PYLOID__ + window.ipc that proxies IPC calls
 * to the bridge HTTP server. This makes pyloid-js think Pyloid is running.
 */
function bridgeInitScript(bridgeUrl: string): string {
  return `
    window.__PYLOID__ = {};
    window.__DOCMAKER_PERF = true;
    localStorage.setItem("docmaker-settings", JSON.stringify({general: {firstRunCompleted: true}}));
    window.ipc = {
      DocmakerAPI: new Proxy({}, {
        get(_target, method) {
          return async function(...args) {
            const resp = await fetch("${bridgeUrl}/ipc/" + method, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ args }),
            });
            return resp.text();
          };
        },
      }),
    };
  `;
}

async function setupPage(page: Page) {
  await page.addInitScript(bridgeInitScript(bridgeUrl));
  await page.goto("/");
  // Wait for Pyloid ready state (pyloid-js polls for window.__PYLOID__)
  await page.waitForFunction(() => !!window.__PYLOID__, undefined, { timeout: 5000 });
}

async function loadProject(page: Page) {
  await page.getByRole("banner").getByRole("button", { name: "Open Project" }).click();
  await page.getByText("Enter path...").click();

  const input = page.getByPlaceholder(/path/i);
  await input.fill(projectPath);
  // Wait for the debounced save to finish before this page can shut down.
  const [saved] = await Promise.all([
    page.waitForResponse(bridgeUrl + "/ipc/save_settings_ipc"),
    page.getByRole("button", { name: "Open", exact: true }).click(),
  ]);
  expect(await saved.json()).toEqual({ success: true });

  await expect(page.getByTestId("status-message")).toContainText("Loaded", { timeout: 90_000 });
  await expect(page.locator("canvas").first()).toBeVisible();
}

async function getMetrics(page: Page) {
  return page.evaluate(() => {
    if (typeof window.__DOCMAKER_METRICS === "function") {
      return window.__DOCMAKER_METRICS();
    }
    return [];
  });
}

function findMetric(metrics: Array<{ name: string; duration: number }>, name: string) {
  return metrics.find((m) => m.name === name);
}

/**
 * Extract class and endpoint counts from the sidebar group headers.
 * Headers render as "Classes (N)" and "Endpoints (N)".
 */
async function getSidebarGroupCount(page: Page, groupLabel: string): Promise<number> {
  const header = page.locator("button", { hasText: new RegExp(`${groupLabel}\\s*\\(\\d+\\)`) });
  const count = await header.count();
  if (count === 0) return 0;
  const text = await header.first().textContent();
  const match = text?.match(/\((\d+)\)/);
  return match ? parseInt(match[1], 10) : 0;
}

// ---------- Tests ----------

test.describe("Full-stack E2E with real project", () => {
  test.beforeEach(async ({ page }) => {
    await setupPage(page);
  });

  test("parses real project and renders graph", async ({ page }) => {
    await loadProject(page);

    // Status should show class/endpoint counts
    const statusText = await page
      .getByTestId("status-message")
      .textContent();
    expect(statusText).toContain("Loaded");
    expect(statusText).toMatch(/\d+\s+class/i);

    // Graph area should have rendered Cytoscape (canvas element present)
    // The graph view is the div.flex-1.relative.bg-gray-900
    const graphArea = page.locator(".flex-1.relative.bg-gray-900");
    await expect(graphArea).toBeVisible();

    // "No nodes to display" placeholder should NOT be visible
    await expect(page.getByText("No nodes to display")).not.toBeVisible();
  });

  test("parse performance within budget @perf @fullstack", async ({ page }) => {
    await loadProject(page);

    const metrics = await getMetrics(page);

    console.log("\n--- Full-Stack Performance Metrics ---");
    for (const m of metrics) {
      console.log(`  ${m.name.padEnd(30)} ${m.duration.toFixed(1)}ms`);
    }

    const parseOnly = findMetric(metrics, "ipc:parseOnly");
    const projectLoad = findMetric(metrics, "app:projectLoad");

    expect(parseOnly).toBeDefined();
    expect(projectLoad).toBeDefined();
    expect(parseOnly!.duration).toBeLessThan(30_000);
    expect(projectLoad!.duration).toBeLessThan(35_000);
  });

  test("sidebar shows real class and endpoint nodes", async ({ page }) => {
    await loadProject(page);

    // Sidebar stats footer shows "Showing X of Y nodes"
    const statsText = await page.getByText(/Showing \d+ of \d+ nodes/).textContent();
    console.log(`Sidebar stats: ${statsText}`);
    const totalMatch = statsText?.match(/of (\d+) nodes/);
    const totalNodes = totalMatch ? parseInt(totalMatch[1], 10) : 0;
    expect(totalNodes).toBeGreaterThan(100);

    // Check group headers for class and endpoint counts
    const classCount = await getSidebarGroupCount(page, "Classes");
    console.log(`Sidebar class nodes: ${classCount}`);
    expect(classCount).toBeGreaterThan(100);

    const endpointCount = await getSidebarGroupCount(page, "Endpoints");
    console.log(`Sidebar endpoint nodes: ${endpointCount}`);
    expect(endpointCount).toBeGreaterThan(0);
  });

  test("class details panel populates with real data", async ({ page }) => {
    await loadProject(page);

    // Find the Classes group header and ensure it's expanded
    const classesHeader = page.locator("button", { hasText: /Classes\s*\(\d+\)/ }).first();
    await expect(classesHeader).toBeVisible({ timeout: 5000 });

    // The group content (list of class buttons) follows the header
    // Each class node button is inside div.max-h-48 following the group header
    // Click the first class node button in the list
    const classGroup = classesHeader.locator(".."); // parent div
    const classNodeButtons = classGroup.locator("div.max-h-48 button");
    const nodeCount = await classNodeButtons.count();
    expect(nodeCount).toBeGreaterThan(0);

    await classNodeButtons.first().click();

    // Details panel should show the "Methods" section for a class
    // The details panel is on the right side with border-l border-gray-700
    const methodsSection = page.getByText(/Methods\s*\(\d+\)/i);
    await expect(methodsSection).toBeVisible({ timeout: 10_000 });

    // Should also show Overview section with type info
    await expect(page.getByText("Overview")).toBeVisible();
  });

  test("endpoint details panel populates with real data", async ({ page }) => {
    await loadProject(page);

    // Find and expand the Endpoints group
    const endpointsHeader = page.locator("button", { hasText: /Endpoints\s*\(\d+\)/ }).first();
    await expect(endpointsHeader).toBeVisible({ timeout: 5000 });

    // Click the first endpoint node
    const endpointGroup = endpointsHeader.locator("..");
    const endpointButtons = endpointGroup.locator("div.max-h-48 button");
    const nodeCount = await endpointButtons.count();
    expect(nodeCount).toBeGreaterThan(0);

    await endpointButtons.first().click();

    // Should show Handler section (endpoint-specific)
    // Use heading role to avoid matching sidebar buttons that contain "Handler"
    await expect(page.locator("h3", { hasText: /^Handler$/i })).toBeVisible({ timeout: 10_000 });

    // The endpoint banner should contain an HTTP method badge
    const methodBadge = page.locator("span", { hasText: /^(GET|POST|PUT|DELETE|PATCH)$/ });
    await expect(methodBadge.first()).toBeVisible();
  });
});
