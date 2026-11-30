const puppeteer=require(process.env.PUPPETEER_MODULE || '/home2/sjyang114/.npm/_npx/d62b6517736c1e35/node_modules/puppeteer');
const {spawn}=require('child_process'),assert=require('node:assert/strict');
(async()=>{
 const script="from test_lab import fixture; from test_model_server_batches import SwitchModel,OtherModel; from http.server import ThreadingHTTPServer; import threading,json,time; SwitchModel.online=False; OtherModel.online=True; s,m,t=fixture(model_handler=SwitchModel); b=ThreadingHTTPServer(('127.0.0.1',0),OtherModel); threading.Thread(target=b.serve_forever,daemon=True).start(); print(json.dumps({'app':'http://127.0.0.1:'+str(s.server_port),'a':'http://127.0.0.1:'+str(m.server_port)+'/v1','b':'http://127.0.0.1:'+str(b.server_port)+'/v1'}),flush=True); time.sleep(150)";
 const fixture=spawn(process.env.COUNSELING_PYTHON||'python3',['-c',script],{env:{...process.env,PYTHONPATH:'src:tests'}});fixture.stderr.on('data',()=>{});let browser;
 try{
  const urls=await new Promise((resolve,reject)=>{fixture.stdout.once('data',d=>resolve(JSON.parse(d.toString())));fixture.once('exit',c=>reject(Error('fixture '+c)));});
  browser=await puppeteer.launch({headless:true,args:['--no-sandbox','--disable-dev-shm-usage']});
  const page=await browser.newPage(),errors=[];page.on('pageerror',e=>errors.push(e.message));await page.setViewport({width:1400,height:950});
  let stopGate;
  const routed=[];await page.setRequestInterception(true);page.on('request',async req=>{
    if(stopGate&&req.method()==='POST'&&/\/api\/(batch_matrix|profile_batch)\/stop(_all)?$/.test(req.url()))await stopGate;
    if(process.env.TEST_LEGACY_BATCH_API && req.url().endsWith('/api/batch_matrix/activity')){
      return req.respond({status:400,contentType:'application/json',body:JSON.stringify({error:'지원하지 않는 조합 작업 경로입니다.'})});
    }
    if(process.env.TEST_LEGACY_BATCH_API && req.url().endsWith('/api/batch_matrix/stop_all'))throw Error('Unexpected new API call');
    if(req.method()==='POST'&&req.url().includes('/api/batch_matrix/')){const body=JSON.parse(req.postData());if(body.model_servers){routed.push(body.model_servers);body.model_servers=body.model_servers.map(s=>({...s,url:s.url==='http://192.168.0.57:8002/v1'?urls.b:s.url}));if(body.vllm_url==='http://192.168.0.57:8002/v1')body.vllm_url=urls.b;return req.continue({postData:JSON.stringify(body)});}}
    req.continue();});
  await page.goto(urls.app+'/production');await page.waitForFunction(()=>document.querySelectorAll('#profiles input').length===100&&!document.querySelector('#settings').disabled);
  const selector=id=>['pool-editor','execution-limit'].includes(id)?'[data-field='+id+']':'#'+id;
  const set=async(id,value)=>page.$eval(selector(id),(e,v)=>{e.value=v;e.dispatchEvent(new Event('input',{bubbles:true}));},value);
  const setRowLimit=async(id,value)=>page.$eval(selector(id)+' .server-limit',(e,v)=>{e.value=v;e.dispatchEvent(new Event('input',{bubbles:true}));},value);
  await page.click('#matrix-clients-none');await page.click('#matrix-clients input[value=Q3cm]');
  await page.click('#matrix-counselors-none');await page.click('#matrix-counselors input[value=P3rs]');
  await page.click('#select-none');await page.$$eval('#profiles input',rows=>rows.slice(0,3).forEach(e=>e.click()));
  await page.select('#compare-design','fork');
  for(const [id,value] of [['turns','3'],['fork-turn','2'],['concurrency','1'],['retries','0']])await set(id,value);
  await setRowLimit('model-server-list','1');
  await page.click('#create');await page.waitForFunction(()=>document.querySelector('[data-field=routing-status]')?.textContent.includes('호출 대기 1개'));
  assert.ok((await page.$eval('[data-field=status]',e=>e.textContent)).includes('오류 0'));
  await page.click('.batch-settings summary');await set('execution-limit','3');await page.click('[data-field=apply-concurrency]');await page.waitForFunction(()=>document.querySelector('[data-field=execution-status]').textContent.includes('발화 진행 중 3'));
  await set('execution-limit','1');await page.click('[data-field=apply-concurrency]');await page.waitForFunction(()=>document.querySelector('[data-field=execution-status]').textContent.includes('축소 중'));
  await page.click('[data-field=pool-editor] .server-add');await page.$eval('[data-field=pool-editor] .server-row:last-child .server-n',e=>{e.value='57';e.dispatchEvent(new Event('input',{bubbles:true}));});
  await page.$eval('[data-field=pool-editor] .server-row:last-child .server-limit',e=>{e.value='2';e.dispatchEvent(new Event('input',{bubbles:true}));});
  await page.waitForFunction(()=>document.querySelector('[data-field=routing-status]')?.textContent.includes('편집 중'));
  await page.click('[data-field=apply-servers]');await page.waitForFunction(()=>document.querySelector('[data-field=status]')?.textContent.includes('성공 세션 9/9'),{timeout:30000});
  assert.equal(await page.$eval('#error',e=>e.hidden),true);
  assert.equal(await page.$$eval('[data-field=routing-rows] tr',r=>r.length),3);
  await page.reload();await page.waitForFunction(()=>document.querySelector('[data-field=status]')?.textContent.includes('성공 세션 9/9'));
  assert.ok((await page.$eval('[data-field=pool-editor]',e=>e.textContent)).includes(urls.b));
  await page.click('#create');await page.waitForFunction(()=>document.querySelector('[data-field=routing-status]')?.textContent.includes('호출 대기 1개'));
  const watched=await page.$$eval('.batch-monitor',nodes=>nodes.map(n=>n.dataset.job));
  assert.equal(watched.length,2);
  await page.click('#create');
  await page.waitForFunction(()=>document.querySelectorAll('.batch-monitor').length===3 &&
    document.querySelector('[data-field=status]').textContent.includes('진행 중'));
  const hiddenJob=await page.$eval('.batch-monitor',e=>e.dataset.job);
  await page.click('[data-field=remove]');
  const readJob=id=>fetch(urls.app+'/api/batch_matrix/job?id='+id).then(r=>r.json());
  assert.equal((await readJob(hiddenJob)).status,'running');
  await page.waitForFunction(()=>!document.querySelector('#stop-all').disabled);
  let releaseStop;
  stopGate=new Promise(resolve=>{releaseStop=resolve;});
  page.once('dialog',d=>d.accept());
  await page.click('#stop-all');
  await page.waitForSelector('#all-status[data-state=stopping]');
  assert.match(await page.$eval('#all-status',e=>e.textContent),/중단 중/);
  releaseStop();
  await page.waitForFunction(()=>document.querySelector('#all-status').textContent.includes('전체 배치 중단 완료'));
  assert.equal((await readJob(hiddenJob)).status,'cancelled');
  await page.reload();await page.waitForSelector('#all-status[data-state=complete]');
  await page.waitForFunction(()=>!document.querySelector('[data-field=resume]').disabled);
  await page.click('.batch-settings summary');await page.select('[data-field=pool-editor] .server-kind','lan');await page.$eval('[data-field=pool-editor] .server-n',e=>{e.value='57';e.dispatchEvent(new Event('input',{bubbles:true}));});await setRowLimit('pool-editor','2');await set('execution-limit','2');await page.click('[data-field=resume]');
  await page.waitForFunction(()=>document.querySelector('[data-field=status]')?.textContent.includes('성공 세션 9/9'),{timeout:30000});
  assert.ok((await page.$eval('[data-field=pool-editor]',e=>e.textContent)).includes(urls.b));
  assert.equal(await page.$eval('[data-field=pool-editor] .server-limit',e=>e.value),'2');
  assert.equal(await page.$eval('[data-field=execution-limit]',e=>e.value),'2');
  assert.equal((await readJob(watched[1])).concurrency,1);
  assert.equal((await readJob(hiddenJob)).concurrency,1);
  assert.equal((await readJob(hiddenJob)).routing.servers[0].url,urls.a);
  await page.select('#jobs',hiddenJob);await page.click('#add-job');
  await page.waitForFunction(()=>document.querySelectorAll('.batch-monitor').length===3);
  await page.click('[data-field=remove]');
  assert.ok(routed.some(rows=>rows.some(s=>s.url==='http://192.168.0.57:8002/v1'&&s.limit===2)));
  await page.click('[data-field=pool-editor] .server-remove');await page.click('[data-field=apply-servers]');await page.waitForFunction(()=>!document.querySelector('[data-field=card-error]').hidden);
  assert.ok((await page.$eval('[data-field=card-error]',e=>e.textContent)).includes('하나 이상'));await page.click('[data-field=reset-servers]');
  // Migrate the former text list without losing addresses or limits.
  await page.evaluate(a=>{const key='production-settings-v1',d=JSON.parse(localStorage.getItem(key));delete d.serverRows;d.fields['model-server-list']=a+' | 9\nhttp://192.168.0.57:8002/v1 | 4';localStorage.setItem(key,JSON.stringify(d));},urls.a);
  await page.reload();await page.waitForFunction(()=>!document.querySelector('#settings').disabled&&document.querySelectorAll('#model-server-list .server-row').length===2);
  assert.equal(await page.$eval('[data-field=execution-limit]',e=>e.value),'2');
  assert.equal(await page.$eval('#model-server-list .server-limit',e=>e.value),'9');
  assert.equal(await page.$eval('#model-server-list .server-row:last-child .server-n',e=>e.value),'57');
  await page.click('#model-server-list .server-add');
  const editN=async value=>page.$eval('#model-server-list .server-row:last-child .server-n',(e,v)=>{e.value=v;e.dispatchEvent(new Event('input',{bubbles:true}));},value);
  await editN('256');await page.click('#create');await page.waitForFunction(()=>document.querySelector('#error').textContent.includes('0~255'));
  await editN('57');await page.click('#create');await page.waitForFunction(()=>document.querySelector('#error').textContent.includes('중복'));
  await editN('');await page.reload();await page.waitForFunction(()=>!document.querySelector('#settings').disabled&&document.querySelectorAll('#model-server-list .server-row').length===3);
  assert.equal(await page.$eval('#model-server-list .server-row:last-child .server-n',e=>e.value),'');
  await page.$eval('#model-server-list .server-row:last-child .server-remove',e=>e.click());
  await page.$eval('[data-field=routing-panel]',e=>e.scrollIntoView());await page.screenshot({path:'/tmp/model-servers-ui.png',fullPage:true});
  await page.setViewport({width:390,height:900});assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+2),false);
  assert.deepEqual(errors,[]);console.log('PASS: all-down wait, live addition, automatic failover, reload persistence, stop/address replacement/resume, mobile');
 }finally{if(browser)await browser.close();fixture.kill();}
})().catch(e=>{console.error(e);process.exit(1);});
