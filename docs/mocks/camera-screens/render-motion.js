// Renders the motion mock pages to 2x PNGs beside them: node render-motion.js
const { chromium } = require('playwright');
const path = require('path');
(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ deviceScaleFactor: 2, viewport: { width: 2200, height: 900 } });
  const page = await ctx.newPage();
  for (const name of ['motion-zones', 'motion-alert', 'motion-events', 'motion-settings', 'motion-overview']) {
    await page.goto('file://' + path.join(__dirname, name + '.html'));
    await page.waitForLoadState('networkidle');
    await page.locator('body').screenshot({ path: path.join(__dirname, name + '.png') });
  }
  await browser.close();
})();
