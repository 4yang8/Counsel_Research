const puppeteer=require(process.env.PUPPETEER_MODULE || '/home2/sjyang114/.npm/_npx/d62b6517736c1e35/node_modules/puppeteer');
const {spawn}=require('child_process'),assert=require('node:assert/strict');
(async()=>{
 const script="from test_lab import fixture; from test_model_server_batches import SwitchModel,OtherModel; from http.server import ThreadingHTTPServer; import threading,json,time; SwitchModel.online=False; OtherModel.online=True; s,m,t=fixture(model_handler=SwitchModel); b=ThreadingHTTPServer(('127.0.0.1',0),OtherModel); threading.Thread(target=b.serve_forever,daemon=True).start(); print(json.dumps({'app':'http://127.0.0.1:'+str(s.server_port),'a':'http://127.0.0.1:'+str(m.server_port)+'/v1','b':'http://127.0.0.1:'+str(b.server_port)+'/v1'}),flush=True); time.sleep(150)";
 const fixture=spawn(process.env.COUNSELING_PYTHON||'python3',['-c',script],{env:{...process.env,PYTHONPATH:'src:tests'}});fixture.stderr.on('data',()=>{});let browser;
 try{
  const urls=await new Promise((resolve,reject)=>{fixture.stdout.once('data',d=>resolve(JSON.parse(d.toString())));fixture.once('exit',c=>reject(Error('fixture '+c)));});
  browser=await puppeteer.launch({headless:true,args:['--no-sandbox','--disable-dev-shm-usage']});
  const page=await browser.newPage(),errors=[];page.on('pageerror',e=>errors.push(e.message));await page.setViewport({width:1400,height:950});
  const routed=[];await page.setRequestInterception(true);page.on('request',req=>{
    if(req.method()==='POST'&&req.url().includes('/api/batch_matrix/')){const body=JSON.parse(req.postData());if(body.model_servers){routed.push(body.model_servers);body.model_servers=body.model_servers.map(s=>({...s,url:s.url==='http://192.168.0.57:8002/v1'?urls.b:s.url}));if(body.vllm_url==='http://192.168.0.57:8002/v1')body.vllm_url=urls.b;return req.continue({postData:JSON.stringify(body)});}}
    req.continue();});
  await page.goto(urls.app+'/production');await page.waitForFunction(()=>document.querySelectorAll('#profiles input').length===100&&!document.querySelector('#settings').disabled);
  const set=async(id,value)=>page.$eval('#'+id,(e,v)=>{e.value=v;e.dispatchEvent(new Event('input',{bubbles:true}));},value);
  const setRowLimit=async(id,value)=>page.$eval('#'+id+' .server-limit',(e,v)=>{e.value=v;e.dispatchEvent(new Event('input',{bubbles:true}));},value);
  await page.click('#matrix-clients-none');await page.click('#matrix-clients input[value=Q3cm]');
  await page.click('#matrix-counselors-none');await page.click('#matrix-counselors input[value=P3rs]');
  await page.click('#select-none');await page.$$eval('#profiles input',rows=>rows.slice(0,3).forEach(e=>e.click()));
  for(const [id,value] of [['turns','3'],['fork-turn','2'],['concurrency','1'],['retries','0']])await set(id,value);
  await setRowLimit('model-server-list','1');
  await page.click('#create');await page.waitForFunction(()=>document.querySelector('#routing-status').textContent.includes('호출 대기 1개'));
  assert.ok((await page.$eval('#status',e=>e.textContent)).includes('오류 0'));
  await set('execution-limit','3');await page.click('#apply-concurrency');await page.waitForFunction(()=>document.querySelector('#execution-status').textContent.includes('발화 진행 중 3'));
  await set('execution-limit','1');await page.click('#apply-concurrency');await page.waitForFunction(()=>document.querySelector('#execution-status').textContent.includes('축소 중'));
  await page.click('#pool-editor .server-add');await page.$eval('#pool-editor .server-row:last-child .server-n',e=>{e.value='57';e.dispatchEvent(new Event('input',{bubbles:true}));});
  await page.$eval('#pool-editor .server-row:last-child .server-limit',e=>{e.value='2';e.dispatchEvent(new Event('input',{bubbles:true}));});
  await page.waitForFunction(()=>document.querySelector('#routing-status').textContent.includes('편집 중'));
  await page.click('#apply-servers');await page.waitForFunction(()=>document.querySelector('#status').textContent.includes('성공 세션 9/9'),{timeout:30000});
  assert.equal(await page.$eval('#error',e=>e.hidden),true);
  assert.equal(await page.$$eval('#routing-rows tr',r=>r.length),3);
  await page.reload();await page.waitForFunction(()=>document.querySelector('#status').textContent.includes('성공 세션 9/9'));
  assert.ok((await page.$eval('#pool-editor',e=>e.textContent)).includes(urls.b));
  await page.click('#create');await page.waitForFunction(()=>document.querySelector('#routing-status').textContent.includes('호출 대기 1개'));
  await page.click('#stop');await page.waitForFunction(()=>!document.querySelector('#resume').disabled);
  await page.select('#pool-editor .server-kind','lan');await page.$eval('#pool-editor .server-n',e=>{e.value='57';e.dispatchEvent(new Event('input',{bubbles:true}));});await setRowLimit('pool-editor','2');await set('execution-limit','2');await page.click('#resume');
  await page.waitForFunction(()=>document.querySelector('#status').textContent.includes('성공 세션 9/9'),{timeout:30000});
  assert.ok((await page.$eval('#pool-editor',e=>e.textContent)).includes(urls.b));
  assert.equal(await page.$eval('#pool-editor .server-limit',e=>e.value),'2');
  assert.equal(await page.$eval('#execution-limit',e=>e.value),'2');
  assert.ok(routed.some(rows=>rows.some(s=>s.url==='http://192.168.0.57:8002/v1'&&s.limit===2)));
  await page.click('#pool-editor .server-remove');await page.click('#apply-servers');await page.waitForFunction(()=>!document.querySelector('#error').hidden);
  assert.ok((await page.$eval('#error',e=>e.textContent)).includes('하나 이상'));await page.click('#reset-servers');
  // Migrate the former text list without losing addresses or limits.
  await page.evaluate(a=>{const key='production-settings-v1',d=JSON.parse(localStorage.getItem(key));delete d.serverRows;d.fields['model-server-list']=a+' | 9\nhttp://192.168.0.57:8002/v1 | 4';localStorage.setItem(key,JSON.stringify(d));},urls.a);
  await page.reload();await page.waitForFunction(()=>!document.querySelector('#settings').disabled&&document.querySelectorAll('#model-server-list .server-row').length===2);
  assert.equal(await page.$eval('#execution-limit',e=>e.value),'2');
  assert.equal(await page.$eval('#model-server-list .server-limit',e=>e.value),'9');
  assert.equal(await page.$eval('#model-server-list .server-row:last-child .server-n',e=>e.value),'57');
  await page.click('#model-server-list .server-add');
  const editN=async value=>page.$eval('#model-server-list .server-row:last-child .server-n',(e,v)=>{e.value=v;e.dispatchEvent(new Event('input',{bubbles:true}));},value);
  await editN('256');await page.click('#create');await page.waitForFunction(()=>document.querySelector('#error').textContent.includes('0~255'));
  await editN('57');await page.click('#create');await page.waitForFunction(()=>document.querySelector('#error').textContent.includes('중복'));
  await editN('');await page.reload();await page.waitForFunction(()=>!document.querySelector('#settings').disabled&&document.querySelectorAll('#model-server-list .server-row').length===3);
  assert.equal(await page.$eval('#model-server-list .server-row:last-child .server-n',e=>e.value),'');
  await page.$eval('#model-server-list .server-row:last-child .server-remove',e=>e.click());
  await page.$eval('#routing-panel',e=>e.scrollIntoView());await page.screenshot({path:'/tmp/model-servers-ui.png',fullPage:true});
  await page.setViewport({width:390,height:900});assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+2),false);
  assert.deepEqual(errors,[]);console.log('PASS: all-down wait, live addition, automatic failover, reload persistence, stop/address replacement/resume, mobile');
 }finally{if(browser)await browser.close();fixture.kill();}
})().catch(e=>{console.error(e);process.exit(1);});
