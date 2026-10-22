/**
 * golden-path.spec.ts: the golden path through the real UI on the mock backend.
 * Create a task in the wizard, generate a dataset, train, chat in the Playground and see the
 * specialist route, evaluate, run the sandbox, verify the audit chain.
 * Serves: plan section 5 (steps 2 to 8). Connects: see playwright.config.ts for the servers.
 */
import { expect, test } from "@playwright/test";

const EXAMPLES: Array<[string, string]> = [
  ["My invoice shows a double charge this month", "billing"],
  ["The app crashes every time I open settings", "bug"],
  ["I cannot log in to my account anymore", "account"],
  ["Could you add a dark mode to the dashboard", "feature"],
  ["My order has not arrived after two weeks", "shipping"],
  ["I want my money back for the broken headphones", "refund"],
  ["How do I export my data to CSV", "howto"],
  ["Your support agent was very helpful, thanks", "feedback"],
];

test("golden path: task -> dataset -> adapter -> specialist route -> evaluation -> sandbox", async ({ page }) => {
  const name = `support-ticket-classifier-${Date.now()}`;

  // 2. Create the task with the Blueprint wizard.
  await page.goto("/tasks/new");
  await page.getByLabel("Name").fill(name);
  await page.getByLabel("Objective").fill("Classify a customer support message into exactly one of eight categories.");
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("button", { name: "Next" }).click();
  for (let i = 0; i < EXAMPLES.length; i += 1) {
    if (i >= 5) await page.getByRole("button", { name: "Add row" }).click();
    await page.getByLabel(`Example ${i + 1} input`).fill(EXAMPLES[i][0]);
    await page.getByLabel(`Example ${i + 1} output`).fill(EXAMPLES[i][1]);
  }
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("button", { name: "Create task" }).click();
  await expect(page).toHaveURL(/\/tasks\/[0-9a-f-]+$/);
  await expect(page.getByText("6 train · 0 valid · 2 held out")).toBeVisible();

  // 3. Generate a dataset and watch the job finish.
  await page.getByRole("link", { name: "Generate dataset →" }).click();
  await page.getByRole("button", { name: "Generate" }).click();
  await expect(page.getByText("succeeded")).toBeVisible();
  await expect(page.getByText(/Generated \/ kept/)).toBeVisible();

  // 4 + 5. Train on the mock backend; the adapter is registered when the run succeeds.
  await page.goto("/training");
  await page.getByLabel("Iterations (optional)").fill("8");
  await page.getByRole("button", { name: "Start training" }).click();
  await expect(page).toHaveURL(/\/training\/[0-9a-f-]+$/);
  await expect(page.getByText("succeeded").first()).toBeVisible();
  await expect(page.getByRole("link", { name: "View adapter" })).toBeVisible();
  await page.getByRole("link", { name: "View adapter" }).click();
  await expect(page.getByText(name)).toBeVisible();
  await expect(page.getByText("active").first()).toBeVisible();

  // 6. Serve: a support message goes to the specialist.
  await page.goto("/playground");
  await page.getByLabel("Message").fill("My invoice was charged twice this month, please refund the duplicate payment");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText(`specialist · ${name}`)).toBeVisible();

  // 7. Evaluate base vs adapter on the held-out examples.
  await page.goto("/adapters");
  await page.getByRole("button", { name: "Evaluate" }).first().click();
  await expect(page.getByText("Evaluations (held-out set)")).toBeVisible();
  await expect(page.getByText("adapter").first()).toBeVisible();

  // 8. Govern: switch to Lab Mode, run code, verify the audit chain.
  await page.goto("/sandbox");
  // Study Mode is active (its button is disabled); the enabled one belongs to Lab Mode.
  await page.getByRole("button", { name: "Activate", disabled: false }).click();
  await expect(page.getByRole("button", { name: "Activate", disabled: false })).toHaveCount(1);
  await page.getByRole("button", { name: "Run" }).click();
  await expect(page.getByText("hello from the sandbox")).toBeVisible();
  await page.getByRole("button", { name: "Verify chain" }).click();
  await expect(page.getByText(/intact/)).toBeVisible();
});
