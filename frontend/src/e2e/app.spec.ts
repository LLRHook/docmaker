import { test, expect } from "@playwright/test";
import { mockProject } from "./fixtures/mockProject";

test.describe("App smoke tests", () => {
  test.beforeEach(async ({ page }) => {
    await page.goto("/");
    await page.getByRole("button", { name: "Skip setup" }).click();
  });

  test("app loads and shows header", async ({ page }) => {
    await expect(page.locator("h1")).toHaveText("Docmaker");
  });

  test("shows Dev Mode badge when Pyloid is unavailable", async ({ page }) => {
    await expect(page.getByText("Dev Mode")).toBeVisible();
  });

  test("Open Project button is visible", async ({ page }) => {
    await expect(page.locator("header").getByRole("button", { name: "Open Project" })).toBeVisible();
  });

  test("Open Project dropdown shows browse and path options", async ({ page }) => {
    await page.locator("header").getByRole("button", { name: "Open Project" }).click();
    await expect(page.getByText("Browse...")).toBeVisible();
    await expect(page.getByText("Enter path...")).toBeVisible();
  });

  test("Enter path modal opens and closes", async ({ page }) => {
    await page.locator("header").getByRole("button", { name: "Open Project" }).click();
    await page.getByText("Enter path...").click();
    await expect(page.getByPlaceholder(/path/i)).toBeVisible();

    await expect(page.getByPlaceholder(/path/i)).toBeFocused();
    // Close with Escape
    await page.keyboard.press("Escape");
    await expect(page.getByPlaceholder(/path/i)).not.toBeVisible();
  });

  test("Settings modal opens via button", async ({ page }) => {
    await page.getByTitle("Settings (Ctrl+,)").click();
    await expect(page.getByRole("heading", { name: "Settings", exact: true })).toBeVisible();
  });

  test("Settings modal closes with Escape", async ({ page }) => {
    await page.getByTitle("Settings (Ctrl+,)").click();
    const heading = page.getByRole("heading", { name: "Settings", exact: true });
    await expect(heading).toBeVisible();

    await page.keyboard.press("Escape");
    await expect(heading).not.toBeVisible();
  });

  test("empty graph shows placeholder", async ({ page }) => {
    await mockProject(page, 0);
    await page.reload();
    await page.locator("header").getByRole("button", { name: "Open Project" }).click();
    await page.getByText("Browse...").click();
    await expect(page.getByText("No nodes to display")).toBeVisible();
  });

  test("status bar is visible", async ({ page }) => {
    await expect(page.getByTestId("status-message")).toHaveText("Ready");
  });
});

test("keyboard search works after loading the graph, closing settings and clearing a match", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await mockProject(page);
  await page.goto("/");
  await page.locator("header").getByRole("button", { name: "Open Project" }).click();
  await page.getByText("Enter path...").click();
  const path = page.getByPlaceholder(/path/i);
  await expect(path).toBeFocused();
  await page.keyboard.type("/atlas");
  await expect(path).toHaveValue("/atlas");
  await page.keyboard.press("Enter");
  await expect(page.locator("canvas").first()).toBeVisible();
  await page.getByTitle("Settings (Ctrl+,)").click();
  const settings = page.getByRole("heading", { name: "Settings", exact: true });
  await expect(settings).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(settings).not.toBeVisible();
  const search = page.getByPlaceholder("Search graph...");
  await search.fill("Card");
  await expect(page.getByText("1/4", { exact: true })).toBeVisible();
  await search.press("Enter");
  await expect(page.getByText("2/4", { exact: true })).toBeVisible();
  await search.press("Shift+Enter");
  await expect(page.getByText("1/4", { exact: true })).toBeVisible();
  await search.press("Escape");
  await expect(search).toHaveValue("");
  await expect(search).not.toBeFocused();
  expect(errors).toEqual([]);
});

test("a project reload clears active details and refetches a reused class name", async ({ page }) => {
  await mockProject(page);
  await page.goto("/");
  await page.evaluate(() => {
    let i = 0;
    const desktop = window as unknown as {
      ipc: { DocmakerAPI: { get_class_details: (fqn: string) => Promise<string> } };
    };
    desktop.ipc.DocmakerAPI.get_class_details = async (fqn: string) => JSON.stringify({
      fqn, superclass: "Parent" + ++i, interfaces: [], fields: [], methods: [],
    });
  });
  for (let i = 1; i <= 2; i++) {
    await page.getByRole("banner").getByRole("button", { name: "Open Project" }).click();
    await page.getByText("Enter path...").click();
    const path = page.getByPlaceholder(/path/i);
    await path.fill("/atlas");
    await path.press("Enter");
    await expect(page.getByTestId("status-message")).toContainText("Loaded");
    await expect(page.getByText("Parent1")).not.toBeVisible();
    await page.getByTitle("atlas.Card0", { exact: true }).click();
    await expect(page.getByText("Parent" + i, { exact: true })).toBeVisible();
  }
});
