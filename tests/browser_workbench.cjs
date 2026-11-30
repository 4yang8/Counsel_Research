const puppeteer=require(process.env.PUPPETEER_MODULE || '/home2/sjyang114/.npm/_npx/d62b6517736c1e35/node_modules/puppeteer');
const {spawn}=require('child_process'),assert=require('node:assert/strict');
(async()=>{
 const script="from test_workbench import workbench_fixture; import time; s,m,t=workbench_fixture(); print('http://127.0.0.1:'+str(s.server_port),flush=True); time.sleep(180)";
 const fixture=spawn('python3',['-c',script],{env:{...process.env,PYTHONPATH:'src:tests'}});fixture.stderr.on('data',()=>{});let browser;
 try{
  const url=await new Promise((resolve,reject)=>{fixture.stdout.once('data',d=>resolve(d.toString().trim()));fixture.once('exit',c=>reject(Error('fixture '+c)));});
  browser=await puppeteer.launch({headless:true,args:['--no-sandbox','--disable-dev-shm-usage']});
  const page=await browser.newPage(),errors=[];page.on('pageerror',e=>errors.push(e.message));await page.setViewport({width:1450,height:1050});
  await page.goto(url);await page.click('#work-tab-production');
  const production=await (await page.$('#work-production iframe')).contentFrame();
  await production.waitForFunction(()=>document.querySelectorAll('#profiles input').length===100&&!document.querySelector('#settings').disabled);
  assert.equal(await production.$$eval('#matrix-clients input[value=Q3cm_strict]',x=>x.length),1);
  assert.equal(await production.$$eval('#matrix-clients input[value=Q3cm_strict_compact]',x=>x.length),1);
  assert.equal(await production.$$eval('#matrix-clients input[value=Q3cm_strict_items]',x=>x.length),1);
  assert.equal(await production.$$eval('#matrix-clients input[value=Q3cm_strict_compact_items]',x=>x.length),1);
  for(const version of ['Q3cm_strict_position','Q3cm_strict_items_choice','Q4_edit1','Q4_edit2','Q4_neon2','Q4_neon3_base','Q4_neon3_pace','Q4_neon3_covert','Q4_edit3_pace','Q4_neon4','Q4_neon5']){
    assert.equal(await production.$$eval('#matrix-clients input[value='+version+']',x=>x.length),1);
  }
  assert.equal(await production.$$eval('#matrix-counselors input[value=P3rs_followup]',x=>x.length),1);
  assert.equal(await production.$$eval('#matrix-counselors input[value=P3rs_dual_plan_scope]',x=>x.length),1);
  for(const version of ['P4_edit2','P4_edit3','P4_edit4','P4_neon2','P4_neon3_base','P4_neon3_pace','P4_neon3_arc','P4_edit5','P4_neon4', 'P4_neon5','P4_edit6','P4_neon6']){
    assert.equal(await production.$$eval('#matrix-counselors input[value='+version+']',x=>x.length),1);
  }
  await production.click('#matrix-clients-none');await production.click('#matrix-clients input[value=Q3cm_strict_items]');await production.click('#matrix-clients input[value=Q3cm_strict_compact_items]');
  await production.click('#matrix-counselors-none');await production.click('#matrix-counselors input[value=P3rs]');await production.click('#matrix-counselors input[value=P3rs_sub_gate]');
  await production.click('#select-none');await production.click('#profiles input');
  assert.equal(await production.$eval('#compare-design',e=>e.value),'independent');
  assert.match(await production.$eval('#estimate',e=>e.textContent),/총 8개 세션/);
  await production.select('#compare-design','fork');
  for(const [id,value] of [['turns','3'],['fork-turn','2'],['concurrency','2'],['retries','0']])await production.$eval('#'+id,(e,v)=>{e.value=v;e.dispatchEvent(new Event('input',{bubbles:true}));},value);
  assert.match(await production.$eval('#estimate',e=>e.textContent),/4개 배치/);
  await production.click('#create');await production.waitForFunction(()=>document.querySelector('[data-field=status]')?.textContent.includes('4개 조합'));
  await page.click('#work-tab-lab');await page.click('#work-tab-production');
  await production.waitForFunction(()=>document.querySelector('[data-field=status]')?.textContent.includes('성공 세션 12/12'),{timeout:60000});
  assert.equal(await production.$eval('[data-field=turn-progress]',e=>e.value),100);
  const ids=await production.$$eval('[data-field=rows] tr',rows=>rows.map(r=>r.cells[0].textContent));assert.equal(new Set(ids).size,4);ids.forEach(id=>assert.match(id,/^\d{4}_\d{6}(?:_\d+)?(?:__\d+)?$/));
  await page.screenshot({path:'/tmp/workbench-production.png',fullPage:true});
  await production.click('.batch-results summary');await production.click('[data-field=rows] button');await production.waitForSelector('#detail[open]');
  const detail=await (await production.$('#detail-body iframe')).contentFrame();await detail.waitForFunction(()=>document.querySelector('[data-field=status]')?.textContent.includes('성공 3/3'));
  await production.click('#close-detail');
  await page.click('#work-tab-evaluation');
  const evaluation=await (await page.$('#work-evaluation iframe')).contentFrame();
  await evaluation.waitForSelector('#target-summary');
  await evaluation.waitForFunction(()=>document.querySelector('#target-summary')?.textContent.includes('대상 4개 배치')).catch(async e=>{console.error('Evaluation page:',await evaluation.evaluate(()=>document.body.innerText),errors);throw e;});
  await evaluation.select('#selection','explicit');await evaluation.click('#batches-all');assert.equal(await evaluation.$$eval('#batches input:checked',x=>x.length),4);
  await evaluation.select('#selection','latest');await evaluation.$eval('#workers',e=>e.value='3');await evaluation.click('#prepare-only');
  await evaluation.select('#evaluation-area','real');
  assert.match(await evaluation.$eval('#estimate',e=>e.textContent),/real 평가영역.*최대 8회/);
  await evaluation.click('#create');await evaluation.waitForFunction(()=>document.querySelector('#status').textContent.includes('입력 준비 완료'),{timeout:60000});
  assert.equal(await evaluation.$eval('#error',e=>e.hidden),true);
  assert.ok(await evaluation.$$eval('#figures img',x=>x.length)>=2);
  await evaluation.waitForFunction(()=>[...document.querySelectorAll('#figures img')].every(x=>x.complete&&x.naturalWidth>0));
  await page.screenshot({path:'/tmp/workbench-evaluation.png',fullPage:true});
  assert.equal((await browser.pages()).length,2); // initial blank page + our single application page
  await evaluation.select('#selection','explicit');await evaluation.click('#batches-none');await evaluation.click('#batches input:not(:disabled)');
  await production.select('#model-server-list .server-kind','lan');
  for(const [id,value] of [['concurrency','7'],['seed','123'],['temperature','0.6']])await production.$eval('#'+id,(e,v)=>{e.value=v;e.dispatchEvent(new Event('input',{bubbles:true}));},value);
  await production.$eval('#model-server-list .server-n',e=>{e.value='57';e.dispatchEvent(new Event('input',{bubbles:true}));});
  await production.$eval('#model-server-list .server-limit',e=>{e.value='12';e.dispatchEvent(new Event('input',{bubbles:true}));});
  const profileDirectory=await production.$eval('#directory',e=>e.value);
  // Keep a deliberately unscanned edit: even a not-yet-submitted path must survive reconnect.
  await production.$eval('#directory',e=>{e.value='/missing/profile-test';e.dispatchEvent(new Event('input',{bubbles:true}));});
  await page.reload();await page.waitForFunction(()=>!document.querySelector('#work-evaluation').hidden);
  const restored=await (await page.$('#work-evaluation iframe')).contentFrame();await restored.waitForSelector('#status');await restored.waitForFunction(()=>document.querySelector('#status')?.textContent.includes('입력 준비 완료'));
  assert.equal(await restored.$eval('#workers',e=>e.value),'3');
  assert.equal(await restored.$eval('#evaluation-area',e=>e.value),'real');
  assert.equal(await restored.$eval('#prepare-only',e=>e.checked),true);
  assert.equal(await restored.$eval('#selection',e=>e.value),'explicit');
  assert.equal(await restored.$$eval('#batches input:checked',e=>e.length),1);
  await page.setViewport({width:390,height:900});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+2),false);
  if(await restored.evaluate(()=>document.documentElement.scrollWidth>innerWidth+2))console.error('Mobile overflow',await restored.evaluate(()=>({width:innerWidth,scroll:document.documentElement.scrollWidth,elements:[...document.querySelectorAll('body *')].filter(e=>e.getBoundingClientRect().right>innerWidth+2).map(e=>({tag:e.tagName,id:e.id,cls:e.className,width:e.getBoundingClientRect().width,text:e.textContent.slice(0,120)})).slice(0,25)})));
  assert.equal(await restored.evaluate(()=>document.documentElement.scrollWidth>innerWidth+2),false);
  await page.click('#work-tab-production');const restoredProduction=await (await page.$('#work-production iframe')).contentFrame();
  await restoredProduction.waitForFunction(()=>document.querySelector('[data-field=status]')?.textContent.includes('성공 세션 12/12')).catch(async e=>{console.error('Restored generation:',await restoredProduction.evaluate(()=>document.body.innerText),errors);throw e;});
  assert.equal(await restoredProduction.$eval('#directory',e=>e.value),'/missing/profile-test');
  assert.equal(await restoredProduction.$eval('#concurrency',e=>e.value),'7');
  assert.equal(await restoredProduction.$eval('#model-server-list .server-kind',e=>e.value),'lan');
  assert.equal(await restoredProduction.$eval('#model-server-list .server-n',e=>e.value),'57');
  assert.equal(await restoredProduction.$eval('#model-server-list .server-limit',e=>e.value),'12');
  assert.equal(await restoredProduction.$eval('#fork-turn',e=>e.value),'2');
  assert.equal(await restoredProduction.$eval('#seed',e=>e.value),'123');
  assert.deepEqual(await restoredProduction.$$eval('#matrix-clients input:checked',e=>e.map(x=>x.value)),['Q3cm_strict_items','Q3cm_strict_compact_items']);
  await restoredProduction.$eval('#directory',(e,v)=>{e.value=v;e.dispatchEvent(new Event('input',{bubbles:true}));},profileDirectory);
  await restoredProduction.click('#scan');await restoredProduction.waitForFunction(()=>document.querySelectorAll('#profiles input').length===100);
  assert.equal(await restoredProduction.$$eval('#profiles input:checked',e=>e.length),1);
  assert.equal(await restoredProduction.evaluate(()=>document.documentElement.scrollWidth>innerWidth+2),false);
  assert.deepEqual(errors,[]);console.log('PASS: embedded tabs, 2x2 generation, timestamp IDs, batch detail, explicit/latest eval selection, prepare-only report/graphs, reload and mobile');
 }finally{if(browser)await browser.close();fixture.kill();}
})().catch(e=>{console.error(e);process.exit(1);});
