import {chromium} from "playwright-core";
import AxeBuilder from "@axe-core/playwright";
import {spawn} from "node:child_process";
import {mkdtempSync,rmSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
const dir=mkdtempSync(join(tmpdir(),"research-test-"));
const server=spawn(".venv/bin/python",["-m","uvicorn","api:app","--port","19135","--no-access-log"],{env:{...process.env,DATABASE_PATH:join(dir,"qa.db")},stdio:["ignore","ignore","inherit"]});
process.on("exit",()=>{server.kill();rmSync(dir,{recursive:true,force:true})});
const browser = await chromium.launch({channel:"chrome",headless:true});
try {
 const ctx=await browser.newContext();
 const p=await ctx.newPage();
 const errors=[];
 p.on('pageerror', e=>errors.push(e.message));
 p.setDefaultTimeout(8000);
 for(let n=0;n<100;n++){
   if(server.exitCode!==null)throw Error("test server stopped");
   if(await fetch("http://127.0.0.1:19135/api/health").catch(()=>null))break;
   await new Promise(resolve=>setTimeout(resolve,100));
 }
 await p.goto('http://127.0.0.1:19135');
 const click=s=>p.locator(s).click();
 async function check(stage){
 for(const width of [360,768,1440]){
 await p.setViewportSize({width,height:850});
 assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),stage+' overflow '+width);
 }
 const a=await new AxeBuilder({page:p}).analyze();
 console.log(stage,a.violations.map(v=>[v.id,v.nodes[0].target,v.nodes[0].failureSummary]));
 assert.equal(a.violations.length,0);
 }
 await p.waitForSelector('#topic');
 await check('home');
 await p.fill('#topic','ab');await p.press('#topic','Enter');await p.waitForSelector('[role=alert]');
 await click('.account-avatar');await p.getByText('Create account',{exact:true}).click();
 const email='qa'+Date.now()+'@example.org';
 await p.fill('[autocomplete=name]','Test Person');
 const login=async()=>{await p.fill('[type=email]',email);await p.fill('[type=password]','only-test-pass');await click('.auth-submit');await p.waitForSelector('.auth-submit',{state:'hidden'})};
 await login();
 await p.press('[type=range]','Home');
 await p.fill('#topic','solar photovoltaic efficiency');
 await p.press('#topic','Enter');
 await p.waitForSelector('.report, [role=alert]',{timeout:150000});
 if(await p.locator('[role=alert]').count())throw Error(await p.innerText('[role=alert]'));
 assert(await p.locator('.paper').count()>0);
 await click('.critique summary');
 assert.match(await p.innerText('.critique-body'),/Score/i);
 await check('report');
 const download=p.waitForEvent('download');await click('.download-report');
 const data=await readFile(await (await download).path());
 assert.equal(data.subarray(0,5).toString(),'%PDF-');console.log('pdf bytes',data.length);
 await p.reload();await click('.history-trigger');await click('.history-item');
 await p.waitForSelector('.report');
 await click('.account-avatar');await p.getByText('Sign out').click();
 await p.waitForSelector('.report',{state:'hidden'});
 await click('.history-trigger');await p.waitForSelector('.history-empty');await click('[aria-label="Close history"]');
 await click('.account-avatar');await p.getByText('Log in',{exact:true}).click();await login();
 await click('.history-trigger');await click('.history-item');await p.waitForSelector('.report');
 const guest=await ctx.newPage();
 guest.setDefaultTimeout(8000);
 await guest.goto("http://127.0.0.1:19135");
 await guest.evaluate(()=>{
   localStorage.removeItem("researchmind-session");
   localStorage.setItem("researchmind-guest-history",JSON.stringify([{
     id:"guest-1",topic:"Test report",created_at:new Date().toISOString(),
     report:"Saved report text",feedback:"The AI review is temporarily unavailable.",
     papers:[{title:"Paper",authors:[],url:"https://example.org",year:2023,abstract:"Text",source:"Crossref"}]
   }]));
 });
 let calls=0;
 await guest.route("**/api/review",route=>{
   calls++;
   assert.equal(route.request().postDataJSON().report,"Saved report text");
   return route.fulfill(calls===1 ? {status:429,json:{detail:"Please retry later."}} : {json:{feedback:"Score: 9/10"}});
 });
 const restore=async()=>{
   await guest.reload();
   await guest.click(".history-trigger");
   await guest.click(".history-item");
 };
 await restore();
 const retry=guest.getByRole("button",{name:"Retry feedback"});
 await retry.click();
 await guest.waitForSelector(".critique [role=alert]");
 assert.equal(await guest.innerText(".report"),"Saved report text");
 await retry.click();
 await guest.getByText("Score: 9/10").waitFor();
 await restore();
 assert.match(await guest.textContent(".critique-body"),/Score: 9/);
 assert.equal(await retry.count(),0);
 assert.equal(calls,2);
 assert.deepEqual(errors,[]);console.log('Browser flow passed');
}finally{server.kill();await browser.close()}
