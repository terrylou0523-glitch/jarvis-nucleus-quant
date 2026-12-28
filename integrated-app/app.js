'use strict'
;(()=>{
const panel=document.getElementById('broker-panel')
panel.remove()
let actions=null
const el=id=>panel.querySelector('#'+id)
const start=location.hash.match(/^#futu(?:=([A-Z][A-Z0-9.-]{0,13}))?$/)
const joining=new URL(location.href).searchParams.get('connect')==='futu'
let connecting=false,checking=null,pairedUntil=0,pairTimer=0,scopeStamp=null,waiting=false
let resumeTimer=0,resumeTries=0
const tickerPending='jarvis.futu.pending'
const handoffTime='jarvis.futu.started'
let returningFromLogin=false
try{
  const since=Date.now()-Number(sessionStorage.getItem(handoffTime))
  returningFromLogin=since>=0&&since<600000
  sessionStorage.removeItem(handoffTime)
}catch{}
const rememberSymbol=()=>{
  connecting=true
  resumeTries=0
  clearTimeout(resumeTimer)
  stopChecks()
  try{sessionStorage.setItem(tickerPending,selected);sessionStorage.setItem(handoffTime,String(Date.now()))}catch{}
}
el('connect').addEventListener('submit',rememberSymbol)

const create=(tag,value,cls='')=>{
  const n=document.createElement(tag)
  if(value!=null)n.textContent=value
  if(cls)n.className=cls
  return n
}
const amount=(n,d=2)=>Number.isFinite(n)?n.toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d}):'—'
const money=(n,c='USD')=>Number.isFinite(n)?(c==='USD'?'US$':c==='HKD'?'HK$':(c||'')+' ')+amount(n):'—'
const percent=n=>(n>0?'+':'')+amount(n)+'%'
const messages={
  accountText:'富途未回傳可讀取嘅賬戶資料。請稍後重試，持續出錯可提供代碼 F01。',
  accountList:'未能辨認富途嘅賬戶列表格式。請提供代碼 F02，毋須傳送賬戶資料。',
  accountId:'未能精確核實富途賬戶編號，已停止查詢。請提供代碼 F03。',
  mcpStart:'富途連線初始化失敗，請稍後重試。代碼 M01。',
  rpcReply:'未能核實富途伺服器回覆，請重試。代碼 M02。',
  stale:'Jarvis已更新，請再撳一次連接或中斷按鈕。',origin:'頁面驗證已過期，請重新開啟Jarvis。',
  restored:'已接返同一帳戶嘅富途唯讀連線。',
  handoff:'已收到富途回覆。請返到開始授權嗰個 Jarvis 畫面，完成連接。',
  waiting:'等待富途確認。已完成授權嘅話，請撳「重新檢查連線」。',
  join:'喺呢部裝置完成富途授權後，原本嘅 Jarvis 畫面會更新。',
  ok:'富途授權完成。你可以核對報價或讀取已授權賬戶。',bye:'Jarvis 已中斷連線。如要撤銷富途端授權，請到富途控制台處理。',
  storage:'暫時未能存取加密授權，請稍後重新檢查連線。',changed:'連線狀態已更新，請重新檢查連線。',
  renew:'富途暫時未能確認授權。已保留連線，請稍後再試。',
  cancel:'今次未完成授權。',state:'驗證已過期或瀏覽器唔相符。請喺 Safari 開啟私人 Jarvis，再喺同一瀏覽器完成授權。',
  scope:'富途回傳嘅權限超出選擇範圍。已拒絕使用，請只授權讀取。',
  oauth:'未能完成富途授權，請重新連接。',cookie:'登入資料過長，請減少授權賬戶數量後重試。',
  reauth:'富途登入已失效，請重新連接。',identity:'請用網站擁有人嘅 ChatGPT 賬戶登入。',config:'連線設定未完成。',
  rate:'富途暫時限制查詢次數，請稍後再試。',permission:'未有相關權限或行情訂閱。',account:'賬戶已變更，請重新讀取列表。',
  broker:'富途未能完成查詢，請核對代號、訂閱及賬戶權限。',format:'資料格式未能核實，暫停顯示。',symbol:'請輸入美股代號或五位數港股代號。',
  unavailable:'今次未有可用數據。',currency:'未能核實結算貨幣。',preview:'預覽模式未開放登入。',network:'連線暫時失敗，請稍後再試。'
}
const reason=k=>messages[k]||'未能完成查詢，請稍後重試。'
function notice(k) {
  const n=el('notice')
  n.hidden=!k
  n.textContent=k?reason(k):''
  n.className=['ok','bye','restored','handoff','join'].includes(k)?'good':'warn'
}
const auth=new URL(location.href).searchParams.get('auth')
if(auth) {history.replaceState(null,'','/');notice(auth)}
else if(joining) {history.replaceState(null,'','/');notice('join')}
let csrf='',market=null,quotes=false,trade=false,busy=false,selected='US.AAPL'
const watch=['AAPL','NVDA','KLAC']
const norm=v=>{
  const s=v.trim().toUpperCase()
  return /^(HK|US)\./.test(s)?s:/^\d{1,5}$/.test(s)?'HK.'+s.padStart(5,'0'):'US.'+s
}
const stock=s=>s.startsWith('US.')&&market?.confirmed===true?market.stocks[s.slice(3)]:null
function pair(root,label,value,cls=''){
  const row=create('div',null,'pair')
  row.append(create('span',label),create('strong',value,cls))
  root.append(row)
}
async function request(path,data){
  const r=await fetch(path,data?{method:'POST',headers:{'Content-Type':'application/json','X-Jarvis-CSRF':csrf},body:JSON.stringify(data)}:{})
  const obj=await r.json()
  if(!r.ok) throw new Error(obj.error)
  return obj
}
async function status(){
 if(checking)return checking
 checking=checkConnection().finally(()=>{checking=null})
 return checking
}
async function checkConnection(){
 const retry=el('statusRetry')
 retry.disabled=true
 try {
   let state=await request('/status')
   csrf=state.csrf||''
   const returning=connecting||waiting
   waiting=false
   if(state.pending&&!state.preview&&state.saved&&csrf){
     const {result}=await request('/resume',{})
     waiting=result==='waiting'
     if(!waiting&&result!=='idle')state=await request('/status')
     if(result!=='idle')notice(result)
   }
   clearTimeout(resumeTimer)
   if(waiting&&resumeTries++<3)resumeTimer=setTimeout(foreground,2000)
   if(!waiting&&returning)try{sessionStorage.removeItem(handoffTime);sessionStorage.removeItem(tickerPending)}catch{}
   const {scope,preview,csrf:proof,saved,renewable,until}=state
   const stamp=scope+'|'+(until||'')
   const changed=scopeStamp!==null&&scopeStamp!==stamp
   if(changed){
     clearPortfolio()
     el('account').replaceChildren()
     el('portfolio').hidden=true
     el('accounts').textContent='讀取賬戶列表'
     el('result').replaceChildren()
   }
   if(scope&&((changed&&el('otherDevice').open)||returning&&!waiting&&changed))notice('restored')
   if(joining&&scope&&!changed)notice('restored')
   scopeStamp=stamp
   connecting=false
   csrf=proof||''
   el('connectProof').value=el('disconnectProof').value=csrf
   quotes=scope.includes('quote:read');trade=scope.includes('trade:read')
   el('status').textContent=preview?'預覽模式':scope?'已授權 · 唯讀':'尚未連接'
   el('status').classList.toggle('good',!!scope)
   el('both').disabled=el('prices').disabled=preview
   el('connect').hidden=quotes&&trade||auth==='handoff'
   el('both').textContent=quotes?'加連持倉':'連接行情及持倉'
   el('prices').hidden=quotes
   el('heading').textContent='富途牛牛'
   el('intro').textContent=scope?'已授權'+[quotes?'行情':'',trade?'資產及持倉':''].filter(Boolean).join('、')+'。每次查詢由你啟動，無法下單、撤單或修改自選股。':'經富途官方登入。只限查閱，無法下單、撤單或修改自選股。'
   const info=el('connectionInfo')
   info.hidden=!!preview
   const limit=Number.isFinite(until)&&until>0?new Date(until).toLocaleString('zh-HK',{dateStyle:'short',timeStyle:'short'}):''
   info.textContent=scope
     ?(saved?'同一 Jarvis 帳戶重開會自動連接。':'此瀏覽器已記住連線。')+(renewable?'查詢時自動續期。':'')+(limit?'預計有效至 '+limit+'。':'')
     :saved?'喺富途官方頁確認後，私人 Jarvis 會加密保存授權。之後重開會自動連接。':'連接後會喺此瀏覽器加密保存授權。'
   retry.hidden=!waiting
   el('otherDevice').hidden=!saved||!!preview||joining||auth==='handoff'||!!(quotes&&trade)
   if(el('otherDevice').hidden||changed&&scope){
     el('otherDevice').open=false
     stopChecks()
   }
   el('disconnect').querySelector('button').textContent=saved?'中斷所有裝置嘅連線':'中斷連線'
   el('disconnect').hidden=!scope
   el('accountActions').hidden=!trade
   el('assets').hidden=!trade
   el('accountHint').textContent=trade?'先讀取賬戶列表，再揀賬戶同結算貨幣。個別持倉按原幣顯示。':'授權後揀選賬戶，再查詢結算貨幣、持倉成本、市值及未實現盈虧。'
   if(changed)reference(selected)
 } catch(e) {
   el('status').textContent='連線未確認'
   el('status').classList.remove('good')
   el('connectionInfo').hidden=true
   retry.hidden=false
   notice(e.message)
   stopChecks()
   if(el('otherDevice').open)el('pairStatus').textContent='暫停檢查，請重試'
 } finally {retry.disabled=false}
}
el('statusRetry').onclick=async()=>{notice('');await status();reference(selected)}
function stopChecks(){
  clearTimeout(pairTimer)
  pairedUntil=0
}
const onBroker=()=>!document.hidden&&panel.isConnected&&!panel.hidden
async function checkOtherDevice(){
  clearTimeout(pairTimer)
  if(!onBroker()||!el('otherDevice').open||!pairedUntil)return
  if(Date.now()>=pairedUntil){
    el('pairStatus').textContent='已暫停自動檢查'
    stopChecks()
    return
  }
  if(!busy)await status()
  if(pairedUntil&&el('otherDevice').open)pairTimer=setTimeout(checkOtherDevice,5000)
}
function startChecks(){
  pairedUntil=Date.now()+300000
  el('pairStatus').textContent='等候另一部裝置 · 最長 5 分鐘'
  checkOtherDevice()
}
el('otherDevice').ontoggle=()=>el('otherDevice').open?startChecks():stopChecks()
el('pairRefresh').onclick=startChecks
function foreground(){
  if(!onBroker()||busy)return
  if(pairedUntil)checkOtherDevice()
  else status()
}
function renderMarket(){
 const day=market?.session
 el('session').textContent=market?.confirmed?'美東 '+day+' · 美元 · 非即時報價':'未能取得已確認收市資料'
 el('coverage').textContent=market?.confirmed&&!market.total?'按同一交易日嘅不復權收市價比對。':market?.total?'全市場有效報價（有效篩選嘅第一步） '+market.valid.toLocaleString()+' / '+market.total.toLocaleString()+' 隻':'研究數據暫時未能讀取。'
 el('watch').replaceChildren()
 for(const code of watch){
   const row=stock('US.'+code)
   const btn=create('button',null,'quote'+(selected==='US.'+code?' selected':''))
   btn.append(create('strong',code),create('b',money(row?.close)),create('span',row?.iv?'估值 '+amount(row.iv):'估值待核實'))
   btn.onclick=()=>choose('US.'+code)
   btn.disabled=busy
   el('watch').append(btn)
 }
}
function choose(symbol){
 el('symbol').value=symbol.replace(/^US\./,'')
 el('quoteCard').scrollIntoView({block:'start'})
 el('search').requestSubmit()
}
function dossier(symbol){
 const b=el('dossier'),ticker=symbol.slice(3)
 b.hidden=!(actions&&symbol.startsWith('US.')&&Object.hasOwn(window.__STOCKS__||{},ticker))
 b.textContent='查看 '+ticker+' 個股分析'
 b.onclick=()=>actions?.openStock(ticker)
}
function reference(symbol){
 dossier(symbol)
 const root=el('result'),row=stock(symbol)
 root.replaceChildren()
 if(row) {
   pair(root,symbol+' · '+market.session,money(row.close))
   pair(root,'Jarvis 基準估值',money(row.iv))
   if(row.note)root.append(create('small',row.note,'warn'))
 } else if(symbol.startsWith('US.'))root.append(create('p','暫無可核實嘅 Jarvis 收市參考。','muted'))
 if(!quotes)root.append(create('p','連接行情後，撳「核對」查閱富途報價同最近 30 條日線。','muted'))
}
function draw(bars,root,currency) {
 const ns='http://www.w3.org/2000/svg'
 const svg=document.createElementNS(ns,'svg')
 svg.setAttribute('viewBox','0 0 440 82')
 svg.setAttribute('preserveAspectRatio','none')
 svg.setAttribute('class','chart')
 svg.setAttribute('aria-hidden','true')
 const path=document.createElementNS(ns,'path')
 const nums=bars.map(b=>b.close),min=Math.min(...nums),range=Math.max(...nums)-min
 path.setAttribute('d',nums.map((p,i)=>(i?'L':'M')+i*440/(nums.length-1)+' '+(range?76-70*(p-min)/range:41)).join(' '))
 svg.append(path)
 root.append(svg,create('small',bars[0].date+' 至 '+bars.at(-1).date+' · '+currency+' · 不復權日線'))
}
function quote(data){
 const root=el('result'),{symbol,snapshot:s,bars}=data
 const us=symbol.startsWith('US.'),cur=us?'USD':'HKD',row=stock(symbol)
 if(s) {
   pair(root,'富途快照 · '+(s.name||symbol),money(s.last_price,cur))
   const when=s.time>0?new Date(s.time).toLocaleString('zh-HK',{timeZone:us?'America/New_York':'Asia/Hong_Kong',hour12:false}):s.date||'時間未提供'
   root.append(create('p',(us?'美東 ':'香港 ')+when+' · 延遲視乎行情權限','muted'))
   if(s.book){
     const {bid,ask,bidAt,askAt}=s.book
     const stamp=n=>new Date(n).toLocaleTimeString('zh-HK',{timeZone:us?'America/New_York':'Asia/Hong_Kong',hour12:false})
     pair(root,'買盤 · '+stamp(bidAt),amount(bid,4)+' '+cur)
     pair(root,'賣盤 · '+stamp(askAt),amount(ask,4)+' '+cur)
     pair(root,'快照差價',amount((ask-bid)*20000/(bid+ask),2)+' 基點')
     root.append(create('small','只代表上述時間嘅買賣盤，未計佣金、平台費或滑價。'))
   }else root.append(create('p','買賣盤或雙邊時間未齊，差價待核。','muted warn'))
   if(s.prev_close_price>0) pair(root,'較前收市',percent((s.last_price/s.prev_close_price-1)*100))
 } else root.append(create('p','富途快照 · '+reason(data.snapshotError),'muted warn'))
 if(!bars.length){root.append(create('p','日線 · '+reason(data.historyError),'muted warn'));return}
 if(bars.length>1)draw(bars,root,cur)
 pair(root,'最新日線 · '+bars.at(-1).date,money(bars.at(-1).close,cur))
 if(row?.close>0) {
   const same=bars.find(b=>b.date===market.session)
   if(!same)root.append(create('p','富途未有同日收市價，略過比對。','muted warn'))
   else {
     const delta=(same.close/row.close-1)*100
     const conflict=Math.abs(delta)>1
     if(conflict)discrepancies.add(symbol);else discrepancies.delete(symbol)
     actions?.mismatch(symbol.slice(3),conflict)
     if(lastPortfolio)renderPortfolio(lastPortfolio)
     pair(root,'富途同日收市 · '+same.date,money(same.close,cur))
     pair(root,'較 Jarvis 收市價',percent(delta),Math.abs(delta)>1?'warn':'good')
     if(Math.abs(delta)>1)root.append(create('p','差距超過 1%，請核對拆股及公司行動。原有研究數據維持不變。','muted warn'))
   }
 }
}
async function read(body,root,render){
 if(busy)return
 busy=true;notice('')
 const wait=create('p','正向富途查詢…','muted')
 root.append(wait)
 const buttons=[...panel.querySelectorAll('button:not(:disabled),select,input:not([type=hidden])')]
 buttons.forEach(n=>n.disabled=true)
 try{render(await request('/read',body))}
 catch(e){
   if(e.message==='reauth'||e.message==='changed'){
    notice(e.message)
    await status()
    if(onBroker())el('notice').scrollIntoView({block:'nearest'})
    return
   }
   const message=body.action==='accounts'&&e.message==='permission'
    ?'富途未授予此賬戶嘅查閱權限。請核對富途授權頁嘅賬戶選擇。代碼 F04。'
    :body.action==='accounts'&&e.message==='broker'
    ?'富途回覆查詢失敗，請稍後再試。代碼 F05。':reason(e.message)
  root.append(create('p',message,'warn'))
  if(body.action==='accounts')el('accounts').textContent='重新讀取賬戶列表'
 }finally{wait.remove();busy=false;buttons.forEach(n=>n.disabled=false)}
}
el('search').onsubmit=async e=>{
 e.preventDefault()
 if(busy)return
 const sym=norm(el('symbol').value)
 if(!/^(US\.[A-Z][A-Z0-9.-]{0,13}|HK\.\d{5})$/.test(sym)){
   el('result').replaceChildren(create('p',reason('symbol'),'warn'));return
 }
 selected=sym;renderMarket();reference(sym)
 if(quotes)await read({action:'quote',symbol:sym},el('result'),quote)
}
const clearPortfolio=()=>{lastPortfolio=null;el('portfolioData').replaceChildren()}
el('accounts').onclick=()=>{
 clearPortfolio()
 el('portfolio').hidden=true
 el('account').replaceChildren()
 read({action:'accounts'},el('portfolioData'),({accounts})=>{
  el('accounts').textContent='更新賬戶列表'
  if(!accounts.length){el('portfolioData').append(create('p','未有可讀取嘅賬戶，請核對富途授權範圍。'));return}
  if(accounts.length>1) {
    const prompt=new Option('請選擇富途賬戶','',true,true)
    prompt.disabled=true
    el('account').add(prompt)
  }
  el('account').required=true
  for(const {key,label} of accounts)el('account').add(new Option(label,key))
  el('portfolio').hidden=false
 })
}
el('currency').onchange=el('account').onchange=clearPortfolio
const discrepancies=new Set()
let lastPortfolio=null
// This reconciliation runs only in the visible account view. No raw
// confirmations, fees or identifiers go to storage or public market data.
function settlement(card,p) {
 const view=create('details')
 view.append(create('summary','用成交單核對費用'))
 view.append(create('p','只計呢一筆美元交易，按成交單嘅實際交收總額核數。唔會更改持倉或日誌。','muted'))
 const form=create('form'), direction=create('select')
 direction.setAttribute('aria-label','成交方向')
 for(const [k,label] of [['buy','買入 · 實付'],['sell','賣出 · 實收']])direction.add(new Option(label,k))
 form.append(direction)
 for(const [name,title] of [['quantity','成交股數'],['price','每股成交價'],['net','交收總額'],['fees','總費用']]){
   const label=create('label',title),input=create('input')
   input.name=name
   input.type='number';input.inputMode='decimal';input.required=true
   input.min=name==='fees'?'0':'0.000001';input.step='any'
   label.append(input);form.append(label)
 }
 const result=create('p','請輸入成交單四項數值。','muted')
 result.setAttribute('role','status')
 form.onsubmit=e=>e.preventDefault()
 form.oninput=()=>{
   const [qty,price,net,fees]=['quantity','price','net','fees'].map(k=>form.elements.namedItem(k).valueAsNumber)
   const gross=qty*price, buy=direction.value==='buy'
   result.className='warn'
   if(![qty,price,net,fees,gross].every(n=>Number.isFinite(n)&&n<=1e12)||!(qty>0&&price>0&&net>0&&fees>=0)){
     result.textContent='資料未齊或金額無效，費用待核。';return
   }
   if(Math.round((gross+(buy?fees:-fees))*100)!==Math.round(net*100)){
     result.textContent='交收總額同成交金額、費用唔相符。請核對幣別、方向及四捨五入。';return
   }
   result.className='good'
   result.textContent=p.code+' · 輸入金額吻合。每股'+(buy?'實付':'實收')+' US$'+amount(net/qty,4)+' · 費用 '+money(fees)+'，佔成交額 '+amount(fees/gross*100,4)+'%。'
 }
 view.append(form,result);card.append(view)
}
function renderPortfolio(payload){
 const {funds,positions,fundsError,positionsError,accountRef}=payload
 el('portfolioData').replaceChildren()
 lastPortfolio=payload
 const stamp=payload.received||=new Date()
 const root=el('portfolioData')
 root.append(create('small','查詢完成時間（香港） '+stamp.toLocaleString('zh-HK',{timeZone:'Asia/Hong_Kong',hour12:false})))
 if(funds) {
   const totals=create('div',null,'stats')
   for(const [key,label] of Object.entries({total_assets:'總資產',cash:'現金',market_val:'持倉市值',unrealized_pl:'未實現盈虧'})){
    const item=create('div')
    item.append(create('small',label+' · '+funds.currency),create('b',amount(funds[key])))
    totals.append(item)
   }
   root.append(totals)
 } else root.append(create('p','資產 · '+reason(fundsError),'warn'))
 if(funds&&Array.isArray(positions)){
   const known=positions.filter(p=>p.cost_price>0).length
   root.append(create('p','唯讀查詢完成 · '+positions.length+' 項持倉，'+known+' 項有成本。未計買賣差價及逐筆費用。','muted'))
 }else root.append(create('p','只收到部分資料，未能確認完整同步。','warn'))
 if(!positions){root.append(create('p','持倉 · '+reason(positionsError),'warn'));return}
 if(!positions.length)root.append(create('p','呢個賬戶暫時冇持倉。'))
 const local=actions?.holdings()||[]
 const same=p=>accountRef && p?.accountRef===accountRef
 const seen=new Map(), changes=[]
 for(const p of positions)seen.set(p.code,(seen.get(p.code)||0)+1)
 const equity=funds?.currency==='USD'&&funds.total_assets>0?funds.total_assets:null
 let risk=0,included=0
 const cards=positions.map(p=>{
   const valid=/^US\.[A-Z][A-Z0-9.-]{0,13}$/.test(p.code)
   const ticker=valid?p.code.slice(3):''
   const prior=local.find(x=>x.ticker===ticker)
   const matched=same(prior)
   const conflict=prior?.accountRef&&!matched
   const eligible=valid&&p.side==='LONG'&&p.currency==='USD'&&p.qty>0&&p.cost_price>0&&seen.get(p.code)===1
   const stop=eligible?(matched?prior.stopPx:Number((p.cost_price*.92).toFixed(2))):null
   const basis=eligible?Math.max(0,p.cost_price-stop)*p.qty:null
   const rec=eligible?stock(p.code):null
   const suspect=discrepancies.has(p.code)
   const triggered=rec?.close>0&&!suspect&&rec.close<=stop
   const current=eligible&&p.nominal_price>0&&p.nominal_price<=stop
   if(eligible){
     included++;risk+=basis
     if(!conflict&&(!matched||prior.shares_held!==p.qty||prior.avg_cost_basis!==p.cost_price)){
       changes.push({ticker,qty:p.qty,cost:p.cost_price,price:p.nominal_price,existing:prior?.position_id,
         text:(prior?(matched?'更新 ':'連結本機 '):'新增 ')+ticker+' · '+(prior?prior.shares_held+' → ':'')+p.qty+' 股 · 成本 '+(prior?amount(prior.avg_cost_basis)+' → ':'')+money(p.cost_price)})
     }
   }
   const card=create('article',null,'holding')
   const head=create('div',null,'line')
   const btn=create('button',p.code||p.name||'—')
   btn.disabled=!valid&&!/^HK\.\d{5}$/.test(p.code)
   btn.onclick=()=>choose(p.code)
   head.append(btn,create('small',(p.side==='LONG'?'長倉':p.side==='SHORT'?'短倉':'方向待核對')+' · '+(p.qty??'—')+' 股 · '+(p.currency||'—')))
   card.append(head)
   const cash=n=>money(n,p.currency||'?')
   pair(card,'賬戶報價 · 時效按權限',cash(p.nominal_price))
   pair(card,'未實現盈虧',cash(p.unrealized_pl),p.unrealized_pl<0?'warn':'')
   if(eligible){
     pair(card,(matched?'自訂或已確認':'預設 −8%')+' 風控價',money(stop))
     if(suspect)card.append(create('p','同日收市偏差逾 1% · 請核對拆股，暫停收市判斷。','warn'))
     else if(!rec)card.append(create('p','收市資料待核實，未能判斷收市止蝕。','warn'))
     if(triggered||current)card.append(create('p',(triggered?market.session+' 收市 '+money(rec.close)+' ':'')+(current?'賬戶報價 ':'')+'觸及風控價 · 請核對，未有落單。','warn'))
     if(conflict)card.append(create('p','本機同名持倉屬另一賬戶，已分開計算，禁止覆蓋。','warn'))
   }else card.append(create('p','未計入美元熱度 · 限獨立代號、正成本及正股數的美元美股長倉。','warn'))
   const more=create('details')
   more.append(create('summary','成本、市值及研究'))
   pair(more,'每股成本',cash(p.cost_price));pair(more,'市值',cash(p.market_val))
   if(rec){
     pair(more,market.session+' 美東收市',money(rec.close))
     pair(more,'研究基準估值',money(rec.iv))
     more.append(create('small',rec.note||'估值只供研究','warn'))
   }
   more.append(create('small','富途持倉成本按帳戶口徑顯示，未能單憑均價核實逐筆費用。'))
   card.append(more)
   if(valid&&p.currency==='USD')settlement(card,p)
   return {card,priority:triggered||current?2:suspect?1:0,basis:basis||0}
 })
 const scope='美元長倉 '+included+' / '+positions.length
 const heat=equity&&included?amount(100*risk/equity)+'%':'未能計算'
 pair(root,'富途試算 · '+scope,heat,included<positions.length||!equity?'warn':'good')
 root.append(create('small',!equity?'請以美元查詢並核對正數總資產。':'計劃風險 '+money(risk)+' ÷ 總資產 '+money(equity)+'。未涵蓋倉位不計入，並非最大損失。'))
 if(!actions)root.append(create('p','研究載入前僅按預設風控價試算。','warn'))
 for(const {card} of cards.sort((a,b)=>b.priority-a.priority||b.basis-a.basis))root.append(card)
 if(actions && accountRef){
   for(const prior of local.filter(same)){
     if(!seen.has('US.'+prior.ticker)&&positions.every(p=>p.code)){
       changes.push({ticker:prior.ticker,existing:prior.position_id,remove:true,
         text:'本次未見 '+prior.ticker+' · 核實已售出後才移除本機 '+prior.shares_held+' 股'})
     }
   }
   const details=create('details',null,'add')
   details.open=true
   details.append(create('summary','核對本機差異 · '+changes.length+' 項'))
   details.append(create('p','勾選才更新本機。只在本機保存匿名賬戶標記、股數及成本。新倉日期預設今日，風控價為成本低 8%，舊倉保留自訂止蝕。','muted'))
   const picks=changes.map(entry=>{
     const label=create('label',null,'pick'),cb=create('input')
     cb.type='checkbox';label.append(cb,create('span',entry.text));details.append(label)
     return {cb,entry}
   })
   const capital=create('input');capital.type='checkbox';capital.id='use-equity'
   const cap=create('label',null,'equityChoice')
   cap.append(capital,create('span','本機本金採用今次美元總資產 '+money(equity)))
   if(equity)details.append(cap)
   const add=create('button','確認更新本機試算','primary')
   add.disabled=true
   const refresh=()=>{
     const links=new Set(picks.filter(x=>x.cb.checked).map(x=>x.entry.existing))
     capital.disabled=!equity||local.some(x=>!same(x)&&!links.has(x.position_id))
     if(capital.disabled)capital.checked=false
     add.disabled=!capital.checked&&!picks.some(x=>x.cb.checked)
   }
   details.onchange=refresh;refresh()
   if(local.some(x=>!same(x)))details.append(create('small','本機包含未連結或其他賬戶持倉，須先核對才可採用此本金。','warn'))
   add.onclick=()=>{
     refresh()
     if(add.disabled)return
     const selected=picks.filter(x=>x.cb.checked).map(x=>x.entry)
     if(selected.some(x=>x.existing)&&!confirm('只會改動已勾選的本機紀錄，富途維持唯讀。確認更新？'))return
     actions.addPositions(selected,accountRef,capital.checked?equity:null)
     details.remove()
   }
   details.append(add)
   root.append(details)
 }
 if(market?.confirmed)root.append(create('p','估值基於 '+market.session+' 研究。只匹配有可核實數據嘅美元美股。','muted'))
}
el('portfolio').onsubmit=e=>{
 e.preventDefault();clearPortfolio()
 if(!el('account').value)return
 read({action:'portfolio',key:el('account').value,currency:el('currency').value},el('portfolioData'),renderPortfolio)
}
window.addEventListener('pageshow',e=>{if(e.persisted)foreground()})
window.addEventListener('focus',()=>{if(connecting||waiting||pairedUntil)foreground()})
document.addEventListener('visibilitychange',foreground)
window.addEventListener('pagehide',()=>{
  clearTimeout(pairTimer)
  clearTimeout(resumeTimer)
  clearPortfolio();el('account').replaceChildren();el('portfolio').hidden=true;el('result').replaceChildren()
})
if(start?.[1])selected='US.'+start[1]
if(auth||returningFromLogin){
 try{
   const pending=sessionStorage.getItem(tickerPending)
   if(/^US\.[A-Z][A-Z0-9.-]{0,13}$|^HK\.\d{5}$/.test(pending))selected=pending
   sessionStorage.removeItem(tickerPending)
 }catch{}
}
el('symbol').value=selected.replace(/^US\./,'')
let ready
window.jarvisBroker={
 startInFutu:!!(auth||start||joining||returningFromLogin),
 startSymbol:'',
 mount(slot,bridge,early=false){
   actions=bridge
   slot.append(panel)
   panel.hidden=false
   const meta=window.__META__
   if(meta&&!market) {
       const audit=meta.full_market_audit||{}
       const stocks={}
       for(const [symbol,{row}] of Object.entries(window.__STOCKS__)){
         if(row?.quote_date!==meta.as_of_date||row.quote_hold!==false||!(row.price>0))continue
         const note=[row.confidence,row.gate==='REJECTED_TRAP'?'財報風險否決 · '+(row.flags||[]).join(' · '):'',row.financial_hold?'財報待核實':''].filter(Boolean).join(' · ')
         stocks[symbol]={close:row.price,note,iv:!row.financial_hold&&!row.supplement&&row.iv_base>0?row.iv_base:null}
       }
       market={session:meta.as_of_date,confirmed:audit.session_confirmed===true,stocks,
          total:audit.total_exchange_equities||audit.sec_exchange_total||0,
          valid:audit.full_market_funnel?.total_evaluated||0}
     renderMarket()
     if(!el('result').querySelector('svg'))reference(selected)
   }
   if(!ready){
     ready=status().then(()=>{
       renderMarket()
       reference(selected)
     })
     if(start)history.replaceState(null,'','/')
   } else if(pairedUntil||connecting||waiting)foreground()
   if(!meta&&!early)request('/market').then(data=>{market=data;renderMarket();reference(selected)}).catch(()=>{})
   if(lastPortfolio)renderPortfolio(lastPortfolio)
   dossier(selected)
 },
 selectSymbol(ticker){
   if(!/^[A-Z][A-Z0-9.-]{0,13}$/.test(ticker))return
   ready.then(()=>{
     if(!busy&&panel.isConnected)choose('US.'+ticker)
   })
 }
}
el('health').onclick=async()=>{
 el('health').disabled=true
 el('healthResult').textContent='檢查富途授權服務同 MCP 端點…'
 try {
   const {issuer,mcp,config,saved}=await request('/health')
   el('healthResult').textContent=issuer===200&&mcp===401&&config?'富途授權服務同 MCP 端點可以連線。呢項測試唔會讀取你嘅賬戶。':'未能確認連線。授權服務 '+issuer+' · MCP '+mcp+' · 設定'+(config?'正常':'待核實')
   el('healthResult').textContent+=saved?' 加密儲存正常。':' 未能確認加密儲存。'
 }catch{el('healthResult').textContent='未能完成連線測試，請稍後再試。'}
 finally{el('health').disabled=false}
}

})()
