'use strict';
(()=>{
const $=id=>document.getElementById(id), txt=(id,s)=>$(id).textContent=s, node=(k,s)=>{const el=document.createElement(k);el.textContent=s;return el}
const usd=n=>n.toLocaleString('en-US',{style:'currency',currency:'USD',maximumFractionDigits:4}), slots={core:'核心',dynamic:'動態',dip:'逆向'}, sessions={OPEN:'開市部署',CLOSE:'收市覆盤',CHECK:'系統檢查'}
let state,loading=false,toastTime,requestId,originalRev,prevBody
const notice=msg=>{clearTimeout(toastTime);txt('toast',msg);$('toast').hidden=false;toastTime=setTimeout(()=>$('toast').hidden=true,5000)}
const hk=d=>new Date(d).toLocaleString('zh-HK',{timeZone:'Asia/Hong_Kong',hour12:false})
function alerts(){return window.Notification?.permission==='granted'&&localStorage.getItem('jarvisV6alert')==='yes'}
function label(){txt('notify',alerts()?'通知已開':'開啟通知')}
$('notify').onclick=async()=>{
 try{
 if(alerts()){localStorage.removeItem('jarvisV6alert');label();return}
 if(!window.Notification||await Notification.requestPermission()!=='granted')throw Error()
 localStorage.setItem('jarvisV6alert','yes');label();notice('已開啟本頁通知')
 }catch{notice('此瀏覽器未允許桌面通知，請使用 ChatGPT 推送')}
}
function reconcile(s,scan){
 const latest=s.reports[0]
 const day=scan?.session
 const valid=/^\d{4}-\d{2}-\d{2}$/.test(day)&&scan.expected_session===day
 const report=valid&&s.reports.find(r=>r.id===day+'-CLOSE'&&r.session==='CLOSE'&&r.date===day)
 const current=valid&&Number.isFinite(Date.parse(scan.next_at))&&Date.now()<Date.parse(scan.next_at)+45*60000
 const synced=current&&report&&latest===report
 const is712=report&&/\bV?7\.12\b/i.test(report.model||'')
 txt('delivery',valid?'GitHub 收市日 '+day+' · '+(report?'日誌有同日收市紀錄':'未見同日收市紀錄')+(current?'':' · 更新逾時或待核'):'市場快照未能核對。')
 const ai=scan?.models
 txt('models',(ai?.live_response===true&&ai.provider?'大市簡報 '+ai.provider+' · 香港 '+hk(ai.generated_at):'大市模型回覆待核')+'。'+(is712?'同日報告標示 V7.12。':'未核實同日 V7.12 報告。')+'大市簡報唔代表已完成雙模型覆核。')
 return !!(synced&&scan.ready===true&&scan.entry_ready===true)
}
function render(s,scan){
 const current=reconcile(s,scan)
 const latest=s.reports[0],r=latest||{}
 txt('session',latest?r.date+'　'+sessions[r.session]:'V6.2　等待報告')
 txt('time',latest?'香港 '+hk(r.updated):'')
 txt('status',r.status||'')
 txt('action',!latest?'尚未收到正式報告':current?'已核對同日收市紀錄':'只供查閱歷史紀錄')
 txt('reason',latest?'原文及風險提示見下方開市與收市紀錄。':'第一份報告寫入後會自動更新。')
 txt('next',current?'交易前須獨立核實持倉、費用及即時報價。':'等待可核實資料')
 txt('allocation',current&&r.allocation?r.allocation:'未核實現行配置，請勿沿用歷史比例。')
 $('context').replaceChildren(node('h2','市場與風險'))
 for(const [k,t] of Object.entries({market:'市場',risk:'風險',model:'模型',events:'焦點',review:'預測覆盤'}))if(r[k])$('context').append(node('p',t+'　'+r[k]))
 if(!r.market)$('context').append(node('p','等待市場數據'))
 $('stocks').replaceChildren()
 for(const sym of ['SPYM','QQQM']){
  const p=s.positions[sym],el=node('div','');el.className='row'
  el.append(node('b',sym),node('span',p?.qty?'均價 '+usd(p.cost/p.qty):'未有持倉'),node('b',(p?.qty||0)+' 股'));$('stocks').append(el)
 }
 $('fills').replaceChildren()
 for(const f of [...s.fills].reverse())$('fills').append(node('p',f.date+' · '+slots[f.bucket]+' · '+f.ticker+' '+(f.qty>0?'+':'')+f.qty+' 股 @ '+usd(f.price)+(f.snapshot?'　截圖成本，費用待核':'　費用 '+usd(f.fee))))
 $('history').replaceChildren()
 for(const rec of s.reports){
  const el=node('details','');el.append(node('summary',rec.date+'　'+sessions[rec.session]+'　'+rec.action))
  for(const k of ['reason','next','allocation','market','risk','model','events','review','status'])if(rec[k])el.append(node('p',rec[k]))
  $('history').append(el)
 }
}
async function refresh(){
 if(loading)return
 loading=true
 try{
 const [res,scan]=await Promise.all([fetch('/api/v6',{cache:'no-store'}),
   fetch('/scan-status.json',{cache:'no-store',signal:AbortSignal.timeout(7000)})
    .then(r=>r.ok?r.json():null).then(data=>data?.format===1?data.scan:null).catch(()=>null)])
 if(!res.ok)throw Error()
 const s=await res.json()
 const r=s.reports[0],last=localStorage.getItem('jarvisV6seen')
 if(r&&((last&&last!==r.id)||(!last&&state))){
  notice(sessions[r.session]+'已更新')
  if(alerts())try{new Notification('Jarvis · '+sessions[r.session]+'已更新',{tag:'jarvis-v6-'+r.id,body:'開啟私人日誌查看詳情'})}catch{}
 }
 if(r)localStorage.setItem('jarvisV6seen',r.id)
 state=s;render(s,scan);txt('error','');$('add').disabled=!s.reports.length
 }catch{txt('error','無法同步。請檢查登入或網絡，舊資料只供參考。');$('add').disabled=true}
 finally{loading=false}
}
$('reload').onclick=refresh
const form=$('trade'),f=form.elements
function estimate(){
 if(f.fee.value===''){txt('estimate','費用未填，請按成交單核實。');return}
 const n=Number(f.qty.value)*Number(f.price.value)*Number(f.direction.value)+Number(f.fee.value)
 txt('estimate',(n<0?'預計收回 ':'預計支出 ')+usd(Math.abs(n)))
}
$('add').disabled=true
$('add').onclick=()=>{
 if(!state||!state.reports.length)return
 form.reset();f.date.max=f.date.value=new Intl.DateTimeFormat('sv-SE',{timeZone:'America/New_York'}).format(new Date())
 originalRev=state.rev;requestId=crypto.randomUUID();prevBody=null
 txt('problem','');estimate();$('modal').showModal()
}
$('cancel').onclick=()=>$('modal').close()
form.oninput=estimate
form.onsubmit=async e=>{
 e.preventDefault()
 const payload={rev:originalRev,bucket:f.bucket.value,date:f.date.value,ticker:f.ticker.value,qty:Number(f.qty.value)*Number(f.direction.value),price:Number(f.price.value),fee:Number(f.fee.value)}
 if(prevBody&&prevBody!==JSON.stringify(payload)){txt('problem','請關閉視窗並核對上一筆是否已儲存。');return}
 prevBody=JSON.stringify(payload)
 $('submit').disabled=true
 try{
  const res=await fetch('/api/v6',{method:'POST',headers:{'Content-Type':'application/json','X-Jarvis-V6':'book'},body:JSON.stringify({...payload,id:requestId})})
  const data=await res.json()
  if(!res.ok){
   prevBody=null
   txt('problem',data.error==='balance'?'該分賬股數不足或日期早於上次紀錄。':data.error==='conflict'?'資料已更新，請關閉再核對。':'未能儲存，請核對輸入。')
   return
  }
  $('modal').close();notice('成交紀錄已儲存')
 }catch{txt('problem','結果未確定，請核對後再試。')}
 finally{$('submit').disabled=false;await refresh()}
}
label();refresh();setInterval(refresh,60000);document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()})
})();
