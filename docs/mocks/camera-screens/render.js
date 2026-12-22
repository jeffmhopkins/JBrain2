// Renders each mock page to a 2x PNG beside it: node render.js
const { chromium } = require('playwright');
const path = require('path');
(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ deviceScaleFactor: 2, viewport: { width: 1800, height: 900 } });
  const page = await ctx.newPage();
  for (const name of ['a-camera-wall', 'b-viewfinder', 'c-folded-in', 'overview']) {
    await page.goto('file://' + path.join(__dirname, name + '.html'));
    await page.waitForLoadState('networkidle');
    await page.locator('body').screenshot({ path: path.join(__dirname, name + '.png') });
  }
  await browser.close();
})();
