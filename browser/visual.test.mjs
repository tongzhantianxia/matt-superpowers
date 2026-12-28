import {test} from 'node:test';
import assert from 'node:assert/strict';
import { PNG } from 'pngjs';
import { pixelRatio, runBrowser } from './qa.mjs';

test('pixel drift including a single channel and size changes',()=>{
  const image=new PNG({width:2,height:1});
  image.data.fill(255);
  const original=PNG.sync.write(image);
  assert.equal(pixelRatio(original,original),0);
  image.data[1]=0;
  assert.equal(pixelRatio(original,PNG.sync.write(image)),0.5);
  assert.throws(()=>pixelRatio(original,PNG.sync.write(new PNG({width:1,height:1}))));
});
test('non-loopback destinations are rejected before launch',async()=>{
  process.env.MS_QA_DIR='/tmp/test';
  process.env.MS_QA_RESULT='/tmp/test/result.json';
  await assert.rejects(runBrowser('https://example.invalid/',{}), /回环/);
});
