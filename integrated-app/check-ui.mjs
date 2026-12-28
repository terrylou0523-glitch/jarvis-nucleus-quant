import {JSDOM} from 'jsdom'
import {readFileSync} from 'node:fs'
import {gunzipSync} from 'node:zlib'
import app from './dist/preview/index.js'
import assert from 'node:assert/strict'
import test from 'node:test'
import {randomBytes} from 'node:crypto'
const origin='https://jarvis-futu-52q.xtgmdzwtt5.chatgpt.site'
const env={SESSION_KEY:randomBytes(32).toString('hex')}
const real=path=>app.fetch(new Request(origin+path,{headers:{'oai-authenticated-user-id':'offline'}}),env)
const root=await (await real('/')).text()
// The checked-in public sample predates verified close metadata. Supply
// deterministic test flags only for these mock UI checks.
const template=readFileSync('../backend/app/static/index.html','utf8')
function embedded(key){
 const prefix='window.__'+key+'__ = '
 const line=template.split('\n').find(s=>s.trim().startsWith(prefix))
 return JSON.parse(line.trim().slice(prefix.length,-1))
}
const initial=process.env.JARVIS_TEST_SNAPSHOT
 ?JSON.parse(gunzipSync(readFileSync(process.env.JARVIS_TEST_SNAPSHOT)))
 :{meta:embedded('META'),stocks:embedded('STOCKS')}
if(!process.env.JARVIS_TEST_SNAPSHOT){
 Object.assign(initial.meta.full_market_audit,{session_confirmed:true,total_exchange_equities:21,full_market_funnel:{total_evaluated:21}})
 for(const {row} of Object.values(initial.stocks)){
   Object.assign(row,{quote_date:initial.meta.as_of_date,quote_hold:false})
 }
}
const wait=()=>new Promise(resolve=>setImmediate(resolve))
async function simulate(route='',scope='quote:read trade:read',offline=false,multiple=false,earlyScan=false) {
 const dom=new JSDOM(root,{url:origin+'/'+route,runScripts:'outside-only'})
 const w=dom.window,d=w.document
 const el=id=>d.getElementById(id)
 const calls=[],errors=[]
 w.addEventListener('error',e=>errors.push(e.message))
 w.HTMLCanvasElement.prototype.getContext=()=>new Proxy({},{get(){return ()=>({addColorStop(){}})}})
 w.requestAnimationFrame=()=>1; w.cancelAnimationFrame=()=>{}
 w.HTMLElement.prototype.scrollIntoView=()=>{}
 w.fetch=async(path,opts)=>{
  const body=opts?.body?JSON.parse(opts.body):null
  calls.push({path,body})
  if(path==='/snapshot')return offline?Response.json({},{status:502}):Response.json(initial)
  if(path==='/charts')return Response.json(w.__mockCharts||{version:initial.meta.chart_version,charts:{}})
  if(path==='/market')return Response.json({stocks:{},confirmed:false})
  if(path==='/status')return Response.json({scope,csrf:'protected-value',saved:true,renewable:!!scope,until:scope?Date.now()+86400000:null})
  if(path==='/read'){
   assert.equal(opts.headers['X-Jarvis-CSRF'],'protected-value')
   if(body.action==='quote')return Response.json({symbol:body.symbol,snapshot:{name:'Stock',last_price:181.11},bars:[{date:'2026-12-10',close:168.22},{date:initial.meta.as_of_date,close:initial.stocks.KLAC.row.price*2}]})
   if(body.action==='accounts'&&multiple)return Response.json({accounts:[{label:'•••• 1234',key:'first'},{label:'•••• 9876',key:'second'}]})
   if(body.action==='accounts')return Response.json({accounts:[{label:'•••• 1234',key:'mock-handle'}]})
   if(body.action==='portfolio')return Response.json({accountRef:'opaque',funds:{total_assets:10000,currency:'USD'},positions:[
    {code:'US.AAPL',currency:'USD',qty:2,side:'LONG',nominal_price:321,cost_price:200,market_val:642},
    {code:'US.KLAC',currency:'USD',qty:1,side:'SHORT',cost_price:145},
    {code:'HK.00700',currency:'HKD',qty:100,side:'LONG',cost_price:611}
   ]})
  }
  throw Error('Unexpected path '+path)
 }
 w.eval(await (await real('/app.js')).text())
 const main=await (await real('/main.js')).text()
 const append=d.body.append.bind(d.body)
 d.body.append=child=>{append(child);if(child.src===origin+'/main.js'){try{w.eval(main);child.onload()}catch(e){console.error(e.stack);throw e}}}
 w.eval(await (await real('/boot.js')).text())
 if(earlyScan)el(typeof earlyScan==='string'?earlyScan:'nav-scan').click()
 await wait()
 assert.deepEqual(errors,[])
 return {dom,w,d,el,calls,errors}
}
test('main 5-tab navigation, account query, selected local positions, risk, stock and quote return',async(t)=>{
 const {w,d,el,calls,errors}=await simulate()
 t.after(()=>w.close())
 assert.equal(el('loading'),null)
 assert.ok(el('nucleus-canvas'))
 assert.equal(d.querySelectorAll('.dock-btn').length,5)
 assert.deepEqual(calls.map(o=>o.path),['/snapshot'])
 for(const id of ['nav-auto','nav-scan','nav-stock','nav-core','nav-my'])el(id).click()
 await wait()
 assert.deepEqual(errors,[])
 assert.ok(el('broker-slot')?.contains(el('broker-panel')))
 assert.equal(el('connect').hidden,true)
 assert.match(el('connectionInfo').textContent,/同一 Jarvis 帳戶重開.*自動續期.*預計有效至/)
 assert.match(el('disconnect').textContent,/所有裝置/)
 assert.equal(el('statusRetry').hidden,true)
 assert.equal(el('accountActions').hidden,false)
 assert.match(el('coverage').textContent,/有效篩選/)
 el('accounts').click();await wait()
 assert.equal(el('account').value,'mock-handle')
 el('portfolio').requestSubmit();await wait()
 assert.match(el('portfolioData').textContent,/321\.00/)
 assert.equal(d.querySelectorAll('.pick').length,1)
 assert.ok(!w.localStorage.getItem('jarvis_user_portfolio_v3'))
 d.querySelector('.pick input').click()
 d.querySelector('.add button').click()
 const pf=JSON.parse(w.localStorage.getItem('jarvis_user_portfolio_v3'))
 assert.equal(pf.positions.length,1)
 assert.equal(pf.positions[0].ticker,'AAPL')
 assert.equal(pf.positions[0].avg_cost_basis,200)
 assert.equal(pf.positions[0].current_stop_loss,184)
 assert.doesNotMatch(JSON.stringify(pf),/mock-handle|00700|1234|KLAC/)
 assert.match(el('jarvis-scroll').textContent,/AAPL/);el('my-sub-shield').click()
 assert.match(el('jarvis-scroll').textContent,/風控盾狀態/)
 el('my-sub-futu').click()
 el('portfolio').requestSubmit();await wait()
 assert.equal(d.querySelectorAll('.pick').length,0)
 el('symbol').value='KLAC'
 el('search').requestSubmit();await wait()
 const price=initial.stocks.KLAC.row
 if(price.quote_hold || price.quote_date!==initial.meta.as_of_date){
   assert.match(el('result').textContent,/暫無可核實嘅 Jarvis 收市參考/)
   assert.doesNotMatch(el('result').textContent,/差距超過/)
 }else assert.match(el('result').textContent,/差距超過/)
 el('dossier').click()
 assert.equal(el('dd-select').value,'KLAC')
 el('dd-futu').click();await wait()
 assert.equal(el('symbol').value,'KLAC')
 assert.equal(calls.at(-1).body.symbol,'US.KLAC')
 assert.ok(el('portfolioData').textContent.includes('321.00'))
 assert.deepEqual(errors,[])
})
test('public entry fragment, no auto-query and both read-only buttons ready',async()=>{
 const {el,calls,w}=await simulate('#futu=NVDA','')
 assert.equal(el('symbol').value,'NVDA')
 assert.equal(el('connectProof').value,'protected-value')
 assert.match(el('connectionInfo').textContent,/加密保存授權/)
 assert.equal(el('both').disabled,false)
 assert.equal(el('accountActions').hidden,true)
 assert.equal(w.location.hash,'')
 assert.deepEqual(calls.map(x=>x.path),['/status','/snapshot'])
 w.close()
})
test('OAuth callback routes to My Holdings and strips login status',async()=>{
 const {el,w}=await simulate('?auth=ok','quote:read')
 assert.equal(el('accountActions').hidden,true)
 assert.match(el('notice').textContent,/授權完成/)
 assert.equal(w.location.search,'')
 w.close()
})
test('broker remains available when research feed is offline',async()=>{
 const {el,w}=await simulate('','',true)
 assert.match(el('loading').textContent,/未能載入/)
 assert.ok(el('both'))
 w.close()
})
test('public client JSON export and authenticated local restore keep date, stops, cost, shares and current records',async()=>{
 const prev=template
 const dom=new JSDOM(prev.split('  <script>')[0]+'</body></html>',{url:'https://terrylou0523-glitch.github.io/jarvis-nucleus-quant/',runScripts:'outside-only'})
 const w=dom.window,d=w.document
 const data=JSON.parse(JSON.stringify(initial.meta.portfolio))
 data.positions=[{ticker:'AAPL',is_open:1,entry_date:'2024-08-11',shares_held:3.5,position_id:1,initial_stop_loss:153.3,current_stop_loss:210.01,avg_cost_basis:177.78,current_price:289.22,company_name:'Apple',gics_sector:'Tech'},
 {ticker:'NVDA',is_open:1,entry_date:'2025-04-18',shares_held:1,position_id:2,initial_stop_loss:80,current_stop_loss:90,avg_cost_basis:110,current_price:126,company_name:'Nvidia',gics_sector:'Tech'}]
 const key='jarvis_user_portfolio_v3'
 w.localStorage.setItem(key,JSON.stringify(data))
 w.HTMLCanvasElement.prototype.getContext=()=>new Proxy({},{get(){return ()=>({addColorStop(){}})}})
 w.requestAnimationFrame=()=>1;w.cancelAnimationFrame=()=>{}
 w.HTMLElement.prototype.scrollIntoView=()=>{}
 let blob
 w.Blob=Blob
 w.URL.createObjectURL=b=>{blob=b;return 'blob:test'}
 w.HTMLAnchorElement.prototype.click=function(){}
 w.eval(prev.split('  <script>')[1].split('</script>')[0])
 d.getElementById('nav-my').click()
 d.getElementById('export-local').click()
 const file=JSON.parse(await blob.text())
 assert.equal(file.positions.length,2)
 assert.deepEqual(Object.keys(file.positions[0]).sort(),['cost','date','initial','qty','stop','ticker'])
 const next=await simulate('#futu','')
 next.w.confirm=()=>true
 next.el('my-sub-holdings').click()
 const importRows=async b=>{
  const input=next.el('restore-local')
  Object.defineProperty(input,'files',{configurable:true,value:[b]})
  input.dispatchEvent(new next.w.Event('change'))
  await wait()
 }
 const first={...file.positions[1],qty:5,cost:98.75}
 await importRows(new Blob([JSON.stringify({...file,positions:[first]})]))
 await importRows(blob)
 const result=JSON.parse(next.w.localStorage.getItem(key))
 assert.equal(result.positions.length,2)
 const apple=result.positions.find(p=>p.ticker==='AAPL')
 assert.equal(apple.shares_held,3.5)
 assert.equal(apple.avg_cost_basis,177.78)
 assert.equal(apple.current_stop_loss,210.01)
 assert.equal(apple.initial_stop_loss,153.3)
 assert.equal(apple.entry_date,'2024-08-11')
 assert.equal(result.positions.find(p=>p.ticker==='NVDA').shares_held,5)
 assert.deepEqual(next.calls.map(x=>x.path),['/status','/snapshot'])
 assert.deepEqual(next.errors,[])
 w.close();next.w.close()
})

test('multiple accounts require a choice before any balance or position lookup',async()=>{
 const {w,el,calls,errors}=await simulate('#futu','quote:read trade:read',false,true)
 try {
  el('accounts').click();await wait()
  assert.equal(el('account').value,'')
  assert.equal(el('account').required,true)
  assert.equal(el('account').options.length,3)
  el('portfolio').requestSubmit();await wait()
  assert.equal(calls.filter(x=>x.body?.action==='portfolio').length,0)
  el('account').value='second'
  el('account').dispatchEvent(new w.Event('change'))
  el('portfolio').requestSubmit();await wait()
  assert.deepEqual(calls.filter(x=>x.body?.action==='portfolio').map(x=>x.body.key),['second'])
  assert.deepEqual(errors,[])
 } finally {w.close()}
})
test('read-only live risk, USD capital opt-in, stop alert and confirmed reconciliation',async()=>{
 const {el,w,d,errors}=await simulate('#futu')
 try{
   const orig=w.fetch;w.confirm=()=>true
   const stock=initial.stocks.AAPL.row
   const pos={code:'US.AAPL',qty:10,side:'LONG',currency:'USD',cost_price:400,nominal_price:338.45}
   let positions=[pos],accountRef='opaque-one'
   const funds={currency:'USD',total_assets:10000}
   w.fetch=(path,opt)=>path==='/read'&&JSON.parse(opt.body).action==='portfolio'?Response.json({funds,positions,accountRef}):orig(path,opt)
   el('accounts').click();await wait()
   const check=async()=>{el('my-sub-futu').click();el('portfolio').requestSubmit();await wait()}
   const pf=()=>JSON.parse(w.localStorage.getItem('jarvis_user_portfolio_v3'))
   const apply=()=>{d.querySelector('.pick input').click();d.querySelector('.add button').click()}
   await check()
   assert.match(el('portfolioData').textContent,/3.20%/)
   assert.equal(pf(),null)
   el('use-equity').click();apply()
   assert.equal(pf().risk_manager.account_equity,10000)
   assert.match(el('hdr-heat-pill').textContent,/3.2%/)
   el('my-sub-shield').click()
   if(stock.quote_hold || stock.quote_date!==initial.meta.as_of_date){
     assert.match(el('jarvis-scroll').textContent,/止蝕狀態不明/)
     assert.doesNotMatch(el('jarvis-scroll').textContent,/已觸及止蝕價/)
   }else if(stock.price<=368)assert.match(el('jarvis-scroll').textContent,/已觸及止蝕價/)
   accountRef='another';await check()
   assert.equal(d.querySelectorAll('.pick').length,0)
   assert.equal(el('use-equity').disabled,true)
   accountRef='opaque-one';pos.cost_price=310;pos.qty=6
   await check();apply()
   assert.equal(pf().positions[0].shares_held,6)
   assert.equal(pf().positions[0].current_stop_loss,368)
   positions=[];await check()
   assert.equal(pf().positions[0].is_open,1)
   apply();assert.equal(pf().positions[0].is_open,0)
   assert.deepEqual(errors,[])
 }finally{w.close()}
})
test('storage denial is explicit and retryable',async()=>{
 const {el,w,d}=await simulate('#futu')
 try{
   const orig=w.Storage.prototype.setItem
   w.Storage.prototype.setItem=()=>{throw Error('quota')}
   el('accounts').click();await wait();el('portfolio').requestSubmit();await wait()
   d.querySelector('.pick input').click();d.querySelector('.add button').click()
   assert.match(el('jarvis-scroll').textContent,/未能儲存/)
   assert.doesNotMatch(el('jarvis-scroll').textContent,/本機已處理/)
   w.Storage.prototype.setItem=orig
   el('retry-save').click()
   assert.ok(w.localStorage.getItem('jarvis_user_portfolio_v3'))
 } finally { w.close() }
})
test('Gemini key is not loaded without opt-in and can be removed',async()=>{
 const {w,el}=await simulate('#futu')
 try{
   const key='jarvis_gemini_key_v1'
   w.localStorage.setItem(key,'dummy')
   el('my-sub-holdings').click()
   el('btn-futu-import').click()
   assert.equal(el('futu-api-key').value,'')
   assert.equal(el('remember-gemini').checked,false)
   el('forget-gemini').click()
   assert.equal(w.localStorage.getItem(key),null)
 }finally{w.close()}
})
function strategyPage(d,name='main'){
 d.getElementById('nav-auto').click()
 if(name!=='main')d.querySelector('[data-asub="'+name+'"]').click()
 assert.equal(d.querySelector('[data-asub][aria-pressed="true"]').dataset.asub,name)
}
function moreAnalysis(d,mode){
 const trigger=d.getElementById('scan-more')
 assert.equal(trigger.getAttribute('aria-expanded'),'false')
 trigger.click()
 const area=d.getElementById('scan-other')
 assert.equal(area.hidden,false)
 assert.equal(trigger.getAttribute('aria-expanded'),'true')
 d.getElementById('eng-'+mode).click()
 assert.equal(d.getElementById('scan-other').hidden,true)
 assert.equal(d.getElementById('scan-more').getAttribute('aria-pressed'),'true')
}

test('scenario and strategy tabs render without activating any broker reads',async()=>{
 const {w,d,el,calls,errors}=await simulate()
 try{
   el('nav-stock').click();el('dd-sub-chart').click();await wait()
   assert.ok(el('sl-hurdle')||el('jarvis-scroll').textContent.includes('核實'))
   el('nav-auto').click();d.querySelector('[data-asub="lab"]').click()
   assert.ok(el('jarvis-scroll').textContent.includes('策略對照'))
   assert.equal(calls.filter(c=>c.path==='/read').length,0)
   assert.deepEqual(errors,[])
 }finally{w.close()}
})

test('research selector, business evidence and private stress never call the broker',async()=>{
 const {w,d,el,calls,errors}=await simulate()
 try {
   el('nav-stock').click(); el('dd-sub-biz').click()
   if(initial.meta.full_market_audit.lab)assert.ok(el('price-drivers'))
   strategyPage(d,'holdings')
   const selector=el('research-strategy')
   assert.equal(selector.options.length,Object.keys(initial.meta.system_portfolios).length)
   if(initial.meta.system_portfolios.BLEND_HALF){
     selector.value='BLEND_HALF'
     selector.dispatchEvent(new w.Event('change'))
     assert.equal(el('research-strategy').value,'BLEND_HALF')
     d.querySelector('[data-asub="lab"]').click()
     assert.ok(el('paired-review'))
     assert.match(el('jarvis-scroll').textContent,/弱市半額/)
   }
   el('nav-my').click();el('my-sub-shield').click()
   assert.ok(el('shared-risk'))
   await wait(); await wait()
   assert.equal(calls.filter(c=>c.path==='/read').length,0)
   assert.deepEqual(errors,[])
 }finally{w.close()}
})
test('regime research separates ETF holdout and paper stocks, no broker read',async()=>{
 const {w,d,el,calls,errors}=await simulate()
 try {
   if(initial.meta.full_market_audit.market_signal){
     assert.doesNotMatch(el('market-route').textContent,/ETF 模擬目標/)
     el('nav-auto').click()
     d.querySelector('[data-asub="lab"]').click()
     assert.match(el('regime-study').textContent,/ETF 模擬目標/)
     assert.match(el('regime-study').textContent,/未達 20% 目標/)
     assert.match(el('regime-study').textContent,/12.84%/)
     assert.equal(el('regime-study').querySelectorAll('tbody tr').length,10)
   }
   el('nav-my').click();el('my-sub-shield').click()
   assert.equal(d.querySelectorAll('[data-regime]').length,3)
   for(const mode of ['BEAR_DEFENSIVE','BULL_CONFIRMED','AUTO']){
     d.querySelector('[data-regime="'+mode+'"]').click()
     assert.ok(d.querySelector('[data-regime="'+mode+'"]').classList.contains('btn-gold'))
   }
   await wait()
   assert.equal(calls.filter(c=>c.path==='/read').length,0)
   assert.deepEqual(errors,[])
 }finally{w.close()}
})

function mockClose(w, side) {
  const meta=w.__META__, day=meta.as_of_date
  // This fixture replaces the published batch and has no live schedule.
  delete meta.scan_health
  const signal={rule:'E',day,side,close:side==='BULL'?105:95,sma200:100}
  Object.assign(meta.risk_dashboard.regime,{
    signal,market_side:side,regime_verified:true,new_entries_allowed:true,
    max_gross_exposure_pct:side==='BEAR'?25:100,risk_multiplier:side==='BEAR'?.5:1,
    natural_regime:side==='BULL'?'BULL_CONFIRMED':'BEAR_DEFENSIVE',
  })
  const a=meta.full_market_audit
  Object.assign(a,{market_signal:signal,market_side:side,quote_reference_session:day,
    ranking_ready:true,entry_ready:false,eligible_reports:1,session_confirmed:true,intraday:null,
    strategy_candidates:{side,day,by_mode:{
      VALUE:['HIGH','RISK','OLD','EXIT','TRIM','PREF-PH'],VALUE_MOMENTUM:['HIGH'],
      BLEND_FIXED:['MED','LOW'],BLEND_FULL:['MED','LOW'],BLEND_CASH:['MED','LOW'],
      GARP:['MED','LAG','STOP','BAD','PENDING','STALE'],QUALITY_GROWTH:['ZZZ','AAA','TEST'],
    }}})
  for(const t of new Set(Object.values(a.strategy_candidates.by_mode).flat())){
    w.__STOCKS__[t]={row:{ticker:t,name:t,price:24,stop:t==='STOP'?25:19,
      quote_date:t==='OLD'?'2000-01-01':day,gate:'PASS',quote_hold:t==='STALE',
      financial_hold:t==='PENDING',trade_hold:t==='BAD',supplement:t==='LAG'?'extra':null,
      regime_hold:false,defensive_ok:t!=='RISK',action:t==='EXIT'?'EXIT_OVERVALUED_FULL':t==='TRIM'?'TRIM_50_PERCENT':'HOLD_MONITOR',
      spread_verified:t==='HIGH',cost_source:t==='HIGH'?'TIMED':'ASSUMPTION',
      research_action:['RISK','HIGH'].includes(t)?'STRONG_BUY':undefined,
      res_score:({RISK:78,HIGH:77,MED:68,LOW:94})[t]||56,sector:'Tech',rs:65,mcap:2000000000}}
  }
  delete w.__STOCKS__.TEST.row.quote_date
  return a
}
const priorityCodes=d=>Array.from(d.querySelectorAll('.priority-pick'),b=>b.dataset.openTicker)
test('auto ranking uses the verified side, collapses repeated budgets and separates observation from orders',async()=>{
 const {w,d,el,calls,errors}=await simulate()
 try{
   for(const side of ['BEAR','BULL']){
     const a=mockClose(w,side)
     el('nav-scan').click()
     const want=['HIGH','MED','LOW','AAA','ZZZ']
     if(side==='BULL')want.unshift('RISK')
     assert.deepEqual(priorityCodes(d),want)
     assert.equal(el('priority-route').dataset.side,side)
     assert.match(el('priority-route').textContent,/只供觀察/)
     assert.equal(d.querySelector('[data-open-ticker="MED"]').dataset.tier,'1')
     assert.equal(d.querySelector('[data-open-ticker="LOW"]').dataset.tier,'2')
     const q=el('scr-search'); q.value='aaa'; q.dispatchEvent(new w.Event('input'))
     assert.deepEqual(priorityCodes(d),['AAA'])
     el('clear-priority').click();assert.deepEqual(priorityCodes(d),want)
     a.strategy_candidates.day='2001-01-01'
     el('nav-scan').click();assert.deepEqual(priorityCodes(d),[])
     assert.match(el('jarvis-scroll').textContent,/未同步/)
   }
   const a=mockClose(w,'BEAR')
   a.ranking_ready=false
   a.groups={VALUE_DISCOVERY:{remaining:2,company_scored:893,companies:994,company_fraction:893/994}}
   a.coverage_target=.9
   a.quote_recovery=null
   el('nav-scan').click(); assert.deepEqual(priorityCodes(d),[])
   assert.match(el('jarvis-scroll').textContent,/價值組最少欠 2 份評分（已評 893 \/ 994 間公司）/)
   a.ranking_ready=true
   w.__META__.risk_dashboard.regime.regime_verified=false
   el('nav-scan').click();assert.match(el('priority-route').textContent,/待核實/)
   assert.deepEqual(priorityCodes(d),[])
   assert.deepEqual(errors,[])
   assert.ok(!calls.some(x=>x.path==='/read'))
 }finally{w.close()}
})

test('returning via the dock restores scan priorities and uses the close, not the manual risk trial',async()=>{
 const {w,d,el,errors}=await simulate()
 try{
   el('nav-my').click();el('my-sub-shield').click()
   d.querySelector('[data-regime="BULL_CONFIRMED"]').click(); await wait()
   el('nav-scan').click();moreAnalysis(d,'value')
   assert.equal(el('eng-value').getAttribute('aria-pressed'),'true')
   mockClose(w,'BEAR')
   el('nav-scan').click()
   assert.equal(el('eng-priority').getAttribute('aria-pressed'),'true')
   assert.equal(el('hdr-regime-pill').textContent,'熊市防守')
   assert.ok(!priorityCodes(d).includes('RISK'))
   assert.deepEqual(errors,[])
 }finally{w.close()}
})

test('published watchlist opens the actual dossier, preserves automatic priority on back and avoids brokerage reads',async()=>{
 const {w,d,el,calls,errors}=await simulate()
 try{
   el('nav-scan').click()
   const codes=priorityCodes(d)
   const a=w.__META__.full_market_audit
   if(a.strategy_candidates && a.ranking_ready && a.market_signal){
     console.log('Published auto ranking',a.quote_reference_session,a.market_side,codes.join(' '))
     const data=new Set(Object.values(a.strategy_candidates.by_mode).flat())
     assert.ok(codes.every(t=>data.has(t)))
     assert.equal(codes.length,new Set(codes).size)
     assert.ok(codes.every(t=>a.market_side!=='BEAR'||w.__STOCKS__[t].row.defensive_ok))
     if(codes.length){
       d.querySelector('.priority-pick').click()
       assert.ok(el('dd-back'))
       el('dd-back').click();assert.deepEqual(priorityCodes(d),codes)
     }
   }
   assert.deepEqual(errors,[]);assert.ok(!calls.some(x=>x.path==='/read'))
 }finally{w.close()}
})

test('a scan tap while snapshot is loading opens priorities when the data arrives',async()=>{
 const {w,el,calls}=await simulate('','quote:read',false,false,true)
 try{
   assert.equal(el('eng-priority').getAttribute('aria-pressed'),'true')
   assert.ok(el('priority-route'))
   assert.deepEqual(calls.map(c=>c.path),['/snapshot'])
 }finally{w.close()}
})

test('net return comparison starts with the longer record, handles all costs locally and preserves active strategy', async()=>{
  const {w,d,el,calls,errors}=await simulate()
  try {
    strategyPage(d,'holdings')
    const official=el('research-strategy').value
    d.querySelector('[data-asub="lab"]').click()
    assert.equal(el('lab-study').open,false)
    el('lab-study').querySelector('summary').click()
    const root=el('study-review'),summary=el('study-results')
    assert.ok(root)
    const select=(name,index)=>{
      const control=el(name)
      control.selectedIndex=index
      control.dispatchEvent(new w.Event('change'))
    }
    const net=()=>root.querySelector('.study-cagr').textContent
    assert.equal(el('study-model').value,'P10')
    assert.equal(net(),'25.81%')
    assert.match(el('p10-horizons').textContent,/112 \/ 241/)
    assert.match(el('p10-horizons').textContent,/19.35%.*10.03%/s)
    assert.match(el('p10-horizons').textContent,/2000-09 至 2010-08/)
    assert.equal(el('p10-horizons').querySelectorAll('table:first-of-type tbody tr').length,6)
    el('p10-horizons').open=true
    el('p10-early').open=true
    assert.match(summary.textContent,/163 \/ 325/)
    assert.match(summary.textContent,/36.70%/)
    assert.match(summary.textContent,/42.37%.*40% 上限/)
    root.querySelector('[data-study-fee="50"]').click()
    assert.equal(net(),'23.39%')
    assert.match(el('p10-horizons').textContent,/89 \/ 241/)
    assert.ok(el('p10-horizons').open && el('p10-early').open)
    assert.equal(el('study-annual').open,false)
    assert.match(el('p10-early').textContent,/4.11%.*69.10%/s)
    assert.equal(el('p10-early').querySelectorAll('tbody tr').length,3)
    select('study-period',3)
    assert.match(summary.textContent,/不足三年/)
    assert.match(el('p10-horizons').textContent,/期數不足/)
    assert.doesNotMatch(el('p10-horizons').textContent,/十年期達標/)
    root.querySelector('[data-study-fee="25"]').click()
    assert.equal(net(),'36.85%')
    assert.match(el('p10-early').textContent,/6.02%.*64.36%/s)
    select('study-period',4)
    assert.equal(net(),'23.34%')
    assert.match(el('p10-horizons').textContent,/15 \/ 24/)
    select('study-period',5)
    assert.equal(net(),'15.24%')
    assert.doesNotMatch(summary.innerHTML,/NaN|undefined|Infinity/)
    select('study-model',[...el('study-model').options].findIndex(k=>k.value==='C06-50'))
    assert.equal(el('study-model').value,'C06-50')
    assert.equal(el('p10-horizons'),null)
    assert.equal(el('study-annual').open,false)
    el('study-annual').open=true
    assert.equal(net(),'7.92%')
    assert.match(summary.textContent,/21 \/ 228/)
    assert.equal(root.querySelector('button[aria-pressed="true"]').dataset.studyFee,'25')
    select('study-period',1)
    assert.equal(net(),'−0.49%')
    assert.equal(el('study-annual').open,true)
    select('study-period',2)
    assert.equal(net(),'28.26%')
    assert.match(summary.textContent,/跨期驗證未通過/)
    root.querySelector('[data-study-fee="10"]').click()
    assert.equal(net(),'30.33%')
    const before=calls.length
    for(let i=0;i<el('study-model').options.length;i++){
      select('study-model',i)
      assert.equal(el('study-period').selectedIndex,0)
      for(let j=0;j<el('study-period').options.length;j++){
        select('study-period',j)
        for(const cost of root.querySelectorAll('button[data-study-fee]:not([disabled])')){
          cost.click()
          assert.equal(cost.getAttribute('aria-pressed'),'true')
          assert.equal(root.querySelectorAll('[aria-pressed=true]').length,1)
          assert.doesNotMatch(summary.innerHTML,/NaN|undefined|Infinity/)
          assert.ok(summary.querySelector('svg[role=img]').getAttribute('aria-label'))
          assert.equal(summary.querySelectorAll('polyline').length,2)
          const fiscalYears=summary.querySelectorAll('#study-annual tbody tr').length
          assert.ok(fiscalYears>=2)
          for(const p of summary.querySelectorAll('polyline')){
            assert.equal(p.getAttribute('points').split(' ').length,4*fiscalYears+1)
          }
        }
      }
    }
    assert.equal(el('research-strategy').value,official)
    assert.equal(calls.length,before)
    assert.equal(calls.filter(c=>c.path==='/read').length,0)
    assert.deepEqual(errors,[])
  } finally { w.close() }
})

test('P10 is a separate preview with full-market coverage, a comparison shortcut and no broker calls',async()=>{
 const {w,d,el,errors,calls}=await simulate()
 try{
  el('nav-scan').click()
  assert.equal(el('p10-track'),null)
  const baseline=priorityCodes(d)
  const meta=w.__META__, snap=meta.full_market_audit
  const symbol=Object.keys(w.__STOCKS__)[0]
  snap.p10={version:'P10-20261214',day:meta.as_of_date,index:{bull:false,close:100,distance:-.02},ready:true,
    shortlist:[{rank:1,ticker:symbol,price:51.5,momentum:.36},{rank:2,ticker:'ABC<',price:1,momentum:.9}],
    preview:{SPY:.25},coverage:{inspected:7953,domestic:4399,priced:4288,missing_cap:111},assessed:500,
    size:500,qualified:26,missing:[],short_history:['AB'],issues:[],forward:{fills:0}}
  strategyPage(d,'lab')
  let card=el('p10-track')
  assert.ok(!card.open)
  assert.equal(card.querySelector('summary').textContent,'P10 模擬追蹤')
  assert.equal(el('lab-study').open,false)
  assert.equal(card.querySelectorAll('.p10-ranks b').length,1)
  assert.match(card.querySelector('.p10-brief').textContent,/只供觀察/)
  assert.match(card.querySelector('.p10-brief').textContent,/[+]36.00%/)
  assert.ok(card.querySelector('.p10-brief').textContent.includes(symbol))
  assert.doesNotMatch(card.querySelector('.p10-brief').textContent,/ABC</)
  card.querySelector('summary').click()
  assert.ok(card.open)
  assert.match(card.textContent,/熊市防守/)
  assert.match(card.textContent,/25% SPY/)
  assert.match(card.textContent,/42.37%.*40% 上限/)
  assert.match(card.textContent,/7,953/)
  assert.match(card.textContent,/未有模擬成交/)
  assert.equal(card.querySelectorAll('tbody tr').length,1)
  assert.equal(card.querySelectorAll('td small').length,0)
  assert.equal(d.querySelector('.priority-pick'),null)
  el('p10-review').click()
  assert.equal(el('lab-study').open,true)
  assert.equal(el('study-model').value,'P10')
  assert.equal(el('study-review').querySelector('.study-cagr').textContent,'25.81%')
  assert.equal(d.querySelectorAll('#p10-track').length,1)
  Object.assign(snap.p10,{index:{bull:true,close:102,distance:.02},preview:{[symbol]:.1}})
  strategyPage(d,'lab')
  card=el('p10-track')
  assert.match(card.textContent,/牛市動能/)
  assert.equal(card.querySelectorAll('td small').length,1)
  card.querySelector('summary').click()
  card.querySelector('[data-p10-open]').click()
  assert.ok(el('dd-back'))
  el('dd-back').click()
  assert.equal(el('p10-track').open,true)
  assert.equal(d.querySelector('[data-asub="lab"]').getAttribute('aria-pressed'),'true')
  el('nav-scan').click()
  assert.deepEqual(priorityCodes(d),baseline)
  Object.assign(snap.p10,{issues:['COVERAGE'],ready:false,sources:{limited:true}})
  strategyPage(d,'lab')
  assert.match(el('p10-track').textContent,/報價限流/)
  assert.ok(!el('p10-track').querySelector('.p10-ranks'))
  assert.match(el('p10-track').querySelector('.p10-brief').textContent,/排名待核/)
  assert.equal(el('p10-track').querySelectorAll('td small').length,0)
  Object.assign(snap.p10,{recheck:{match:false},forward:{fills:1,first:'2026-08-31',through:meta.as_of_date,
    positions:{SPY:.25},exposure:.25,net:.035,drawdown:.025,spy:.012,skipped:1}})
  strategyPage(d,'lab')
  assert.match(el('p10-track').textContent,/短債 75.00%/)
  assert.match(el('p10-track').textContent,/複核有差異/)
  assert.match(el('p10-track').textContent,/扣費累積 3.50%/)
  assert.match(el('p10-track').textContent,/已錯過 1 次/)
  snap.p10.day='1985-01-01'
  strategyPage(d,'lab')
  assert.match(el('p10-track').textContent,/未有同日數據/)
  assert.equal(el('p10-track').querySelectorAll('tbody tr').length,0)
  assert.ok(!calls.some(x=>x.path==='/read'))
  assert.deepEqual(errors,[])
 }finally{w.close()}
})

test('P10 explanations, every ranked page and ticker lookup stay on the frozen close and make no requests',async()=>{
 const {w,d,el,errors,calls}=await simulate()
 try{
  const meta=w.__META__,a=meta.full_market_audit,stock=Object.keys(w.__STOCKS__)[0]
  const obs=meta.as_of_date+'T21:30:00Z',coverage={digest:'evidence',inspected:501,domestic:501,priced:501}
  const entries=Array.from({length:500},(_,i)=>{
   const t=i===0?stock:'X'+String(i+1).padStart(3,'0')
   return [t,{price:100,momentum:.5-i/1000,cap_rank:i+1,rank:i<22?i+1:undefined,
     reason:i<22?'PASS':i===22?'HIGH':'SHORT_HISTORY',name:i===0?'<svg onload=alert(1)>':t,ex_best:.2,vs_high:i===22?-.16:-.1}]
  })
  const list=entries.slice(0,20).map(([ticker,r])=>({...r,ticker}))
  const view={version:'P10-20261214',day:meta.as_of_date,observed:obs,digest:coverage.digest,stocks:Object.fromEntries(entries),outside:{SIZE:['EXTRA']}}
  a.p10={version:view.version,day:view.day,observed:obs,coverage,index:{bull:false,close:3000,distance:-.06},issues:[],
    ready:true,shortlist:list,assessed:500,size:500,qualified:22,short_history:[],forward:{fills:0}}
  a.p10_lookup=view
  strategyPage(d,'lab')
  const card=el('p10-track')
  card.querySelector('summary').click()
  const total=calls.length
  const query=t=>{
   el('p10-symbol').value=t
   el('p10-find').dispatchEvent(new w.Event('submit',{cancelable:true}))
   return el('p10-result').textContent
  }
  assert.match(query('us.x021'),/第 21 名/)
  assert.match(query('x023'),/低於 252 日/)
  assert.match(query('x024'),/歷史不足/)
  assert.match(query('extra'),/未入首 500/)
  assert.match(query('none'),/查無紀錄/)
  assert.match(query('bad<svg>'),/請輸入/)
  assert.ok(query(stock).includes('<svg onload=alert(1)>'))
  assert.equal(el('p10-result').querySelector('svg'),null)
  assert.ok(card.querySelector('[data-page="-1"]').disabled)
  card.querySelector('[data-page="1"]').click()
  assert.ok(card.querySelector('[data-page="1"]').disabled)
  assert.equal(card.querySelectorAll('tbody tr').length,2)
  assert.equal(card.querySelector('tbody tr td').textContent,'21')
  const why=card.querySelector('button.p10-why')
  why.click()
  assert.match(card.querySelector('.p10-info').textContent,/扣除最大升幅日/)
  assert.equal(why.getAttribute('aria-expanded'),'true')
  why.click()
  assert.ok(!card.querySelector('.p10-info'))
  card.querySelector('[data-page="-1"]').click()
  assert.equal(card.querySelectorAll('tbody tr').length,20)
  assert.equal(calls.length,total)
  a.p10.recheck={match:false,issues:[],decisions_match:true,ranking_match:true,index_match:true,issuer_session:view.day}
  strategyPage(d,'lab')
  assert.match(el('p10-track').textContent,/全部 22 個排名同市況不變/)
  assert.match(el('p10-track').textContent,/同日已核實嘅 SEC/)
  Object.assign(a.p10.recheck,{inspected:502,decisions_match:false,scope_changes:[
   {ticker:'EXTRA',cap_before:null,cap_after:99,status_after:'FILTERED'},
   {ticker:'X500',cap_before:500,cap_after:null,status_after:null},
   {ticker:'<svg onload=alert(1)>',cap_before:50,cap_after:null}
  ]})
  strategyPage(d,'lab')
  assert.match(el('p10-track').textContent,/首 500 隻名單或篩選結果有變。全部 22 個排名同市況不變/)
  assert.match(el('p10-track').textContent,/今次重掃 502 條/)
  assert.match(el('p10-track').textContent,/EXTRA 進入市值首 500/)
  assert.match(el('p10-track').textContent,/X500 退出市值首 500/)
  assert.equal(el('p10-track').querySelector('svg[onload]'),null)
  assert.match(query('extra'),/市值未入首 500.*同日重掃時，進入市值首 500，排第 99 名，未通過個股條件/s)
  assert.match(query('x500'),/原排第 500 名/)
  a.p10.recheck.rank_changes=[{ticker:'X021',before:21,after:22}]
  a.p10.recheck.ranking_match=false
  strategyPage(d,'lab')
  assert.match(el('p10-track').textContent,/複核有差異/)
  assert.match(query('x021'),/觀察排名由第 21 名變為第 22 名/)
  assert.doesNotMatch(el('p10-track').textContent,/排名同市況不變/)
  a.p10.recheck.ranking_match=true
  a.p10.recheck.issues=['COVERAGE']
  strategyPage(d,'lab')
  assert.match(el('p10-track').textContent,/複核資料未齊/)
  assert.doesNotMatch(query('extra'),/同日重掃時/)
  assert.doesNotMatch(el('p10-track').textContent,/排名同市況不變/)
  delete a.p10.recheck
  for(const field of ['observed','digest','day','version']){
   a.p10_lookup={...view,[field]:'stale'}
   strategyPage(d,'lab')
   assert.equal(el('p10-find'),null)
  }
  a.p10_lookup=view
  a.p10.ready=false
  strategyPage(d,'lab')
  assert.equal(el('p10-find'),null)
  assert.deepEqual(errors,[])
 }finally{w.close()}
})

test('only an installed full-width portrait view with a duplicated top inset needs the height correction',async(t)=>{
 const {w,d,el}=await simulate()
 t.after(()=>w.close())
 const shell=el('jarvis-shell'), main=el('jarvis-scroll')
 const height=()=>shell.style.getPropertyValue('--home-height')
 const refit=(event='resize')=>w.dispatchEvent(new w.Event(event))
 Object.defineProperties(w.screen,{width:{value:393},height:{value:852}})
 shell.style.setProperty('--safe-top','59px')
 w.innerWidth=393
 w.innerHeight=793
 main.scrollTop=123
 refit()
 assert.equal(height(),'') // Safari browser chrome may use any amount of space
 w.navigator.standalone=true
 refit('pageshow')
 assert.equal(height(),'852px')
 w.innerWidth=360
 refit()
 assert.equal(height(),'') // windowed or split view
 w.innerWidth=393
 w.innerHeight=510
 refit()
 assert.equal(height(),'') // keyboard
 w.innerHeight=793
 w.visualViewport={scale:2,height:396.5}
 refit()
 assert.equal(height(),'') // zoom
 w.visualViewport={scale:1,height:793}
 Object.defineProperty(d,"hidden",{value:false})
 d.dispatchEvent(new w.Event('visibilitychange'))
 assert.equal(height(),'852px')
 w.innerHeight=852
 w.visualViewport.height=852
 refit()
 assert.equal(height(),'')
 assert.equal(main.scrollTop,123)
})
test('the paired screen does not navigate, displays no account data and rechecks only the local grant',async t=>{
 const {w,el,d,calls}=await simulate('#futu','')
 t.after(()=>w.close())
 assert.equal(el('connect').target,'_self')
 assert.equal(el('otherDevice').hidden,false)
 assert.match(el('otherDevice').querySelector('img').src,/^data:image\/png;base64,/)
 Object.defineProperty(d,'hidden',{value:false})
 const saved=w.location.href
 const requests=[]
 w.fetch=async path=>{
   requests.push(path)
   return Response.json({saved:true,scope:'quote:read trade:read',csrf:'new',renewable:true,until:Date.now()+600000})
 }
 el('otherDevice').open=true
 el('pairRefresh').click()
 await wait()
 assert.equal(el('otherDevice').hidden,true)
 assert.equal(el('connect').hidden,true)
 assert.equal(el('accountActions').hidden,false)
 assert.equal(el('disconnectProof').value,'new')
 assert.equal(w.location.href,saved)
 assert.ok(requests.length>0&&requests.every(p=>p==='/status'))
 assert.ok(!calls.some(c=>c.path==='/read'))
})
test('returning to the app completes a split Safari consent without reloading or reading accounts',async t=>{
 const {w,el,d}=await simulate('#futu','')
 t.after(()=>w.close())
 Object.defineProperty(d,'hidden',{value:false})
 el('symbol').value='KLAC'
 const req=[]
 w.fetch=async (path,opt)=>{
   req.push(path)
   if(path==='/resume'){
    assert.equal(opt.headers['X-Jarvis-CSRF'],'new')
    return Response.json({result:'ok'})
   }
   const active=req.includes('/resume')
   return Response.json({saved:true,scope:active?'quote:read trade:read':'',csrf:'new',pending:!active})
 }
 d.dispatchEvent(new w.Event('visibilitychange'))
 await wait()
 assert.deepEqual(req,['/status','/resume','/status'])
 assert.equal(el('symbol').value,'KLAC')
 assert.equal(el('accountActions').hidden,false)
 assert.equal(el('connect').hidden,true)
})
test('a QR visitor opens the broker view directly and must choose what to authorize',async t=>{
 const {w,el,calls}=await simulate('?connect=futu','')
 t.after(()=>w.close())
 assert.equal(w.location.search,'')
 assert.equal(el('otherDevice').hidden,true)
 assert.equal(el('both').disabled,false)
 assert.equal(el('prices').hidden,false)
 assert.deepEqual(calls.map(x=>x.path),['/status','/snapshot'])
})

test('drawdown panel reads research only, rejects stale observations and does not trade', async t=>{
  const {w,d,el,calls,errors}=await simulate()
  t.after(()=>w.close())
  const day=w.__META__.as_of_date,a=w.__META__.full_market_audit
  const now={state:'seen',day,drawdown:.1067,bounce:.010736,age:15,low_day:'2026-11-20',
     since:'2026-11-20',signal:'2026-12-03',anchor:'2026-11-20',jumped:false,above20:false,above10:false,phase:'open'}
  const selected={...now,state:'new',jumped:true,above20:true,above10:true}
  Object.assign(a,{session_confirmed:true,intraday:false,quote_recovery:null,quote_reference_session:day,
   risk_watch:{version:'risk-v16',day,index:now,spy:{day,state:'missing'},usable:2,checked:4,
   shadow:{sessions:10},new:['TST','<bad>'],stocks:{TST:selected,BBB:{...now,state:'broken',breached:'2026-12-09'}}}})
  const select=(key,v)=>{el(key).value=v;el(key).dispatchEvent(new w.Event('change',{bubbles:true}))}
  el('nav-scan').click()
  const before=priorityCodes(d)
  strategyPage(d,'holdings')
  const old=el('research-strategy').value
  strategyPage(d)
  el('dd-lab').querySelector('summary').click()
  assert.match(el('dd-signal').textContent,/曾經符合/)
  assert.match(el('dd-signal').textContent,/10.67%/)
  assert.match(el('dd-evidence').textContent,/50 \/ 89/)
  assert.equal(d.querySelectorAll('[data-watch-stock]').length,1)
  assert.ok(el('dd-find').hidden)
  select('dd-market','spy')
  assert.match(el('dd-signal').textContent,/暫停判斷/)
  d.querySelector('[data-watch-stock]').click()
  assert.equal(el('dd-code').value,'TST')
  assert.equal(el('dd-find').hidden,false)
  assert.match(el('dd-signal').textContent,/本次首次符合/)
  el('dd-code').value='us.bbb'
  el('dd-find').dispatchEvent(new w.Event('submit',{cancelable:true}))
  assert.match(el('dd-signal').textContent,/已跌穿原低位/)
  el('dd-code').value='<svg>'
  el('dd-find').dispatchEvent(new w.Event('submit',{cancelable:true}))
  assert.equal(el('dd-signal').querySelector('svg'),null)
  select('dd-sample','member')
  assert.match(el('dd-evidence').textContent,/1978 \/ 4191/)
  select('dd-sample','additional')
  assert.match(el('dd-evidence').textContent,/109 \/ 230/)
  d.querySelector('[data-dd="risk"]').click()
  assert.match(el('dd-result').textContent,/42.37%/)
  assert.match(el('dd-result').textContent,/20.93%/)
  assert.match(el('dd-scale').textContent,/50.00%/)
  assert.equal(el('dd-period').options.length,11)
  select('dd-period','1')
  assert.match(el('dd-result').textContent,/18.96%/)
  for(const code of ['C','V','S','L','T','D','X']){
    select('dd-rule',code)
    for(const fee of ['10','25','50','delay']){
      select('dd-cost',fee)
      assert.doesNotMatch(el('dd-result').textContent,/undefined|NaN|Infinity/)
    }
  }
  assert.match(el('dd-result').textContent,/第二個交易日/)
  assert.match(el('dd-result').textContent,/風控/)
  assert.equal(el('research-strategy'),null)
  strategyPage(d,'holdings')
  assert.equal(el('research-strategy').value,old)
  el('nav-scan').click()
  assert.deepEqual(priorityCodes(d),before)
  strategyPage(d,'lab')
  el('p10-track').querySelector('summary').click()
  el('p10-risk').click()
  assert.equal(el('dd-lab').open,true)
  assert.ok(el('dd-result'))
  a.risk_watch.day='1999-01-01'
  el('nav-auto').click()
  d.querySelector('[data-dd="watch"]').click()
  assert.equal(el('dd-market'),null)
  assert.match(el('dd-signal').textContent,/未有核實/)
  assert.equal(calls.filter(c=>['/status','/read','/resume'].includes(c.path)).length,0)
  assert.deepEqual(errors,[])
})

test('position size, 8% loss, staged sales and a further gap are local scenarios only',async t=>{
  const {w,d,el,calls,errors}=await simulate()
  t.after(()=>w.close())
  const put=(key,v)=>{el('dd-'+key).value=v;el('dd-'+key).dispatchEvent(new w.Event('input',{bubbles:true}))}
  el('nav-my').click()
  el('my-sub-holdings').click()
  const old=w.localStorage.length
  el('my-stops').click()
  assert.equal(el('dd-lab').open,true)
  const result=()=>el('dd-amount').textContent
  assert.match(result(),/請核對/)
  el('dd-example').click()
  assert.match(result(),/觸發全退/)
  assert.match(result(),/\$455.00/)
  assert.match(result(),/模擬減持 100 股，餘 0 股/)
  put('last','92.01')
  assert.match(result(),/未觸發/)
  put('last','92')
  assert.match(result(),/觸發全退/)
  put('stop-type','S')
  put('last','96.8')
  assert.match(result(),/模擬減持 50 股，餘 50 股/)
  put('last','88')
  assert.match(result(),/觸發全退/)
  put('high','87')
  assert.match(result(),/最高價/)
  put('gap','130')
  assert.match(result(),/0 至 100/)
  el('dd-stop-form').reset()
  await wait()
  assert.match(result(),/請核對/)
  assert.equal(w.localStorage.length,old)
  assert.equal(calls.filter(c=>c.path==='/read').length,0)
  assert.deepEqual(errors,[])
})
test('new scan filters and pages use whole universe and preserve state',async()=>{
 const {w,d,el,calls,errors}=await simulate()
 try{
  el('nav-scan').click()
  assert.equal(el('p10-track'),null)
  assert.ok(el('priority-route'))
  const stocks=w.__STOCKS__, sample=Object.values(stocks)[0]
  for(const code of Object.keys(stocks))delete stocks[code]
  const codes=Array.from({length:47},(_,i)=>'TST'+String(i+1).padStart(2,'0'))
  codes.forEach((ticker,i)=>{
   stocks[ticker]={...sample,row:{...sample.row,ticker,name:'Test '+ticker,mcap:i%2?3e10:2e8,
    sector:i%2?'Tech':'Retail',gate:'PASS',quad:'PRIME_RESONANCE',total_score:99-i,
    vcp_p:true,st2:true,vcp_s:99-i,res_score:99-i}}
  })
  w.__META__.presets.COMPOSITE_ALPHA=codes
  w.__META__.presets.MAGIC_FORMULA=codes.slice().reverse()
  for(const mode of ['resonance','mm','value']) {
   moreAnalysis(d,mode)
   assert.equal(el('scan-page').options.length,3)
   assert.equal(d.querySelectorAll('#scan-list .open-stock-btn').length,20)
   assert.equal(el('scan-prev').disabled,true)
   el('scan-next').click()
   assert.equal(el('scan-page').value,"2")
   const ticker=d.querySelector('#scan-list .open-stock-btn').dataset.openTicker
   d.querySelector('#scan-list .open-stock-btn').click()
   assert.equal(el('dd-select').value,ticker)
   assert.equal(ticker,'TST21')
   el('dd-back').click()
   assert.equal(el('scan-page').value,"2")
   assert.equal(d.querySelector('#scan-list .open-stock-btn').dataset.openTicker,ticker)
   const end=String(el('scan-page').options.length)
   el('scan-page').value=end
   el('scan-page').dispatchEvent(new w.Event('change'))
   assert.equal(el('scan-next').disabled,true)
   assert.equal(d.querySelectorAll('#scan-list .open-stock-btn').length,7)
   const target='TST47'
   el('scan-prev').click()
   assert.equal(el('scan-page').value, String(Number(end)-1))
   const q=el('scr-search')
   q.focus();q.value=target;q.dispatchEvent(new w.Event('input'))
   assert.equal(q,d.activeElement)
   assert.ok(d.querySelector('[data-open-ticker="'+target+'"]'))
   el('clear-priority').click()
   assert.equal(el('scan-page').value,"1")
   assert.equal(el('eng-'+mode).getAttribute('aria-pressed'),'true')
   el('btn-toggle-filters').click()
   el('scr-mcap').value="10000000000"
   el('scr-mcap').dispatchEvent(new w.Event('change'))
   assert.ok(Array.from(d.querySelectorAll('#scan-list .open-stock-btn')).every(b=>stocks[b.dataset.openTicker].row.mcap>=1e10))
   el('clear-priority').click()
   el('btn-toggle-filters').click()
   assert.equal(el('scan-filters').hidden,true)
  }
  const preset=el('scr-preset')
  assert.equal(preset.options.length,6)
  el('scan-next').click()
  preset.value='MAGIC_FORMULA'
  preset.dispatchEvent(new w.Event('change'))
  assert.equal(el('scan-page').value,'1')
  assert.equal(d.querySelector('#scan-list .open-stock-btn').dataset.openTicker,'TST47')
  el('nav-scan').click()
  assert.equal(el('eng-priority').getAttribute('aria-pressed'),'true')
  assert.equal(el('scr-search').value,'')
  assert.deepEqual(errors,[])
  assert.ok(!calls.some(c=>c.path==='/read'))
 }finally{w.close()}
})

test('overview and scan agree, report lookup is independent of the shortlist and restores context',async t=>{
  const {w,d,el,calls,errors}=await simulate()
  t.after(()=>w.close())
  mockClose(w,'BEAR')
  el('nav-core').click()
  const current=()=>Array.from(d.querySelectorAll('.dock-btn[aria-current="page"]'),n=>n.id)
  assert.deepEqual(current(),['nav-core'])
  assert.equal(el('orbit').open,false)
  const picks=Array.from(d.querySelectorAll('[data-home-ticker]'),n=>n.dataset.homeTicker)
  assert.equal(picks.length,3)
  el('all-picks').click()
  assert.deepEqual(picks,priorityCodes(d).slice(0,3))
  const stage=el('jarvis-scroll')
  stage.scrollTop=172
  el('open-lookup').click()
  const search=value=>{
    el('lookup-query').value=value
    el('lookup-query').dispatchEvent(new w.Event('input'))
    return d.querySelector('#lookup-options [data-match]')
  }
  assert.equal(search('<img src=x>'),null)
  assert.equal(search('us.aapl').dataset.match,'AAPL')
  search('aapl').click()
  assert.deepEqual(current(),['nav-stock'])
  assert.equal(el('dd-select').value,'AAPL')
  assert.equal(el('dd-back').textContent,'返回選股')
  assert.equal(calls.some(c=>c.path==='/charts'),false)
  el('dd-back').click()
  assert.equal(stage.scrollTop,172)
  assert.deepEqual(current(),['nav-scan'])
  assert.deepEqual(picks,priorityCodes(d).slice(0,3))
  assert.deepEqual(errors,[])
})

test('macro fallback prices and obsolete exposure instructions never appear as confirmed data',async t=>{
  const {w,el,calls,errors}=await simulate()
  t.after(()=>w.close())
  const macro=w.__META__.macro_overview={
    indices:[{symbol:'SPY',price:1234.56}],global_macro:[{symbol:'^TNX',price:9.37}],
    baseline_indices:true,baseline_macro:true,macro_tailwind_score:87,macro_action:'SHIELD 20%'
  }
  for(const src of ['PARTIAL_BASELINE','OFFLINE_BASELINE']){
    macro.source=src
    el('nav-core').click()
    assert.equal(el('jarvis-scroll').querySelector('.home-indices'),null)
    el('core-sub-macro').click()
    assert.doesNotMatch(el('jarvis-scroll').textContent,/1234\.56|9\.37|SHIELD 20%/)
    assert.match(el('jarvis-scroll').textContent,/暫停評分/)
    macro.baseline_indices=macro.baseline_macro=false
  }
  macro.source='YAHOO_FINANCE_AND_CNBC_LIVE'
  el('nav-core').click()
  assert.match(el('jarvis-scroll').querySelector('.home-indices').textContent,/1234\.56/)
  el('core-sub-macro').click()
  assert.doesNotMatch(el('jarvis-scroll').textContent,/SHIELD 20%/)
  assert.equal(calls.some(c=>c.path==='/read'),false)
  assert.deepEqual(errors,[])
})

test('strategy is selectable while loading, and shortcuts and local trials do not query accounts',async t=>{
  const {w,d,el,calls,errors}=await simulate('',undefined,false,false,'nav-auto')
  t.after(()=>w.close())
  assert.equal(el('nav-auto').getAttribute('aria-current'),'page')
  d.querySelector('[data-asub="lab"]').click()
  assert.equal(el('research-strategy').options.length,Object.keys(initial.meta.system_portfolios).length)
  assert.equal(d.querySelector('.sys-strat-btn'),null)
  mockClose(w,'BEAR')
  for(const key of ['watch','risk','stops']){
    el('nav-core').click()
    d.querySelector('[data-tool="'+key+'"]').click()
    assert.ok(el('dd-lab').open)
  }
  el('nav-my').click()
  await wait()
  assert.ok(el('disconnect').closest('details'))
  el('my-sub-holdings').click()
  assert.equal(el('my-tools').open,false)
  el('my-sub-shield').click()
  d.querySelector('[data-regime="BULL_CONFIRMED"]').click()
  assert.equal(el('hdr-regime-pill').textContent,'熊市防守')
  assert.equal(calls.some(c=>c.path==='/read'),false)
  assert.deepEqual(errors,[])
})

function wyMock(w){
  const a=mockClose(w,'BEAR'),day=w.__META__.as_of_date
  const days=[]
  for(let stamp=Date.parse(day);days.length<90;stamp-=86400000){
    const d=new Date(stamp)
    if(d.getUTCDay()%6)days.unshift(d.toISOString().slice(0,10))
  }
  assert.equal(days[89],day)
  const shape=close=>({phase:'-',trend:'DOWN',close,ret20:-4.21,dd40:-7.3,rv:.9,spread:.7,lo20:close*.9,hi20:close*1.1,sc:[true,false,false,true]})
  const bars=close=>days.map(()=>[close,close*1.1,close*.9,close,1])
  const etf=close=>({...shape(close),bars:bars(close)})
  for(const x of Object.values(w.__STOCKS__)){delete x.wyBars;delete x.wyckoff}
  const apple=w.__STOCKS__.AAPL, c=apple.row.price
  Object.assign(apple.row,{quote_hold:false,quote_date:day})
  const s=c*.9, r=c*1.1
  apple.wyckoff={...shape(c),phase:'C',rechecked:true,age:29,s,r,unit:c*.02,rel20:1.23,
    events:[['SC',days[60],s,1.8,1.4],['AR',days[63],r,1.18,.95,days[62]],
            ['ST',days[67],s*1.02,.8,.9],['HL',days[84],s*1.04,.92,.75]]}
  a.quote_recovery=false
  a.wyckoff={version:'wyckoff-1',day,ready:true,days,checked:4,usable:2,counts:{C:1,'-':1},
    excluded:{HOLD:1,GAP:1},market:{SPY:etf(95),QQQ:etf(89),IWM:{error:'SHORT'}},
    history:{...JSON.parse(readFileSync('../backend/app/wyckoff_history.json','utf8')),date:day},
    shortDays:[days[84]],rechecks:{restored:1},missing:{ABSENT:'GAP'},extra:{UNRANK:{...shape(55),mcap:2e9}}}
  w.__META__.chart_version='locked-version'
  w.__mockCharts={version:'locked-version',charts:{AAPL:{wyBars:bars(c)}}}
  return a
}
test('Wyckoff observes the market and non-shortlisted stocks, navigates and returns to the same filters',async t=>{
  const {w,d,el,calls,errors}=await simulate()
  t.after(()=>w.close())
  const a=wyMock(w),days=a.wyckoff.days
  el('nav-scan').click()
  const baseline=priorityCodes(d)
  el('nav-core').click()
  const home=el('wy-market')
  assert.equal(home.open,false)
  assert.equal(home.querySelector('svg'),null)
  home.open=true
  home.dispatchEvent(new w.Event('toggle'))
  assert.equal(home.querySelector('[data-wy-etf="SPY"]').getAttribute('aria-pressed'),'true')
  assert.match(el('wy-market-view').textContent,/未見結構/)
  home.querySelector('[data-wy-etf="QQQ"]').click()
  assert.match(home.querySelector('summary').textContent,/QQQ/)
  assert.match(el('wy-market-view').textContent,/89\.00/)
  assert.ok(el('wy-market-view').querySelector('svg'))
  assert.match(el('wy-market-view').querySelector('.wy-history').textContent,/QQQ 過往.*吸籌/)
  assert.match(el('wy-market-view').textContent,/344 組/)
  assert.match(el('wy-market-view').textContent,/120 次仍然虧損/)
  home.querySelector('[data-wy-etf="IWM"]').click()
  assert.match(el('wy-market-view').textContent,/未夠 126 日/)
  assert.equal(el('wy-market-view').querySelector('svg'),null)
  el('wy-screen').click()
  assert.equal(el('eng-wy').getAttribute('aria-pressed'),'true')
  assert.equal(d.querySelectorAll('.wy-row').length,2)
  assert.match(d.querySelector('details.wy-row').textContent,/UNRANK/)
  assert.match(el('wy-screening').textContent,/2 隻資料不足/)
  assert.match(el('wy-screening').textContent,/1 隻已重新核對/)
  const search=el('scr-search')
  search.value='ABSENT'
  search.dispatchEvent(new w.Event('input'))
  assert.match(el('scan-lookup').textContent,/ABSENT.*日線有缺漏/)
  assert.equal(calls.some(c=>c.path==='./scan-index.json'),false)
  search.value=''
  search.dispatchEvent(new w.Event('input'))
  assert.equal(el('scan-lookup').textContent,'')
  const choose=(id,value)=>{el(id).value=value;el(id).dispatchEvent(new w.Event('change'))}
  choose('wy-phase','C')
  assert.equal(d.querySelectorAll('.wy-row').length,1)
  choose('wy-age','5')
  assert.equal(d.querySelector('.wy-row'),null)
  choose('wy-age','20')
  assert.equal(calls.filter(x=>x.path==='/charts').length,0)
  d.querySelector('.wy-row[data-open-ticker="AAPL"]').click()
  await wait()
  assert.equal(el('dd-sub-wy').getAttribute('aria-pressed'),'true')
  assert.ok(d.querySelector('#wy-stock svg'))
  assert.ok(el('wy-stock').querySelector('.wy-story').textContent.includes(days[84].slice(5)+' 確認較高低位'))
  assert.match(el('wy-stock').textContent,/已重新核對全段日線/)
  assert.match(el('wy-stock').textContent,/提早收市。交易時間較短/)
  assert.match(el('wy-stock').querySelector('.wy-events').textContent,/半日市/)
  assert.match(el('wy-stock').textContent,/跑贏 SPY 1\.23/)
  assert.equal(d.querySelectorAll('.wy-event').length,4)
  assert.equal(d.querySelectorAll('svg [data-wy-day]').length,4)
  const range=d.querySelector('#wy-stock input[type="range"]')
  assert.match(el('wy-stock').querySelector('.wy-history').textContent,/412 次有完整/)
  assert.match(el('wy-stock').querySelector('.wy-history').textContent,/63 \/ 412 宗出現放量突破/)
  d.querySelectorAll('#wy-stock button.wy-event')[1].click()
  assert.equal(range.value,'63')
  range.value='61'
  range.dispatchEvent(new w.Event('input'))
  assert.ok(range.getAttribute('aria-valuetext').includes(days[61]))
  assert.ok(d.querySelector('.wy-quotes').textContent.includes(days[61]))
  assert.equal(calls.filter(x=>x.path==='/charts').length,1)
  el('dd-back').click()
  assert.equal(el('wy-age').value,'20')
  assert.equal(el('wy-phase').value,'C')
  el('clear-priority').click()
  assert.equal(el('wy-age').value,'0')
  assert.equal(el('wy-phase').value,'ALL')
  el('eng-priority').click()
  assert.deepEqual(priorityCodes(d),baseline)
  assert.ok(!calls.some(c=>c.path==='/read'))
  assert.deepEqual(errors,[])
})

test('Wyckoff suppresses conflicting quotes, malformed confirmations and unverified sessions',async t=>{
  const {w,d,el,calls,errors}=await simulate()
  t.after(()=>w.close())
  const a=wyMock(w),item=w.__STOCKS__.AAPL,board=a.wyckoff
  const refresh=()=>{el('nav-scan').click();el('eng-wy').click()}
  const hit=()=>d.querySelector('.wy-row[data-open-ticker="AAPL"]')
  refresh();assert.ok(hit())
  for(const [obj,key,value] of [[item.row,'quote_hold',true],[item.row,'quote_date','2010-01-01'],
    [item.wyckoff,'close',item.row.price*2],[item.wyckoff,'s',1],[item.wyckoff,'phase','D'],
    [item.wyckoff.events[1],5,board.days[69]],[item.wyckoff.events[3],1,'2099-01-01']]){
    const orig=obj[key]
    obj[key]=value;refresh()
    assert.equal(hit(),null)
    obj[key]=orig
  }
  for(const [obj,key,value] of [[board,'version','other'],[board,'ready',false],[board.days,70,board.days[71]],
    [board,'checked',33],[a,'quote_recovery',true],[a,'session_confirmed',false],
    [a,'intraday',{day:board.day}],[a,'quote_reference_session','2000-01-01']]){
    const orig=obj[key]
    obj[key]=value;refresh()
    assert.equal(hit(),null)
    assert.equal(el('wy-phase'),null)
    obj[key]=orig
  }
  refresh();assert.ok(hit())
  assert.ok(!calls.some(c=>['/charts','/read'].includes(c.path)))
  assert.deepEqual(errors,[])
})

test('Wyckoff never draws a different published chart or conflicting final close',async ()=>{
  for(const change of ['version','price','ohlc']){
    const {w,d,el,calls,errors}=await simulate()
    try{
      wyMock(w)
      const mock=w.__mockCharts
      if(change==='version')mock.version='next'
      if(change==='price')mock.charts.AAPL.wyBars[89][3]*=1.02
      if(change==='ohlc')mock.charts.AAPL.wyBars[10][2]*=3
      el('nav-scan').click();el('eng-wy').click()
      d.querySelector('.wy-row[data-open-ticker="AAPL"]').click()
      await wait()
      assert.ok(el('wy-stock'))
      assert.equal(d.querySelector('#wy-stock svg'),null)
      assert.ok(d.querySelector('.wy-reload'))
      assert.equal(calls.filter(c=>c.path==='/charts').length,1)
      assert.deepEqual(errors,[])
    }finally{w.close()}
  }
})


test('global search includes verified price-only names and explains exclusions without changing tabs',async t=>{
  const {w,d,el,calls,errors}=await simulate()
  t.after(()=>w.close())
  const audit=wyMock(w),board=audit.wyckoff
  Object.assign(board.extra.UNRANK,{name:'Test & Co <img id="not-an-image">',daily_reference:true})
  board.daily_references=1
  el('nav-core').click()
  const search=q=>{
    const box=el('lookup-query')
    box.value=q;box.dispatchEvent(new w.Event('input'))
    return d.querySelector('#lookup-options [data-match="UNRANK"]')
  }
  el('open-lookup').click()
  assert.match(search('us.unrank').textContent,/只提供吸籌分析/)
  assert.equal(el('not-an-image'),null)
  search('test & co').click()
  assert.match(el('lookup-options').textContent,/UNRANK.*未見結構/)
  assert.match(el('lookup-options').textContent,/同日補充資料/)
  assert.equal(el('not-an-image'),null)
  assert.equal(el('nav-core').getAttribute('aria-current'),'page')
  d.querySelector('[data-lookup-back]').click()
  assert.ok(search('UNRANK'))
  search('ABSENT')
  assert.match(el('lookup-count').textContent,/ABSENT.*日線有缺漏/)
  audit.quote_recovery={day:board.day}
  assert.equal(search('UNRANK'),null)
  el('lookup-close').click()
  assert.equal(calls.some(c=>c.path==='/charts'||c.path==='/api/mcp'),false)
  assert.deepEqual(errors,[])
})

test('Wyckoff separates entering the price zone from a confirmed test, using the current close only',async t=>{
  const {w,d,el,calls,errors}=await simulate()
  t.after(()=>w.close())
  const panel=wyMock(w).wyckoff,day=panel.day
  const x=w.__STOCKS__.AAPL.wyckoff
  const test={window:true,zone:true,inside:true,volume:true,relative:false,range:false}
  const low=x.s+0.35*(x.r-x.s)
  const pending={day,target:'ST',left:6,low,checks:test}
  const item={...x,phase:'A',rv:1.17,events:x.events.slice(0,2),pending}
  panel.extra.UNRANK={...item,name:'Unranked'}
  const lookup=()=>{
    el('open-lookup').click()
    const box=el('lookup-query')
    box.value='UNRANK';box.dispatchEvent(new w.Event('input'))
    d.querySelector('#lookup-options [data-match="UNRANK"]').click()
    return el('lookup-options')
  }
  el('nav-core').click()
  const result=lookup(),checks=result.querySelector('.wy-checks')
  assert.match(result.querySelector('.wy-explain').textContent,/已入測試區.*1\.17 倍.*1\.10 倍.*未收窄/)
  assert.match(checks.textContent,/點解未確認二次測試.*最多可再觀察 6 個交易日/s)
  assert.equal(checks.querySelectorAll('.wy-line').length,6)
  checks.querySelector('summary').click()
  assert.ok(checks.open)
  assert.equal(checks.querySelectorAll('.wy-miss').length,2)
  el('lookup-close').click()
  for(const [obj,key,invalid] of [[pending,'day',panel.days[88]],[pending,'target','TEST'],
      [pending,'left',12],[pending,'low',x.close*2],[test,'volume','false'],[test,'range',null]]){
    const saved=obj[key]
    obj[key]=invalid
    const rerender=lookup()
    assert.equal(rerender.querySelector('.wy-checks'),null)
    assert.doesNotMatch(rerender.querySelector('.wy-explain').textContent,/已入測試區/)
    obj[key]=saved
    el('lookup-close').click()
  }
  panel.extra.UNRANK={...x,pending:{day,target:'SOS',left:55,low,checks:{
      window:true,level:false,up:true,position:false,relative:false,range:false}}}
  assert.match(lookup().querySelector('.wy-checks').textContent,/未確認放量突破.*上三分之一.*1\.30 倍/s)
  el('lookup-close').click()
  panel.extra.UNRANK={...x,events:[...x.events.slice(0,3),['SPRING',panel.days[84],x.s*.99,1.35,1.03]],
    pending:{day,target:'TEST',left:5,low,checks:test}}
  assert.match(lookup().querySelector('.wy-checks').textContent,/未確認縮量再測.*Spring 後.*1\.00 倍/s)
  assert.equal(calls.some(c=>c.path==='/api/mcp'||c.path==='/charts'),false)
  assert.deepEqual(errors,[])
})

test('daily route, risk limits and one ranking agree across home, header and strategy in both markets',async t=>{
  const {w,d,el,errors,calls}=await simulate()
  t.after(()=>w.close())
  for(const [side,label,cap,risk] of [['BEAR','熊市防守','25%','減半'],['BULL','牛市進取','100%','正常']]){
    const a=mockClose(w,side)
    a.quote_recovery=null
    el('nav-core').click()
    assert.equal(el('hdr-regime-pill').textContent,label)
    el('market-route').open=true
    el('home-strategy').click()
    assert.equal(d.activeElement.dataset.asub,'main')
    assert.equal(el('rule-title').textContent,label)
    assert.equal(el('current-strategy').dataset.side,side)
    assert.deepEqual(Array.from(d.querySelectorAll('.rule-values dd'),n=>n.textContent),[cap,risk])
    assert.match(el('current-strategy').textContent,/只供觀察/)
    assert.equal(el('rule-switch').open,false)
    assert.equal(el('dd-lab').open,false)
    assert.equal(d.querySelector('#research-strategy, #p10-track, #study-model, #regime-study'),null)
    el('rule-picks').click()
    assert.equal(el('priority-route').dataset.side,side)
    assert.equal(el('eng-priority').getAttribute('aria-pressed'),'true')
    assert.equal(el('p10-track'),null)
    assert.equal(priorityCodes(d).includes('RISK'),side==='BULL')
    a.entry_ready=true
    el('hdr-regime-pill').click()
    assert.match(el('current-strategy').textContent,/排名已更新/)
    a.intraday={session:a.quote_reference_session}
    el('nav-auto').click()
    assert.match(el('current-strategy').textContent,/沿用上次收市/)
    assert.match(el('current-strategy').textContent,/只供觀察/)
  }
  assert.deepEqual(calls.map(c=>c.path),['/snapshot'])
  assert.deepEqual(errors,[])
})

test('missing verification, unsynchronised lists, recovery and no qualifying stocks never present a fresh entry',async t=>{
  const {w,d,el,calls,errors}=await simulate()
  t.after(()=>w.close())
  const a=mockClose(w,'BEAR')
  a.entry_ready=true
  a.quote_recovery=null
  a.session_confirmed=false
  strategyPage(d)
  assert.equal(el('current-strategy').dataset.side,'UNKNOWN')
  assert.equal(el('rule-switch'),null)
  assert.equal(el('current-strategy').querySelector('.rule-values'),null)
  assert.match(el('current-strategy').textContent,/排名暫停/)
  el('rule-picks').click()
  assert.deepEqual(priorityCodes(d),[])
  a.session_confirmed=true
  a.strategy_candidates.side='BULL'
  strategyPage(d)
  assert.match(el('current-strategy').textContent,/未同步/)
  a.strategy_candidates.side='BEAR'
  a.quote_recovery=true
  strategyPage(d)
  assert.match(el('current-strategy').textContent,/只供觀察/)
  a.quote_recovery=null
  a.strategy_candidates.by_mode={}
  strategyPage(d)
  assert.match(el('current-strategy').textContent,/本輪未有同時符合/)
  el('rule-picks').click()
  assert.match(el('priority-route').textContent,/只供觀察/)
  assert.deepEqual(priorityCodes(d),[])
  assert.deepEqual(calls.map(c=>c.path),['/snapshot'])
  assert.deepEqual(errors,[])
})

test('switching grouped ledgers, trade logs or research does not change the daily list or open a broker connection',async t=>{
  const {w,d,el,calls,errors}=await simulate()
  t.after(()=>w.close())
  mockClose(w,'BEAR')
  el('nav-scan').click()
  const before=priorityCodes(d)
  assert.ok(before.length>1)
  strategyPage(d,'holdings')
  const picker=el('research-strategy')
  const expected=Object.keys(initial.meta.system_portfolios).sort()
  assert.deepEqual(Array.from(picker.options,opt=>opt.value).sort(),expected)
  assert.equal(picker.querySelectorAll(':scope > option').length,0)
  if(expected.includes('BLEND_FULL')){
    const group=picker.querySelector('option[value="BLEND_FULL"]').parentElement
    assert.equal(group, picker.querySelector('option[value="BLEND_CASH"]').parentElement)
    assert.match(group.label,/倉位預算/)
  }
  const other=expected.find(k=>k!==picker.value)
  assert.ok(other)
  picker.value=other
  picker.dispatchEvent(new w.Event('change'))
  assert.equal(el('research-strategy').value,other)
  assert.equal(d.activeElement,el('research-strategy'))
  for(const name of ['trades','holdings']){
    d.querySelector('[data-paper="'+name+'"]').click()
    assert.equal(d.querySelector('[data-paper][aria-pressed="true"]').dataset.paper,name)
    assert.equal(el('research-strategy').value,other)
    assert.equal(el('p10-track'),null)
  }
  d.querySelector('[data-asub="lab"]').click()
  assert.equal(el('research-strategy').value,other)
  for(const id of ['lab-study','p10-track','lab-compare','lab-stress'])assert.equal(el(id).open,false)
  assert.equal(el('current-strategy'),null)
  el('hdr-regime-pill').click()
  assert.equal(el('research-strategy'),null)
  assert.equal(el('current-strategy').dataset.side,'BEAR')
  el('rule-picks').click()
  assert.deepEqual(priorityCodes(d),before)
  assert.deepEqual(calls.map(c=>c.path),['/snapshot'])
  assert.deepEqual(errors,[])
})

test('Wyckoff stays one tap away and advanced analysis can be dismissed without losing the daily list',async t=>{
  const {w,d,el,calls,errors}=await simulate()
  t.after(()=>w.close())
  mockClose(w,'BULL')
  el('nav-scan').click()
  const before=priorityCodes(d)
  assert.ok(before.length)
  assert.equal(el('scan-other').hidden,true)
  assert.equal(el('scan-more').getAttribute('aria-controls'),'scan-other')
  assert.equal(d.querySelectorAll('.priority-toolbar button').length,3)
  el('scan-more').click()
  el('eng-value').focus()
  el('eng-value').dispatchEvent(new w.KeyboardEvent('keydown',{key:'Escape',bubbles:true}))
  assert.equal(el('scan-other').hidden,true)
  assert.equal(d.activeElement,el('scan-more'))
  assert.deepEqual(priorityCodes(d),before)
  el('eng-wy').click()
  assert.equal(el('eng-wy').getAttribute('aria-pressed'),'true')
  assert.equal(el('scan-other').hidden,true)
  assert.equal(el('p10-track'),null)
  for(const mode of ['resonance','mm','value']){
    moreAnalysis(d,mode)
    assert.equal(d.activeElement,el('scan-more'))
    assert.equal(el('eng-'+mode).getAttribute('aria-pressed'),'true')
    assert.equal(el('p10-track'),null)
  }
  el('scr-search').value='AAA'
  el('scr-search').dispatchEvent(new w.Event('input'))
  el('nav-auto').click()
  el('rule-picks').click()
  assert.equal(el('scr-search').value,'')
  assert.equal(el('scan-more').getAttribute('aria-pressed'),'false')
  assert.deepEqual(priorityCodes(d),before)
  assert.deepEqual(calls.map(c=>c.path),w.__META__.full_market_audit.archive_url&&!w.__META__.full_market_audit.scan_lookup?['/snapshot','./scan-index.json']:['/snapshot'])
  assert.deepEqual(errors,[])
})

test('a close without paper history or stress matrices still opens the daily strategy and independent studies',async t=>{
  const {system_portfolios,backtest}=initial.meta
  let sim
  try {
    delete initial.meta.system_portfolios
    delete initial.meta.backtest
    sim=await simulate()
  } finally {
    Object.assign(initial.meta,{system_portfolios,backtest})
  }
  const {w,d,el,errors}=sim
  t.after(()=>w.close())
  mockClose(w,'BULL')
  strategyPage(d)
  assert.equal(el('current-strategy').dataset.side,'BULL')
  strategyPage(d,'holdings')
  assert.match(el('jarvis-scroll').textContent,/未有紙上組合紀錄/)
  strategyPage(d,'lab')
  assert.ok(el('p10-track'))
  assert.match(el('lab-stress').textContent,/未有壓力測試數據/)
  assert.equal(el('btn-rerun-mc'),null)
  assert.deepEqual(errors,[])
})

function setPublishedClock(w) {
  const m=w.__META__
  const times={started_at:'2026-12-15T22:37:00Z',completed_at:'2026-12-15T22:42:26Z'}
  m.scanner_status.latest_run={...times,universe_scope:'US_FULL_MARKET'}
  Object.assign(m.full_market_audit,{ranking_ready:true,quote_recovery:null,session_confirmed:true,quote_reference_session:m.as_of_date})
  m.scan_health={...times,ready:true,trigger:'schedule',session:m.as_of_date,attempt:1,
    last_ready_at:times.completed_at,last_scheduled_at:times.completed_at,
    next_at:'2026-12-16T00:00:00Z',target_at:'2026-12-15T22:30:00Z',catch_up:false}
  w.Date.now=()=>Date.parse('2026-12-15T22:48:00Z')
  return m.scan_health
}
test('home scan receipt uses HK time, distinguishes publication from session and marks a delayed update without a broker call',async t=>{
  const {w,d,el,calls,errors}=await simulate()
  t.after(()=>w.close())
  const h=setPublishedClock(w)
  el('nav-core').click()
  const panel=el('scan-health')
  assert.equal(panel.open,false)
  assert.match(panel.querySelector('summary').textContent,/上次成功掃描 12\/16 06:42/)
  assert.match(panel.textContent,/定時排程/)
  assert.match(panel.textContent,/12\/16 08:00/)
  assert.equal(panel.querySelector('.scan-badge').textContent,'已完成')
  assert.equal(panel.querySelector('.scan-note').hidden,true)
  // jsdom starts in a hidden document. Model the user returning to the app.
  Object.defineProperty(d,'hidden',{value:false,configurable:true})
  w.Date.now=()=>Date.parse('2026-12-16T00:17:00Z')
  d.dispatchEvent(new w.Event('visibilitychange'))
  assert.equal(panel.querySelector('.scan-badge').textContent,'等候更新')
  w.Date.now=()=>Date.parse('2026-12-16T00:46:00Z')
  d.dispatchEvent(new w.Event('visibilitychange'))
  assert.equal(panel.querySelector('.scan-badge').textContent,'已過目標時間')
  assert.equal(panel.querySelector('.scan-note').hidden,false)
  panel.querySelector('summary').click()
  el('scan-details').click()
  assert.equal(el('core-sub-audit').getAttribute('aria-pressed'),'true')
  assert.equal(el('scan-health').open,true)
  assert.equal(el('auto-countdown'),null)
  el('nav-scan').click()
  assert.match(el('jarvis-scroll').textContent,/上次掃描結果/)
  h.trigger='push';h.attempt=2;h.last_scheduled_at='2026-12-15T09:09:00Z'
  el('nav-core').click()
  assert.match(el('scan-health').textContent,/程式更新 · 第 2 次嘗試/)
  assert.match(el('scan-health').textContent,/12\/15 17:09/)
  assert.deepEqual(calls.map(x=>x.path),['/snapshot'])
  assert.deepEqual(errors,[])
})

test('a partial, malformed or future receipt cannot label unverified data a successful automatic scan',async t=>{
  const {w,d,el,calls,errors}=await simulate()
  t.after(()=>w.close())
  const h=setPublishedClock(w)
  const refresh=()=>{el('nav-core').click();return el('scan-health').querySelector('summary').textContent}
  h.trigger='workflow_dispatch';h.ready=false;h.last_ready_at='2026-12-15T13:04:00Z'
  assert.match(refresh(),/12\/15 21:04/)
  assert.match(refresh(),/資料待補/)
  assert.match(el('scan-health').textContent,/手動啟動/)
  h.ready=true;h.catch_up=true
  assert.match(refresh(),/已補掃/)
  h.completed_at='2030-01-01T01:30:00Z'
  assert.match(refresh(),/未有紀錄/)
  assert.match(refresh(),/時間待核實/)
  delete w.__META__.scan_health
  assert.match(refresh(),/已記錄/)
  w.__META__.scanner_status.latest_run.completed_at='not-a-date'
  assert.match(refresh(),/時間待核實/)
  assert.equal(d.querySelector('.scan-badge').dataset.caution,'true')
  assert.deepEqual(calls.map(x=>x.path),['/snapshot'])
  assert.deepEqual(errors,[])
})

test('a stale CDN chart triggers one digest-only recovery and a second mismatch is rejected',async()=>{
  for(const match of [true,false]){
    const {w,d,el,calls,errors}=await simulate()
    try{
      wyMock(w)
      const wanted='1'.repeat(64),wrong='2'.repeat(64),paths=[]
      w.__META__.chart_version=wanted
      const mock=w.__mockCharts
      w.fetch=async(path,opts)=>{
        assert.equal(path,'/charts')
        paths.push(opts)
        return Response.json({...mock,version:match&&opts.headers?wanted:wrong})
      }
      el('nav-scan').click();el('eng-wy').click()
      d.querySelector('.wy-row[data-open-ticker="AAPL"]').click()
      await wait();await wait()
      assert.equal(paths.length,2)
      assert.equal(paths[0].headers,undefined)
      assert.deepEqual({...paths[1].headers},{'X-Jarvis-Chart-Version':wanted})
      assert.equal(!!d.querySelector('#wy-stock svg'),match)
      assert.equal(!!d.querySelector('.wy-reload'),!match)
      assert.deepEqual(calls.map(x=>x.path),['/snapshot'])
      assert.deepEqual(errors,[])
    }finally{w.close()}
  }
})

test('a deadline reached on an open tab switches every ranking notice to observation without losing state',async t=>{
  const {w,d,el,calls,errors}=await simulate()
  t.after(()=>w.close())
  const audit=mockClose(w,'BULL')
  audit.entry_ready=true
  const health=setPublishedClock(w)
  Object.defineProperty(d,'hidden',{value:false,configurable:true})
  const selectTime=(time,viaCache=false)=>{
    w.Date.now=()=>Date.parse('2026-12-16T'+time+'Z')
    const before=calls.length
    if(viaCache)w.dispatchEvent(new w.Event('pageshow'))
    else d.dispatchEvent(new w.Event('visibilitychange'))
    assert.equal(calls.length,before)
  }
  el('nav-core').click()
  const panel=el('scan-health'),details=el('scan-details')
  panel.open=true
  assert.match(el('home-pick-mode').textContent,/按主策略排序/)
  selectTime('00:44:59')
  assert.match(el('home-pick-mode').textContent,/按主策略排序/)
  selectTime('00:45:00')
  assert.match(el('home-pick-mode').textContent,/只供觀察/)
  assert.equal(panel.open,true)
  assert.equal(el('scan-details'),details)
  assert.equal(panel.querySelectorAll('dl').length,1)
  selectTime('00:44:59')
  el('nav-scan').click()
  const q=el('scr-search'),why=d.querySelector('.priority-method')
  q.value='MED'
  q.dispatchEvent(new w.Event('input'))
  why.open=true
  q.focus()
  el('jarvis-scroll').scrollTop=172
  const picks=priorityCodes(d)
  assert.deepEqual(picks,['MED'])
  assert.equal(el('scan-age').hidden,true)
  assert.match(d.querySelector('.priority-mode').textContent,/須另核對/)
  selectTime('00:45:00',true)
  assert.match(d.querySelector('.priority-mode').textContent,/只供觀察/)
  assert.match(el('scan-age').textContent,/上次掃描結果/)
  assert.equal(el('scan-age').hidden,false)
  assert.equal(el('scr-search'),q)
  assert.equal(q.value,'MED')
  assert.equal(d.activeElement,q)
  assert.equal(why.open,true)
  assert.equal(el('jarvis-scroll').scrollTop,172)
  assert.deepEqual(priorityCodes(d),picks)
  selectTime('00:44:59')
  assert.equal(el('scan-age').hidden,true)
  strategyPage(d)
  const stage=d.querySelector('.rule-stage')
  assert.match(stage.textContent,/排名已更新/)
  selectTime('00:45:01')
  assert.match(stage.textContent,/只供觀察/)
  assert.match(stage.textContent,/上次掃描結果/)
  assert.equal(stage.classList.contains('is-wait'),true)
  selectTime('00:01:00',true)
  assert.equal(stage.classList.contains('is-wait'),false)
  health.completed_at='invalid'
  selectTime('00:01:01')
  assert.match(stage.textContent,/只供觀察/)
  assert.match(stage.textContent,/未能核對掃描時間/)
  assert.deepEqual(calls.map(x=>x.path),audit.archive_url&&!audit.scan_lookup?['/snapshot','./scan-index.json']:['/snapshot'])
  assert.deepEqual(errors,[])
})

test('the scan lookup accepts only published listing aliases and keeps different share classes distinct',async t=>{
  const {w,d,el,errors,calls}=await simulate()
  t.after(()=>w.close())
  const a=mockClose(w,'BULL')
  setPublishedClock(w)
  Object.assign(a,{directory_count:7395,total_exchange_equities:7545,archive_url:'history/scans/2026-12-16T044713Z.json.gz',
    listing_aliases:{'ABC.U':'ABC-UN','ABC-U':'ABC-UN','ABC.W':'ABC-WT','XYZ.B':'MED','WRONG.W':'<html>','HIGH':'MED'}})
  a.scan_lookup=[['STALE_QUOTE',null,null,['ABC-UN']],['MISSING_QUOTE',null,null,['ABC-WT']],
    ['QUALIFIED','SCORED',null,['MED']],['QUALIFIED','DATA_PENDING',3,['HIGH']]]
  // An older CDN response would disagree. The local snapshot must win.
  w.marketIndex=Promise.resolve({'ABC-UN':['QUALIFIED'],'HIGH':['NO_SIGNAL']})
  el('nav-core').click()
  assert.match(el('scan-health').textContent,/7,395 項/)
  assert.match(el('scan-health').textContent,/150 項/)
  el('nav-scan').click()
  const input=el('scr-search')
  const lookup=async value=>{
    input.value=value
    input.dispatchEvent(new w.Event('input'))
    await wait()
    return el('scan-lookup').textContent
  }
  assert.match(await lookup(' abc.u '),/ABC\.U → ABC-UN · 行情日期過舊/)
  assert.match(await lookup('ABC-U'),/ABC-U → ABC-UN · 行情日期過舊/)
  assert.match(await lookup('abc-un'),/^ABC-UN · 行情日期過舊/)
  assert.match(await lookup('ABC.W'),/ABC\.W → ABC-WT · 缺報價/)
  assert.match(await lookup('ABC.A'),/沒有完全相符/)
  assert.match(await lookup('WRONG.W'),/沒有完全相符/)
  assert.match(await lookup('XYZ.B'),/XYZ\.B → MED/)
  assert.deepEqual(priorityCodes(d),['MED'])
  assert.match(await lookup('HIGH'),/^HIGH · 符合初篩.*已等候 3 輪/)
  assert.deepEqual(priorityCodes(d),['HIGH'])
  assert.deepEqual(calls.map(x=>x.path),['/snapshot'])
  assert.deepEqual(errors,[])
})

test('unverified stock reports retain warnings but suppress cached orders, chart overlays and sizing',async t=>{
  const {w,d,el,calls,errors}=await simulate()
  t.after(()=>w.close())
  const audit=mockClose(w,'BULL')
  setPublishedClock(w)
  audit.entry_ready=true
  const stock=w.__STOCKS__.KLAC
  const verified={quote_date:w.__META__.as_of_date,quote_hold:false,gate:'PASS',financial_hold:false,
    spread_verified:true,cost_source:'TIMED',trade_hold:false,regime_hold:false,supplement:null,
    execution_hold:false,action:'STRONG_BUY',research_action:null,quad:'VALUE_BUY_ZONE',dollar_volume:1e9,
    price:30,pivot:30,low:28,stop:27,atr14:1,iv_base:56}
  const stage=el('jarvis-scroll')
  Object.assign(stock.res,{steps:['立即 100% 清倉'],memo:'報告摘要\n立即減半',hh:'建議持股一年'})
  const report=(patch={})=>{
    Object.assign(stock.row,verified,patch)
    el('nav-stock').click();el('dd-sub-biz').click()
    assert.equal(el('dd-select').value,'KLAC')
  }
  const restricted=reason=>{
    assert.match(stage.textContent,/只供研究/)
    assert.doesNotMatch(stage.textContent,/立即減半|立即 100% 清倉|建議買入區|建議持股一年/)
    el('dd-sub-plan').click()
    assert.match(el('plan-hold').textContent,reason)
    assert.equal(el('tp-eq'),null)
    assert.doesNotMatch(stage.textContent,/完整執行步驟|建議買入區|加入本機持倉|立即 100% 清倉/)
    el('dd-sub-chart').click()
    assert.doesNotMatch(stage.textContent,/清倉|減半|強買|買入限/)
    assert.equal(d.querySelector('svg [stroke="#ff3b5c"][stroke-dasharray="5 3"]'),null)
  }
  report({gate:'REJECTED_TRAP',quote_hold:true,action:'EXIT_FUNDAMENTAL_BREAK',quad:'FORENSIC_VETO'})
  assert.match(stage.textContent,/財報風險規則否決/)
  restricted(/報價待核實/)
  report({trade_hold:true,action:'TRIM_50_PERCENT'});restricted(/交易成本或流動性待核實/)
  report({spread_verified:false});restricted(/買賣差價未核實/)
  report({financial_hold:true});restricted(/財報或披露日期待核實/)
  report({quote_date:'1999-01-02'});restricted(/報價待核實/)
  audit.entry_ready=false
  report();restricted(/市場交易條件未確認/)
  audit.entry_ready=true
  stock.res.steps=['核對模型']
  report()
  el('dd-sub-plan').click()
  assert.ok(el('tp-eq'))
  assert.match(stage.textContent,/核對模型/)
  w.Date.now=()=>Date.parse('2026-12-16T01:31:00Z')
  w.dispatchEvent(new w.Event('pageshow'))
  assert.match(el('plan-hold').textContent,/掃描時間或資料待核實/)
  assert.equal(calls.filter(c=>c.path==='/read').length,0)
  assert.deepEqual(errors,[])
})

test('a completed ranking can have zero executable reports without losing the research list',async t=>{
  const {w,d,el,errors}=await simulate()
  t.after(()=>w.close())
  const audit=mockClose(w,'BULL')
  const receipt=setPublishedClock(w)
  audit.entry_ready=true
  el('nav-scan').click()
  const picks=priorityCodes(d)
  assert.ok(picks.includes('HIGH'))
  assert.match(el('priority-route').textContent,/須另核對倉位風險/)
  receipt.entry_ready=false
  el('nav-scan').click()
  assert.match(el('priority-route').textContent,/只供觀察/)
  receipt.entry_ready=true
  audit.eligible_reports=0
  el('nav-scan').click()
  assert.match(el('priority-route').textContent,/只供觀察/)
  assert.deepEqual(priorityCodes(d),picks)
  audit.eligible_reports=1
  w.__STOCKS__.HIGH.row.spread_verified=false
  el('nav-scan').click()
  assert.match(el('priority-route').textContent,/只供觀察/)
  assert.deepEqual(priorityCodes(d),picks)
  assert.deepEqual(errors,[])
})

test('private reconciliation is local, unsigned fees need exact buy or sale settlement',async(t)=>{
 const {w,el,calls,errors}=await simulate('#futu')
 t.after(()=>w.close())
 el('accounts').click();await wait()
 el('portfolio').requestSubmit();await wait()
 const root=el('portfolioData')
 assert.match(root.textContent,/唯讀查詢完成/)
 const form=root.querySelector('article details form')
 const before=calls.length
 const fill=(q,p,n,f)=>{
   ;[q,p,n,f].forEach((value,i)=>form.querySelectorAll('input')[i].value=value)
   form.dispatchEvent(new w.Event('input',{bubbles:true}))
   return form.nextElementSibling.textContent
 }
 assert.match(fill(2,100,201,''),/待核/)
 assert.match(fill(2,100,201,2),/唔相符/)
 assert.match(fill(2,100,201,1),/實付 US\$100.5000/)
 form.querySelector('select').value='sell'
 assert.match(fill(2,100,199,1),/實收 US\$99.5000/)
 assert.equal(calls.length,before)
 assert.ok(!w.localStorage.getItem('jarvis_user_portfolio_v3'))
 assert.deepEqual(errors,[])
})

async function sweepFixture(t,side='BULL'){
  const ctx=await simulate(),{w,d,el}=ctx
  t.after(()=>w.close())
  const a=mockClose(w,side),m=w.__META__,day=m.as_of_date
  for(const symbol of Object.keys(w.__STOCKS__))if(!['HIGH','RISK','STOP','BAD','PENDING'].includes(symbol))delete w.__STOCKS__[symbol]
  const stamp=Date.now()-3600000, iso=ms=>new Date(ms).toISOString().slice(0,19)+'Z'
  const h=m.scan_health={started_at:iso(stamp),completed_at:iso(stamp+3000),session:day,expected_session:day,
    next_at:iso(stamp+7200000),ready:false,entry_ready:false}
  m.scanner_status={latest_run:{...h,universe_scope:'US_FULL_MARKET'}}
  const path='history/scans/'+h.started_at.replaceAll(':','')+'.json.gz'
  Object.assign(a,{archive_url:path,total_exchange_equities:5,tickers_actually_evaluated:5,quote_recovery:false,
    full_market_funnel:{liquid_pool:5},status_counts:{QUALIFIED:5},qualified_outcomes:{SCORED:4},ranking_ready:false,
    fund_scores:{},groups:{},discovered_candidates:[]})
  Object.assign(w.__STOCKS__.HIGH.row,{total_score:100})
  Object.assign(w.__STOCKS__.RISK.row,{total_score:70})
  Object.assign(w.__STOCKS__.STOP.row,{total_score:50,research_action:'STRONG_BUY'})
  // Deliberately different published candidates: the result must be computed.
  a.strategy_candidates.by_mode={VALUE:['BAD']}
  const decisions=Object.fromEntries(Object.keys(w.__STOCKS__).map(t=>[t,{
    quote_time:Date.parse(day+'T19:00:00Z')/1000,price:24,volume_3m:500000,market_cap:300000000,
    pe:12,eps:2,status:'QUALIFIED',deep_status:t==='PENDING'?'DATA_PENDING':'SCORED'}]))
  const file={date:day,captured_at:h.completed_at,audit:{decisions,archive_url:path,quote_reference_session:day}}
  const manifest={format:1,scan:{...h},revisions:[m.chart_version]}
  const network=[]
  Object.assign(w,{Response,Blob,DecompressionStream})
  w.fetch=async (p,opt)=>{
    network.push(p)
    assert.equal(opt.cache,'no-store')
    if(p==='scan-status.json')return Response.json(manifest)
    if(p===path)return Response.json(file)
    if(p==='/api/sweep/quotes')return Response.json({quotes:{HIGH:{price:23},RISK:{price:10}}})
    throw Error('Unexpected request')
  }
  const sweep=async()=>{
    el('start-sweep').click()
    assert.equal(el('start-sweep').disabled,true)
    el('start-sweep').click()
    for(let i=0;i<100&&el('start-sweep').disabled;i++)await wait()
    assert.equal(el('start-sweep').disabled,false)
  }
  return {...ctx,file,network,sweep,manifest,path,codes:()=>[...d.querySelectorAll('[data-sweep-ticker]')].map(b=>b.dataset.sweepTicker)}
}
test('one tap recomputes across the roster, no double fetch, held watchlist is not a ranking or an order',async t=>{
  const {el,w,sweep,network,path,codes,errors}=await sweepFixture(t)
  await sweep()
  assert.deepEqual(network,['scan-status.json','/api/sweep/quotes',path,'scan-status.json'])
  assert.deepEqual(codes(),['HIGH','RISK'])
  assert.match(el('full-sweep').textContent,/策略觀察名單/)
  assert.match(el('full-sweep').textContent,/報價時間/)
  assert.equal(w.__META__.full_market_audit.ranking_ready,false)
  assert.equal(w.__META__.full_market_audit.entry_ready,false)
  el('sweep-matched').click()
  assert.deepEqual(codes(),['HIGH'])
  let csv
  w.URL.createObjectURL=blob=>{csv=blob;return 'blob:test'}
  w.HTMLAnchorElement.prototype.click=function(){assert.match(this.download,/watchlist\.csv$/)}
  el('export-sweep').click()
  assert.match(await csv.text(),/HIGH/)
  assert.doesNotMatch(await csv.text(),/RISK/)
  assert.deepEqual(errors,[])
})
test('a failed or partial sweep clears earlier results and never mixes releases',async t=>{
  const {el,w,sweep,codes,manifest,file}=await sweepFixture(t,'BEAR')
  el('nav-scan').click()
  const original=w.fetch
  w.fetch=async (p,o)=>p==='/api/sweep/quotes'?Response.json({},{status:503}):original(p,o)
  await sweep()
  assert.deepEqual(codes(),['HIGH'])
  assert.match(el('full-sweep').textContent,/只按已發佈收市數據/)
  delete file.audit.decisions.BAD
  await sweep()
  assert.deepEqual(codes(),[])
  assert.match(el('full-sweep').textContent,/數量唔一致/)
  manifest.scan.expected_session='2001-01-01'
  await sweep()
  assert.match(el('full-sweep').textContent,/未同步/)
  assert.equal(el('export-sweep'),null)
})
test('a mismatched market signal never generates a list',async t=>{
  const {w,el,sweep,codes}=await sweepFixture(t)
  el('core-sub-audit').click()
  w.__META__.full_market_audit.market_signal.day='1999-01-02'
  await sweep()
  assert.deepEqual(codes(),[])
  assert.match(el('full-sweep').textContent,/暫停選股/)
})
