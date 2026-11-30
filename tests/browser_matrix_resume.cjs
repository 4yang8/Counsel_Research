const puppeteer=require(process.env.PUPPETEER_MODULE || '/home2/sjyang114/.npm/_npx/d62b6517736c1e35/node_modules/puppeteer');
const {spawn}=require('child_process'),assert=require('node:assert/strict');
(async()=>{
 const script="from test_lab import fixture; import time; s,m,t=fixture(); print('http://127.0.0.1:'+str(s.server_port),flush=True); time.sleep(120)";
 const fixture=spawn('python3',['-c',script],{env:{...process.env,PYTHONPATH:'src:tests'}});fixture.stderr.on('data',()=>{});let browser;
 try{
  const url=await new Promise((resolve,reject)=>{fixture.stdout.once('data',d=>resolve(d.toString().trim()));fixture.once('exit',c=>reject(Error('fixture '+c)));});
  const options=await fetch(url+'/api/profile_batch/options').then(r=>r.json());
  const group=await fetch(url+'/api/batch_matrix/create',{method:'POST',headers:{'Content-Type':'application/json','X-Gemma-Request':'1'},body:JSON.stringify({
   profile_directory:options.profile_directory,filenames:['gold_ccd_profile_001.json'],clients:['Q3cm'],counselors:['P3rs'],turns:3,fork_turn:2,concurrency:1,retries:0
  })}).then(r=>r.json());
  assert.ok(group.id,JSON.stringify(group));
  browser=await puppeteer.launch({headless:true,args:['--no-sandbox','--disable-dev-shm-usage']});
  const page=await browser.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));
  let state={...group,status:'failed',error:'이미 모든 대화가 완료되었습니다.',can_resume:true};
  await page.setRequestInterception(true);
  page.on('request',request=>{
   if(request.url().includes('/api/batch_matrix/job?'))request.respond({status:200,contentType:'application/json',body:JSON.stringify(state)});
   else request.continue();
  });
  await page.goto(url+'/production');await page.waitForSelector('#jobs option[value="'+group.id+'"]');await page.select('#jobs',group.id);await page.click('#add-job');
  await page.waitForFunction(()=>document.querySelector('[data-field=status]')?.textContent.includes('이미 모든 대화가 완료되었습니다.'));
  assert.equal(await page.$eval('[data-field=resume]',e=>e.disabled),false,'Runtime error must allow resume');
  state={...state,can_resume:false};
  await page.waitForFunction(()=>document.querySelector('[data-field=resume]').disabled);
  state={...state,status:'completed',succeeded:group.total,error:'',can_resume:false};
  await page.waitForFunction(()=>document.querySelector('[data-field=status]')?.textContent.startsWith('완료'));
  assert.equal(await page.$eval('[data-field=resume]',e=>e.disabled),true,'Completed group must not restart');
  assert.deepEqual(errors,[]);console.log('PASS: retryable error enables resume; incomplete/completed groups remain blocked');
 }finally{if(browser)await browser.close();fixture.kill();}
})().catch(e=>{console.error(e);process.exit(1);});
