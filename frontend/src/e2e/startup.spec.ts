import { test, expect } from "@playwright/test";
import { mockProject } from "./fixtures/mockProject";

for (const scenario of [
  { title: "explicit project wins over the remembered folder", firstRun: false, folder: "/new folder" },
  { title: "first launch with a project skips the setup overlay", firstRun: true, folder: "/first" },
  { title: "remembered project loads after desktop settings arrive", firstRun: false, folder: undefined },
]) {
  test(scenario.title, async ({ page }) => {
    await mockProject(page, 4, scenario.firstRun, { folder: scenario.folder, remembered: "/prior" });
    await page.goto("/");
    await expect(page.getByTestId("status-message")).toContainText("Loaded");
    await expect(page.locator("canvas").first()).toBeVisible();
    await expect(page.getByRole("button", { name: "Skip setup" })).toHaveCount(0);
    const state = await page.evaluate(() => ({
      calls: (window as Window & { previewRequests?: string[] }).previewRequests,
      saved: JSON.parse(localStorage.getItem("docmaker-settings") || "{}"),
    }));
    expect(state.calls).toEqual([scenario.folder || "/prior"]);
    expect(state.saved).not.toHaveProperty("startupProject");
    expect(state.saved.general.lastProjectPath).toBe(scenario.folder || "/prior");
  });
}
