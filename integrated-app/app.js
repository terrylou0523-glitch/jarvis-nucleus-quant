'use strict'
;(()=>{
const panel=document.getElementById('broker-panel')
panel.remove()
let actions=null
const el=id=>panel.querySelector('#'+id)
const start=location.hash.match(/^#futu(?:=([A-Z][A-Z0-9.-]{0,13}))?$/)
const tickerPending='jarvis.futu.pending'
const rememberSymbol=()=>{try{sessionStorage.setItem(tickerPending,selected)}catch{}}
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
  ok:'富途授權完成。你可以核對報價或讀取已授權賬戶。',bye:'本機已中斷連線。如要撤銷富途端授權，請到富途控制台處理。',
  cancel:'今次未完成授權。',state:'驗證已過期或瀏覽器唔相符，請喺同一瀏覽器重新連接。',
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
  n.className=['ok','bye'].includes(k)?'good':'warn'
}
const auth=new URL(location.href).searchParams.get('auth')
if(auth) {history.replaceState(null,'','/');notice(auth)}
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
 try {
   const {scope,preview,csrf:proof}=await request('/status')
   csrf=proof||''
   el('connectProof').value=el('disconnectProof').value=csrf
   quotes=scope.includes('quote:read');trade=scope.includes('trade:read')
   el('status').textContent=preview?'預覽模式':scope?'已授權 · 唯讀':'尚未連接'
   el('status').classList.toggle('good',!!scope)
   el('both').disabled=el('prices').disabled=preview
   el('connect').hidden=quotes&&trade
   el('both').textContent=quotes?'加連持倉':'連接行情及持倉'
   el('prices').hidden=quotes
   el('heading').textContent='富途牛牛'
   if(scope)el('intro').textContent='已授權'+[quotes?'行情':'',trade?'資產及持倉':''].filter(Boolean).join('、')+'。每次查詢由你啟動，無法下單、撤單或修改自選股。'
   el('disconnect').hidden=!scope
   el('accountActions').hidden=!trade
   el('accountHint').textContent=trade?'先讀取賬戶列表，再揀賬戶同結算貨幣。個別持倉按原幣顯示。':'授權後揀選賬戶，再查詢結算貨幣、持倉成本、市值及未實現盈虧。'

 } catch(e) {el('status').textContent='連線未確認';notice(e.message)}
}
function renderMarket(){
 const day=market?.session
 el('session').textContent=market?.confirmed?'美東 '+day+' · 美元 · 非即時報價':'未能取得已確認收市資料'
 el('coverage').textContent=market?.confirmed&&!market.total?'按同一交易日嘅不復權收市價比對。':market?.total?'全市場有效篩選 '+market.valid.toLocaleString()+' / '+market.total.toLocaleString()+' 隻':'研究數據暫時未能讀取。'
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
   if(e.message==='reauth'){location.replace('/?auth=reauth');return}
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
const clearPortfolio=()=>el('portfolioData').replaceChildren()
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
function renderPortfolio({funds,positions,fundsError,positionsError}){
 const root=el('portfolioData')
 root.append(create('small','查詢完成時間（香港） '+new Date().toLocaleString('zh-HK',{timeZone:'Asia/Hong_Kong',hour12:false})))
 if(funds) {
   const totals=create('div',null,'stats')
   for(const [key,label] of Object.entries({total_assets:'總資產',cash:'現金',market_val:'持倉市值',unrealized_pl:'未實現盈虧'})){
    const item=create('div')
    item.append(create('small',label+' · '+funds.currency),create('b',amount(funds[key])))
    totals.append(item)
   }
   root.append(totals)
 } else root.append(create('p','資產 · '+reason(fundsError),'warn'))
 if(!positions){root.append(create('p','持倉 · '+reason(positionsError),'warn'));return}
 if(!positions.length){root.append(create('p','呢個賬戶暫時冇持倉。'));return}
 const scroll=create('div',null,'scroll'),table=create('table'),head=create('tr')
 for(const h of ['股票','方向','原幣','數量','成本價','賬戶報價','市值','未實現盈虧','Jarvis 基準估值'])head.append(create('th',h))
 table.append(head)
 for(const p of positions){
   const r=create('tr'),name=create('td')
   if(/^(US\.[A-Z][A-Z0-9.-]{0,13}|HK\.\d{5})$/.test(p.code)){
     const btn=create('button',p.code);btn.onclick=()=>choose(p.code);name.append(btn)
   }else name.textContent=p.code||p.name||'—'
   r.append(name)
   const row=p.currency==='USD'?stock(p.code):null
   for(const v of [p.side==='LONG'?'長倉':p.side==='SHORT'?'短倉':p.side||'—',p.currency||'—',p.qty??'—',amount(p.cost_price),amount(p.nominal_price),amount(p.market_val),amount(p.unrealized_pl),money(row?.iv)])r.append(create('td',v))
   table.append(r)
 }
 scroll.append(table);root.append(scroll)
 if(actions) {
   const details=create('details',null,'add')
   const candidates=new Map()
   for(const p of positions) {
     if(p.side!=='LONG'||p.currency!=='USD'||!/^US\.[A-Z][A-Z0-9.-]{0,13}$/.test(p.code)||!(p.qty>0)||!(p.cost_price>0))continue
     const ticker=p.code.slice(3)
     if(actions.isHeld(ticker))continue
     candidates.set(ticker,candidates.has(ticker)?null:{ticker,qty:p.qty,cost:p.cost_price,price:p.nominal_price})
   }
   const picks=[]
   details.append(create('summary','揀選美股加入本機風控'))
   details.append(create('p','只加入新嘅美元美股長倉，股數同成本會儲存喺呢部裝置。入倉日預設今日，風控價預設成本低 8%。請按實際情況調整。'))
   for(const entry of candidates.values()) {
     if(!entry)continue
     const label=create('label',null,'pick'),cb=create('input')
     cb.type='checkbox'
     label.append(cb,create('span',entry.ticker+' · '+entry.qty+' 股 · 成本 '+money(entry.cost)))
     details.append(label);picks.push({cb,entry})
   }
   if(picks.length){
     const add=create('button','加入已選持倉','primary')
     add.disabled=true
     details.onchange=()=>{add.disabled=!picks.some(x=>x.cb.checked)}
     add.onclick=()=>{
       const chosen=picks.filter(x=>x.cb.checked&&!actions.isHeld(x.entry.ticker)).map(x=>x.entry)
       if(!chosen.length)return
       actions.addPositions(chosen)
       details.remove()
     }
     details.append(add)
     root.append(details)
   } else root.append(create('p','未有可新增嘅美元美股長倉，已持有、重複或資料不全嘅股票會略過。','muted'))
 }
 if(market?.confirmed)root.append(create('p','估值基於 '+market.session+' 研究。只匹配有可核實數據嘅美元美股。','muted'))
}
el('portfolio').onsubmit=e=>{
 e.preventDefault();clearPortfolio()
 if(!el('account').value)return
 read({action:'portfolio',key:el('account').value,currency:el('currency').value},el('portfolioData'),renderPortfolio)
}
window.addEventListener('pageshow',e=>{if(e.persisted)location.reload()})
window.addEventListener('pagehide',()=>{clearPortfolio();el('account').replaceChildren();el('result').replaceChildren()})
if(start?.[1])selected='US.'+start[1]
if(auth){
 try{
   const pending=sessionStorage.getItem(tickerPending)
   if(/^US\.[A-Z][A-Z0-9.-]{0,13}$|^HK\.\d{5}$/.test(pending))selected=pending
   sessionStorage.removeItem(tickerPending)
 }catch{}
}
el('symbol').value=selected.replace(/^US\./,'')
let ready
window.jarvisBroker={
 startInFutu:!!(auth||start),
 startSymbol:'',
 mount(slot,bridge){
   actions=bridge
   slot.append(panel)
   panel.hidden=false
   if(!ready) {
     const meta=window.__META__
     if(meta) {
       const audit=meta.full_market_audit||{}
       const stocks={}
       for(const [symbol,{row}] of Object.entries(window.__STOCKS__)){
         if(row?.quote_date!==meta.as_of_date||row.quote_hold!==false||!(row.price>0))continue
         stocks[symbol]={close:row.price,iv:!row.financial_hold&&!row.supplement&&row.iv_base>0?row.iv_base:null}
       }
       market={session:meta.as_of_date,confirmed:audit.session_confirmed===true,stocks,
          total:audit.total_exchange_equities||audit.sec_exchange_total||0,
          valid:audit.full_market_funnel?.total_evaluated||0}
     }
     ready=Promise.all([status(),meta?null:request('/market').then(data=>market=data).catch(()=>null)]).then(()=>{
       renderMarket()
       reference(selected)
     })
     if(start)history.replaceState(null,'','/')
   }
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
   const {issuer,mcp,config}=await request('/health')
   el('healthResult').textContent=issuer===200&&mcp===401&&config?'富途授權服務同 MCP 端點可以連線。呢項測試唔會讀取你嘅賬戶。':'未能確認連線。授權服務 '+issuer+' · MCP '+mcp+' · 設定'+(config?'正常':'待核實')
 }catch{el('healthResult').textContent='未能完成連線測試，請稍後再試。'}
 finally{el('health').disabled=false}
}

})()
