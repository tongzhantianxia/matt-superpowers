// A trusted local suite supplies assertions. No test commands or hosts come from a plan.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { PNG } from 'pngjs';

export function pixelRatio(first, second) {
  const a=PNG.sync.read(first), b=PNG.sync.read(second);
  assert.equal(a.width,b.width,'截图宽度变化');
  assert.equal(a.height,b.height,'截图高度变化');
  let changed=0;
  for(let i=0;i<a.data.length;i+=4) {
    if(a.data.readUInt32BE(i)!==b.data.readUInt32BE(i)) changed++;
  }
  return changed/(a.width*a.height);
}

export async function runBrowser(url, scenarios, {fixture=false}={}) {
  const dir=process.env.MS_QA_DIR;
  const origin=new URL(url);
  assert.ok(dir && path.isAbsolute(dir) && process.env.MS_QA_RESULT===path.join(dir,'result.json'));
  assert.ok(origin.protocol==='http:' && origin.hostname==='127.0.0.1' &&
    !origin.username && !origin.password && origin.port,'仅允许已授权回环测试服务');
  process.env.PLAYWRIGHT_BROWSERS_PATH ??= path.join(os.homedir(),'.cache/matt-superpowers/browsers');
  const {chromium}=await import('playwright');
  const browser=await chromium.launch({headless:true});
  const results={}, report={};
  try {
    for(const [id,scenario] of Object.entries(scenarios)) {
      assert.match(id,/^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/);
      const context=await browser.newContext({serviceWorkers:'block',reducedMotion:'reduce',
        extraHTTPHeaders:fixture ? {'X-Fixture':id} : {}});
      const info=report[id]={steps:[],screenshots:[],errors:[],browser:browser.version()};
      context.setDefaultTimeout(6000);
      await context.route('**/*',route=>{
        if(new URL(route.request().url()).origin===origin.origin) return route.continue();
        info.errors.push('unexpected origin');
        return route.abort();
      });
      await context.routeWebSocket(/.*/, socket=>socket.close());
      await context.tracing.start({screenshots:true,snapshots:true,sources:false});
      const page=await context.newPage();
      page.on('pageerror',()=>info.errors.push('uncaught browser error'));
      page.on('console',m=>{if(m.type()==='error') info.errors.push('console error')});
      page.on('response',r=>{if(r.status()>=400) info.errors.push('HTTP '+r.status())});
      page.on('requestfailed',r=>{
        if(r.failure()?.errorText!=='net::ERR_ABORTED') info.errors.push('request failed');
      });
      const step=description=>info.steps.push(description);
      async function capture(label,baseline,limit=0) {
        assert.match(label,/^[A-Za-z0-9_-]+$/);
        const name=id+'-'+label+'.png';
        const shot=await page.screenshot({path:path.join(dir,name),fullPage:true,animations:'disabled'});
        info.screenshots.push(name);
        if(baseline) {
          assert.ok(Number.isFinite(limit) && limit>=0 && limit<1);
          const ratio=pixelRatio(fs.readFileSync(baseline),shot);
          info.ratio=ratio;
          assert.ok(ratio<=limit,'像素差异超出已审核阈值');
        }
      }
      try {
        const response=await page.goto(url);
        assert.ok(response?.ok());
        await scenario({page,step,capture});
        await capture('end');
        assert.ok(info.steps.length,'缺操作记录');
        assert.deepEqual(info.errors,[]);
        results[id]='pass';
      } catch (error) {
        results[id]='fail';
        info.failure=String(error.message).slice(0,800);
        console.error(id,info.failure);
        await capture('failure').catch(()=>{});
      } finally {
        await context.tracing.stop({path:path.join(dir,id+'.zip')});
        await context.close();
      }
    }
  } finally {
    await browser.close();
  }
  fs.writeFileSync(path.join(dir,'browser.json'),JSON.stringify(report,null,2));
  fs.writeFileSync(process.env.MS_QA_RESULT,JSON.stringify(results));
  if(Object.values(results).includes('fail')) process.exitCode=1;
}
