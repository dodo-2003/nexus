/**
 * screenshots.spec.ts: seeds the running mock API through its own endpoints and captures the
 * main pages into docs/screenshots/ for the README. Not a test of behaviour; run by hand with
 * `make screenshots` (it uses the same servers as the golden-path spec).
 * Serves: documentation. Connects: playwright.config.ts starts the servers; writes PNGs.
 */
import { expect, test } from "@playwright/test";

const API = "http://127.0.0.1:8000";
const OUT = "../docs/screenshots";

test("capture screenshots of the main pages", async ({ page, request }) => {
  test.setTimeout(240_000);
  // Seed through the API: task -> dataset -> adapter -> evaluation -> a few chats.
  const tasks = await (await request.get(`${API}/api/v1/tasks`)).json();
  if (tasks.length === 0) {
    const created = await (
      await request.post(`${API}/api/v1/tasks/blueprint`, {
        data: {
          name: "support-ticket-classifier",
          objective: "Classify a customer support message into exactly one of eight categories.",
          task_type: "classify",
          examples: [
            ["My invoice shows a double charge this month", "billing"],
            ["The app crashes every time I open settings", "bug"],
            ["I cannot log in to my account anymore", "account"],
            ["Could you add a dark mode to the dashboard", "feature"],
            ["My order has not arrived after two weeks", "shipping"],
            ["I want my money back for the broken headphones", "refund"],
            ["How do I export my data to CSV", "howto"],
            ["Your support agent was very helpful, thanks", "feedback"],
          ].map(([input, output]) => ({ input, output })),
        },
      })
    ).json();
    const taskId = created.task.id;
    const wait = async (jobId: string) => {
      for (let i = 0; i < 120; i += 1) {
        const job = await (await request.get(`${API}/api/v1/jobs/${jobId}`)).json();
        if (["succeeded", "failed", "cancelled"].includes(job.status)) return job;
        await new Promise((r) => setTimeout(r, 1000));
      }
      throw new Error("job did not finish");
    };
    const gen = await (await request.post(`${API}/api/v1/datasets/generate`, { data: { task_id: taskId, target_size: 60 } })).json();
    const genJob = await wait(gen.id);
    const run = await (await request.post(`${API}/api/v1/training/runs`, { data: { task_id: taskId, dataset_id: genJob.result.dataset_id, iters: 20 } })).json();
    await wait(run.job_id);
    const ev = await (await request.post(`${API}/api/v1/evaluations`, { data: { task_id: taskId } })).json();
    await wait(ev.id);
    for (const text of [
      "My invoice was charged twice this month, please refund the duplicate payment",
      "Write a haiku about the autumn moon over Lahore",
      "The invoice crashes my account login and the refund shipping feature feedback howto; email me at sam.jones@example.com or call +92 300 1234567",
      "The app freezes when I open settings on my phone",
    ]) {
      await request.post(`${API}/v1/chat/completions`, { data: { model: "auto", messages: [{ role: "user", content: text }] } });
    }
  }

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  await expect(page.getByText("Route share, last 14 days")).toBeVisible();
  await page.waitForTimeout(800);
  await page.screenshot({ path: `${OUT}/dashboard.png`, fullPage: true });

  await page.goto("/playground");
  await page.getByLabel("Message").fill("The invoice crashes my account login and the refund shipping feature feedback howto; email me at sam.jones@example.com or call +92 300 1234567");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText(/Cloud \(mock\) answer|specialist|generalist/).first()).toBeVisible();
  await page.waitForTimeout(500);
  await page.screenshot({ path: `${OUT}/playground.png`, fullPage: true });

  await page.goto("/training");
  await page.getByRole("link", { name: /^[0-9a-f]{8}$/ }).first().click();
  await expect(page.getByText("Loss")).toBeVisible();
  await page.waitForTimeout(800);
  await page.screenshot({ path: `${OUT}/training-run.png`, fullPage: true });

  await page.goto("/hardware");
  await expect(page.getByText("This machine", { exact: true })).toBeVisible();
  await page.screenshot({ path: `${OUT}/hardware.png`, fullPage: true });

  await page.goto("/adapters");
  await expect(page.getByText("Registered adapters", { exact: true })).toBeVisible();
  await page.screenshot({ path: `${OUT}/adapters.png`, fullPage: true });
});
