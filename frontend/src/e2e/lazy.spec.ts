import { test, expect } from "@playwright/test";
import { mockProject } from "./fixtures/mockProject";

test("welcome defers graph, worker and highlighting until needed", async ({ page }) => {
  const files: string[] = [];
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("request", request => files.push(new URL(request.url()).pathname));
  await mockProject(page, 4, true);
  await page.goto("/");
  await page.getByRole("button", { name: "Select Project Folder" }).click();
  await page.getByRole("button", { name: /scan without LLM/ }).click();
  await expect(page.getByText("Project analyzed")).toBeVisible();
  const deferred = /\/GraphView[.-]|cytoscape|layout\.worker|HighlightedSnippet|SettingsModal/;
  expect(files.filter(path => deferred.test(path))).toEqual([]);
  console.log("Before graph", files.filter(path => path.endsWith(".js")));

  const worker = page.waitForEvent("worker");
  await page.getByRole("button", { name: "View Graph" }).click();
  expect((await worker).url()).toContain("layout.worker");
  await page.waitForFunction(() => performance.getEntriesByName("graph:layout", "measure").length > 0);
  await expect(page.locator("canvas").first()).toBeVisible();
  await page.getByRole("button", { name: "Got it" }).click();
  await page.getByRole("button", { name: "Start Exploring" }).click();
  await page.getByTitle("Grid layout").click();
  await page.getByTitle("atlas.Card0").click();
  const snippet = page.getByRole("button", { name: /draw.*L2/ });
  await expect(snippet).toBeVisible();
  expect(files.some(path => path.includes("HighlightedSnippet"))).toBe(false);
  await snippet.click();
  await expect(page.locator("code .hljs-keyword").first()).toHaveText("def");
  expect(files.some(path => path.includes("HighlightedSnippet"))).toBe(true);
  expect(errors).toEqual([]);
  console.log("Loaded modules", [...new Set(files.filter(path => path.endsWith(".js")))]);
});
