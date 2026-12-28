import assert from 'node:assert/strict';
import { runBrowser } from '../../browser/qa.mjs';

const input = page => page.getByLabel('工单标题');
const submit = page => page.getByRole('button', {name:'登记工单'});
const rows = page => page.getByRole('listitem');
const expectOne = async (page, title) => {
  await rows(page).getByText(title, {exact:true}).first().waitFor();
  assert.equal(await rows(page).count(), 1);
  const data = await page.evaluate(async () => (await fetch('/tickets')).json());
  assert.deepEqual(data,[title]);
};
const fit = async page => {
  const healthy = await page.evaluate(() => {
    if (document.documentElement.scrollWidth > innerWidth) return false;
    return [...document.querySelectorAll('button,input,li')].every(el => {
      const r = el.getBoundingClientRect();
      return r.left >= 0 && r.right <= innerWidth && r.width > 0 && r.height >= 40 &&
        el.scrollWidth <= el.clientWidth + 1 &&
        el.contains(document.elementFromPoint(r.x+r.width/2, r.y+r.height/2));
    });
  });
  assert.ok(healthy,'页面越界、控件过小或遮挡');
};

await runBrowser(process.env.DESK_URL, {
  persist: async ({page, step}) => {
    step('登记巡检工单并刷新');
    await input(page).fill('例行巡检');
    await submit(page).click();
    await expectOne(page,'例行巡检');
    await page.reload();
    await expectOne(page,'例行巡检');
  },
  retry: async ({page, step}) => {
    step('请求已落库，模拟回执丢失');
    await input(page).fill('安全重试');
    await submit(page).click();
    await page.getByText('未收到回执，请重试').waitFor();
    assert.equal(await input(page).inputValue(),'安全重试');
    step('重试后核对数量');
    await submit(page).click();
    await expectOne(page,'安全重试');
  },
  layout: async ({page, step, capture}) => {
    for (const width of [1280,375]) {
      step('核对宽度 '+width);
      await page.setViewportSize({width,height:820});
      await input(page).focus();
      await page.keyboard.press('Tab');
      assert.ok(await submit(page).evaluate(el=>el===document.activeElement));
      await fit(page);
      await capture('width-'+width);
    }
  },
  explore: async ({page, step}) => {
    step('输入空白并以回车提交');
    await input(page).fill('   ');
    await page.keyboard.press('Enter');
    await page.getByText('请输入有效标题').waitFor();
    assert.equal(await rows(page).count(),0);
    step('长标题、双击、窄屏');
    const value='X'.repeat(40);
    await input(page).fill(value+'超限');
    assert.equal(await input(page).inputValue(),value);
    await submit(page).dblclick();
    await expectOne(page,value);
    await page.setViewportSize({width:375,height:820});
    await fit(page);
  }
}, {fixture:true});
