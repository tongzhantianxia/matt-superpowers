// A developer-level UI smoke test. Local file, no backend, QA result or stored session.
import assert from 'node:assert/strict';
import path from 'node:path';
import os from 'node:os';
process.env.PLAYWRIGHT_BROWSERS_PATH ??= path.join(os.homedir(),'.cache/matt-superpowers/browsers');
const {chromium}=await import('../../browser/node_modules/playwright/index.mjs');
const browser=await chromium.launch({headless:true});
try {
  const page=await browser.newPage({viewport:{width:1280,height:800},serviceWorkers:'block'});
  page.setDefaultTimeout(5000);
  const issues=[];
  page.on('pageerror',e=>issues.push(e.message));
  page.on('console',m=>{if(m.type()==='error') issues.push(m.text())});
  await page.route(/^https?:/,route=>{issues.push('unexpected network');return route.abort()});
  await page.goto(new URL('./index.html',import.meta.url).href);
  await page.getByLabel('工单标题').fill('   ');
  await page.getByRole('button',{name:'登记工单'}).click();
  await page.getByText('请输入有效标题').waitFor();
  assert.equal(await page.getByRole('listitem').count(),0);
  await page.getByLabel('工单标题').fill('开发冒烟');
  await page.getByRole('button',{name:'登记工单'}).click();
  await page.getByRole('listitem').getByText('开发冒烟',{exact:true}).waitFor();
  assert.equal(await page.getByRole('listitem').count(),1);
  assert.equal(await page.getByLabel('工单标题').inputValue(),'');
  assert.deepEqual(issues,[]);
} finally {
  await browser.close();
}
