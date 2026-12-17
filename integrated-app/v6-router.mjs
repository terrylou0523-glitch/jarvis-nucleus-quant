
// Jarvis V6 — isolated R2 namespace. Requires owner-only Sites dispatch.
async function v6Route(request, env, headers, json) {
  const u=new URL(request.url), uid=request.headers.get('oai-authenticated-user-id')
  const svc=!uid && request.headers.get('x-jarvis-v6')==='engine' && !request.headers.has('origin') && !request.headers.has('sec-fetch-site')
  if((!env.PREVIEW_ONLY && u.origin!==ORIGIN) || !(svc||uid)) return json({error:'auth'},403)
  const bucket=env.BUCKET
  if(!bucket)return json({error:'storage'},503)
  const key='v6/private/state-v1.json'
  const item=await bucket.get(key)
  const state=item?await item.json():{reports:[],fills:[],owner:null}
  if(uid && state.owner && state.owner!==uid)return json({error:'owner'},403)
  const rev=item?.etag||'init'
  function view(){
    const positions={}
    for(const e of state.fills){
      const p=positions[e.ticker]??={qty:0,cost:0}
      if(e.qty>0)p.cost+=e.price*e.qty+e.fee
      else p.cost=p.qty?p.cost*(p.qty+e.qty)/p.qty:0
      p.qty+=e.qty
    }
    return {positions,fills:state.fills,reports:state.reports,rev}
  }
  if(request.method==='GET')return json(view())
  if(request.method==='HEAD')return json({ok:true})
  if(request.method!=='POST'||!request.headers.get('content-type')?.startsWith('application/json')||
    (!svc&&(request.headers.get('origin')!==u.origin||request.headers.get('x-jarvis-v6')!=='book')))return json({error:'access'},403)
  const raw=await request.text()
  if(raw.length>12000)return json({error:'size'},413)
  const b=JSON.parse(raw)
  const validDate=d=>typeof d==='string'&&/^\d{4}-\d\d-\d\d$/.test(d)&&Number.isFinite(Date.parse(d))&&new Date(d).toISOString().slice(0,10)===d&&d<=new Intl.DateTimeFormat('sv-SE',{timeZone:'America/New_York'}).format(new Date())
  if(!validDate(b.date)||typeof b.id!=='string'||!/^[a-zA-Z0-9_.:-]{5,90}$/.test(b.id))return json({error:'id'},400)
  const now=new Date().toISOString()
  function appendFill(b){
    if(!validDate(b.date)||typeof b.id!=='string'||!/^[a-zA-Z0-9_.:-]{5,90}$/.test(b.id))return false
    const {ticker,price,qty,fee,date,id,bucket:slot}=b
    if(!['SPYM','QQQM'].includes(ticker)||!['core','dynamic','dip'].includes(slot)||
      !Number.isSafeInteger(qty)||!qty||Math.abs(qty)>1e6||!Number.isFinite(price)||price<=0||price>1e6||
      !Number.isFinite(fee)||fee<0||fee>1e5)return false
    const history=state.fills.filter(x=>x.ticker===ticker&&x.bucket===slot)
    if(qty+history.reduce((s,e)=>s+e.qty,0)<0||history.some(e=>e.date>date))return false
    state.fills.push({id,ticker,price,qty,fee,date,bucket:slot,updated:now})
    return true
  }
  if(svc){
    if(!['OPEN','CLOSE','CHECK'].includes(b.session)||b.id!==b.date+'-'+b.session||
      !['action','reason','next','status'].every(k=>typeof b[k]==='string'&&b[k].trim()&&b[k].length<=600))return json({error:'report'},400)
    if(state.reports.some(x=>x.id===b.id))return json({ok:true,duplicate:true,id:b.id})
    const rec={id:b.id,date:b.date,session:b.session,updated:now}
    for(const k of ['action','reason','next','status','market','risk','review','allocation','events','model','linkText'])
      rec[k]=typeof b[k]==='string'?b[k].slice(0,800):''
    if(b.seed && !item && b.session==='CHECK'){
      const {id,date,ticker,price,qty}=b.seed
      if(!validDate(date)||!['SPYM','QQQM'].includes(ticker)||!Number.isSafeInteger(qty)||qty<=0||!Number.isFinite(price)||price<=0||typeof id!=='string')return json({error:'seed'},400)
      state.fills.push({id,ticker,price,qty,fee:0,date,bucket:'core',updated:now,snapshot:true})
    }
    if(b.fills!==undefined){
      if(!Array.isArray(b.fills)||b.fills.length>20||b.rev!==rev)return json({error:'conflict'},409)
      for(const f of b.fills){
        if(state.fills.some(e=>e.id===f.id)||!appendFill(f))return json({error:'fill'},400)
      }
    }
    state.reports.unshift(rec);state.reports.sort((a,b)=>b.date.localeCompare(a.date)||['CLOSE','OPEN','CHECK'].indexOf(a.session)-['CLOSE','OPEN','CHECK'].indexOf(b.session));state.reports=state.reports.slice(0,100)
  }else{
    if(state.fills.some(x=>x.id===b.id))return json({ok:true,id:b.id})
    if(b.rev!==rev||!state.reports.length)return json({error:'conflict'},409)
    if(!appendFill(b))return json({error:'balance'},400)
    state.owner=uid
  }
  const saved=await bucket.put(key,JSON.stringify(state),{onlyIf:item?{etagMatches:rev}:{etagDoesNotMatch:'*'}})
  return saved?json({ok:true,id:b.id}):json({error:'conflict'},409)
}
