// Screenshots each phone in mock.html to <id>.png at a 390x844 phone, 2x. Run from anywhere:
// node docs/mocks/task-attachments/render.js
const path = require("path");
const { chromium } = require("playwright");

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1800, height: 1200 }, deviceScaleFactor: 2 });
  await page.goto(`file://${path.join(__dirname, "mock.html")}`);
  const ids = await page.$$eval(".phone", (els) => els.map((e) => e.id));
  for (const id of ids) {
    await page.locator(`#${id}`).screenshot({ path: path.join(__dirname, `${id}.png`) });
  }
  await browser.close();
  console.log(ids.join("\n"));
})();
