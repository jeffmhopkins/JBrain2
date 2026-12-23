// node render.js <dir> <name...>: renders each <name>.html in <dir> to <name>.png at 2x.
const { chromium } = require('playwright');
const path = require('path');
(async () => {
  const [dir, ...names] = process.argv.slice(2);
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ deviceScaleFactor: Number(process.env.DPR || 2), viewport: { width: Number(process.env.W || 1820), height: 900 } });
  const page = await ctx.newPage();
  page.on('pageerror', (e) => console.log('ERR', e.message));
  for (const n of names) {
    await page.goto('file://' + path.join(dir, n + '.html'));
    await page.waitForTimeout(900);
    await page.screenshot({ path: path.join(dir, n + '.png'), fullPage: true, type: 'png' });
    console.log('rendered', n);
  }
  await browser.close();
})();
