const ORIGIN = 'https://jarvis-futu-52q.xtgmdzwtt5.chatgpt.site'
const CALLBACK = ORIGIN+'/futu/return'
const ISSUER = 'https://mcp.futunn.com'
const AUTHORIZE = 'https://webapi.futunn.com/oauth2/authorize/confirm'
const TOKEN = 'https://webapi.futunn.com/oauth2/token'
const RESEARCH_ROOT = 'https://terrylou0523-glitch.github.io/jarvis-nucleus-quant/'
const MARKET = 'https://terrylou0523-glitch.github.io/jarvis-nucleus-quant/history/research-index.json'
const SWEEP_QUOTES = 'https://api.nasdaq.com/api/screener/stocks?tableonly=true&limit=0&offset=0&download=true'
const charset = new TextEncoder()
const bytes = str => charset.encode(str)
const b64 = arr => btoa(String.fromCharCode(...new Uint8Array(arr))).replaceAll('+','-').replaceAll('/','_').replace(/=+$/,'')
const un64 = s => Uint8Array.from(atob(s.replaceAll('-','+').replaceAll('_','/')), c => c.charCodeAt(0))
const random = () => b64(crypto.getRandomValues(new Uint8Array(32)))
const hash = async str => b64(await crypto.subtle.digest('SHA-256',bytes(str)))
class Problem extends Error {
  constructor(code, status=502) {super(code); this.status=status}
}
function check(ok,code='format',status=502) { if(!ok) throw new Problem(code,status) }
async function fetchOnce(url, opts={}) {
  let r
  try { r = await fetch(url,{...opts,redirect:'manual',signal:AbortSignal.timeout(12000)}) }
  catch(e) {
    // A short, generic error class only. Never log request details, tokens or body.
    throw new Problem('network')
  }
  return r
}
async function checkedFetch(url,opts) {
  const r=await fetchOnce(url,opts)
  if (r.status===429) throw new Problem('rate',429)
  if (r.status===401) throw new Problem('reauth',401)
  if (r.status===403) throw new Problem('permission',403)
  check(r.ok,'upstream')
  return r
}
// Optional, undated unless Nasdaq supplies asOf. Never use the fetch time as
// a quote timestamp, an official session close or an entry authorisation.
async function sweepQuotes(){
  const r=await fetchOnce(SWEEP_QUOTES,{cache:'no-store',headers:{
    'User-Agent':'Jarvis Research US Daily Scanner/1.0',Accept:'application/json'
  }})
  const limit=8*1024*1024
  if(r.status!==200||!r.body||Number(r.headers.get('content-length'))>limit){
    r.body?.cancel().catch(()=>{})
    throw new Problem('quotes_unavailable',r.status===429?429:502)
  }
  const reader=r.body.getReader(),decoder=new TextDecoder('utf-8',{fatal:true})
  let size=0,text=''
  try {
    for(;;){
      const {done,value}=await reader.read()
      if(done)break
      size+=value.byteLength
      check(size<=limit,'quotes_size')
      text+=decoder.decode(value,{stream:true})
    }
    text+=decoder.decode()
  } finally {reader.cancel().catch(()=>{})}
  const {data,status}=JSON.parse(text)
  const rows=data?.rows, total=data?.totalrecords??data?.totalRecords
  // The download normally has ~6,900 listings, no declared total. Reject
  // accidental first pages and partial rosters, including repeated symbols.
  const min=6000
  check((status?.rCode==null||Number(status.rCode)===200)&&Array.isArray(rows)&&
    rows.length>=min&&rows.length<=20000&&(total==null||Number(total)===rows.length),'quotes_incomplete')
  const number=(v,money=false)=>{
    if(typeof v==='string'){
      let s=v.trim()
      if(money&&s.startsWith('$'))s=s.slice(1)
      if(!/^(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?$/.test(s))return null
      v=Number(s.replaceAll(',',''))
    }
    return Number.isFinite(v)&&v>=0&&v<=Number.MAX_SAFE_INTEGER?v:null
  }
  const quotes=Object.create(null)
  let count=0
  for(const row of rows){
    // Match the scanner's class A/B ticker convention (BRK/B → BRK-B).
    // Preserve preferred and warrant suffixes, never collapse into common stock.
    const symbol=typeof row?.symbol==='string'?row.symbol.trim().replace(/^([A-Z]+)[./]([AB])$/,'$1-$2'):''
    const price=number(row?.lastsale,true)
    if(!/^[A-Z][A-Z0-9.^/-]{0,15}$/.test(symbol)||!(price>0))continue
    check(!Object.hasOwn(quotes,symbol),'quotes_duplicate')
    const volume=number(row.volume),cap=number(row.marketCap,true)
    quotes[symbol]={price,volume:Number.isSafeInteger(volume)?volume:null,market_cap:cap>0?cap:null}
    count++
  }
  check(count>=min&&count>=rows.length*0.9,'quotes_incomplete')
  const asOf=typeof data.asOf==='string'?data.asOf.trim():''
  return {received_at:new Date().toISOString(),as_of:asOf&&asOf.length<=80?asOf:null,quotes}
}
// Pages can return a cached compact list after publishing a newer close.
// An unchanged full snapshot answers the conditional request with 304.
// Only a complete body matching the release digest can replace the first list.
async function newerSnapshot(current,options) {
  const modified=Date.parse(current.headers.get('Last-Modified')||'')
  if(!Number.isFinite(modified)||Date.now()-modified<60000)return null
  const controller=new AbortController()
  let timer=setTimeout(()=>controller.abort(),1500)
  let other
  try {
    const headers={...options.headers,'If-Modified-Since':new Date(modified).toUTCString()}
    other=await fetch(RESEARCH_ROOT+'jarvis-data.json.gz',{
      ...options,headers,redirect:'manual',signal:controller.signal
    })
    const stamp=Date.parse(other.headers.get('Last-Modified')||'')
    if(other.status!==200||!other.body||!(stamp>modified&&stamp<=Date.now()+60000))return null
    clearTimeout(timer)
    timer=setTimeout(()=>controller.abort(),10000)
    const check=await fetch(RESEARCH_ROOT+'scan-status.json',{
      ...options,redirect:'manual',signal:controller.signal
    })
    if(check.status!==200)return null
    const catalog=await check.json()
    const digest=catalog?.format===1&&Array.isArray(catalog.revisions)&&catalog.revisions[0]
    if(typeof digest!=='string'||!/^[a-f0-9]{64}$/.test(digest))return null
    const data=await new Response(other.body.pipeThrough(new DecompressionStream('gzip'))).arrayBuffer()
    const hash=new Uint8Array(await crypto.subtle.digest('SHA-256',data))
    if(Array.from(hash,n=>n.toString(16).padStart(2,'0')).join('')!==digest)return null
    return data
  } catch {return null}
  finally {
    clearTimeout(timer)
    if(other?.body&&!other.bodyUsed)other.body.cancel().catch(()=>{})
  }
}
// The trusted Site identity, app origin and purpose are authenticated with
// every envelope. Only the short PKCE handshake and CSRF proof need a browser.
async function vault(request, env, headers) {
  const id=request.headers.get('oai-authenticated-user-id')
  check(id,'identity',401)
  check(env.SESSION_KEY?.length>=32,'config',503)
  const key = await crypto.subtle.importKey('raw',await crypto.subtle.digest('SHA-256',bytes(env.SESSION_KEY)), 'AES-GCM',false,['encrypt','decrypt'])
  const cookies = Object.fromEntries((request.headers.get('Cookie')||'').split(/;\s*/).map(c=>c.split('=')))
  const attrs='; Secure; HttpOnly; Path=/; SameSite=Lax'
  const alg=(name,iv)=>({name:'AES-GCM',iv,additionalData:bytes(ORIGIN+'|'+name+'|'+id)})
  const write=(name,v,attr='')=>headers.append('Set-Cookie','__Host-jfv1'+name+'='+v+attrs+attr)
  const clear=name=>write(name,'','; Max-Age=0')
  async function seal(name,obj) {
    const iv=crypto.getRandomValues(new Uint8Array(12))
    return b64(iv)+'.'+b64(await crypto.subtle.encrypt(alg(name,iv),key,bytes(JSON.stringify(obj))))
  }
  async function open(name,value) {
    try {
      const [iv,data]=value.split('.')
      const plain=await crypto.subtle.decrypt(alg(name,un64(iv)),key,un64(data))
      return JSON.parse(new TextDecoder().decode(plain))
    } catch {return null}
  }
  const bucket=!env.PREVIEW_ONLY&&new URL(request.url).origin===ORIGIN&&env.BUCKET
  const slot=bucket&&'futu/v2/'+await hash(ORIGIN+'|'+id)
  const purpose='saved-grant-v2'
  let etag
  const cookie=name=>open(name,cookies['__Host-jfv1'+name])
  const live=t=>t?.until>Date.now()&&(t.refresh||t.expiry>Date.now())
  async function storage(operation) {
    try {return await operation()} catch {throw new Problem('storage',503)}
  }
  // A disconnect leaves an encrypted empty marker. Stale devices can never
  // re-import old cookies, nor can an in-flight refresh undo a disconnect.
  async function save(value,expected) {
    const payload=await seal(purpose,value)
    const opts=expected===undefined?{}:{onlyIf:expected?{etagMatches:expected}:{etagDoesNotMatch:'*'}}
    const result=await storage(()=>bucket.put(slot,payload,opts))
    if(!result)return false
    etag=result.etag
    return true
  }
  async function get(name) {
    if(name==='session'&&bucket) {
      const stored=await storage(()=>bucket.get(slot))
      etag=stored?.etag??null
      if(stored) {
        const data=await open(purpose,await storage(()=>stored.text()))
        if(cookies['__Host-jfv1session'])clear(name)
        if(live(data))return data
        if(data?.until)await save({},etag)
        return null
      }
      const legacy=await cookie(name)
      if(!live(legacy))return null
      if(!await save(legacy,null))throw new Problem('changed',409)
      clear(name)
      return legacy
    }
    const t=await cookie(name)
    return (name==='session'?live(t):t?.until>Date.now())?t:null
  }
  async function set(name,obj,expected=etag) {
    if(name==='session'&&bucket) {
      if(!await save(obj,expected))throw new Problem('changed',409)
      if(cookies['__Host-jfv1session'])clear(name)
      return
    }
    const value=await seal(name,obj)
    check(value.length<3900,'cookie')
    const seconds=name==='login'?600:Math.max(0,Math.ceil((obj.until-Date.now())/1000))
    write(name,value,'; Max-Age='+seconds)
  }
  // iOS may return the official consent page to Safari, which can have a
  // different cookie jar. Keep the verifier exclusively with the initiator.
  // The owner-bound handoff stores at most one encrypted short-lived reply.
  const bridgeKey=slot+'/callback'
  const purposeReturn='consent-response-v1'
  async function putReturn(obj,prior) {
    const data=await seal(purposeReturn,obj)
    const opts=prior?{onlyIf:{etagMatches:prior}}:{}
    check(await storage(()=>bucket.put(bridgeKey,data,opts)),'changed',409)
  }
  async function reply(state,stage,code) {
    if(!bucket||!/^[a-zA-Z0-9_-]{43}$/.test(state))return null
    const file=await storage(()=>bucket.get(bridgeKey))
    if(!file)return null
    const r=await open(purposeReturn,await storage(()=>file.text()))
    if(!r?.until)return null
    if(r.until<=Date.now()){
      await putReturn({},file.etag)
      return null
    }
    if(r.digest!==await hash(state))return null
    if(stage==='return'){
      if(r.ready||typeof code!=='string'||code.length>4096)return null
      await putReturn({...r,ready:true,code},file.etag)
      return 'handoff'
    }
    if(stage==='claim'&&!r.ready)return 'waiting'
    // Claim once, before any exchange. Stale states and replayed callbacks
    // cannot replace either a newer request or a disconnected grant.
    await putReturn({},file.etag)
    return r
  }
  return {
    get,set,clear,durable:!!bucket,reply,
    async begin(grant){
      await putReturn({digest:await hash(grant.state),until:grant.until})
    },
    async revision(){return bucket?(await storage(()=>bucket.head(slot)))?.etag??null:undefined},
    async forget(disconnect=false) {
      if(bucket&&!await save({},disconnect?undefined:etag))throw new Problem('changed',409)
      clear('session')
      if(bucket&&disconnect)await putReturn({})
    }
  }
}
async function issue(params,grant) {
  const response=await fetchOnce(TOKEN,{method:'POST',body:new URLSearchParams({...params,client_id:CLIENT,resource:ISSUER}),headers:{'Accept':'application/json'}})
  if(response.status===429)throw new Problem('rate',429)
  if(response.status>=500)throw new Problem('network')
  const t=await response.json().catch(()=>null)
  if(t?.error==='invalid_grant'||Number(t?.errcode??t?.ret_code)===-12102)throw new Problem('reauth',401)
  check(response.ok&&typeof t?.access_token==='string'&&t.access_token&&/^bearer$/i.test(t.token_type||'Bearer'),'renew')
  const scopes=(Array.isArray(t.scope)?t.scope:String(t.scope??grant.scope).trim().split(/\s+/))
  const allowed=grant.scope.split(' ')
  check(scopes.length && scopes.every(s=>allowed.includes(s)||/^accid:[A-Za-z0-9_*.-]+$/.test(s)),'scope',403)
  const scope=allowed.filter(s=>scopes.includes(s)).join(' ')
  check(scope,'scope',403)
  const now=Date.now()
  const lifetime=Number(t.expires_in??7200)
  check(Number.isFinite(lifetime)&&lifetime>0,'renew')
  const refresh=t.refresh_token||grant.refresh
  check(!refresh||typeof refresh==='string','renew')
  const expiry=now+1000*lifetime
  // Futu normally keeps its original refresh token. A successful renewal
  // changes the short-lived access token, never restarts the grant lifetime.
  const refreshSeconds=Number(t.refresh_token_expires_in??t.refresh_expires_in)
  const limit=Number.isFinite(refreshSeconds)&&refreshSeconds>0?Math.min(30*86400,refreshSeconds):14*86400
  const until=refresh?Math.min(grant.refresh?grant.until:Infinity,now+1000*limit):expiry
  check(until>now,'reauth',401)
  return {access:t.access_token,refresh,scope,expiry,until,nonce:grant.nonce||random()}
}
async function login(store,accounts,bridge=false) {
  const state=random(),verifier=random()
  const scope=accounts?'quote:read trade:read':'quote:read'
  const grant={state,verifier,scope,bridge:store.durable&&bridge,revision:await store.revision(),until:Date.now()+600000}
  if(grant.bridge)await store.begin(grant)
  await store.set('login',grant)
  return AUTHORIZE+'?'+new URLSearchParams({response_type:'code',client_id:CLIENT,redirect_uri:CALLBACK,
    resource:ISSUER,scope,state,code_challenge_method:'S256',code_challenge:await hash(verifier)})
}
async function complete(store,grant,code) {
  store.clear('login')
  if(store.durable!==Object.hasOwn(grant,'revision'))return 'changed'
  if(!code)return 'cancel'
  try {
    if(store.durable&&await store.revision()!==grant.revision)return 'changed'
    const token=await issue({grant_type:'authorization_code',code,redirect_uri:CALLBACK,code_verifier:grant.verifier},grant)
    await store.set('session',token,grant.revision)
    return 'ok'
  } catch(e) {return ['scope','cookie','network','storage','changed'].includes(e.message)?e.message:'oauth'}
}
async function callback(store,p) {
  if(p.getAll('state').length!==1||p.getAll('code').length>1||p.getAll('iss').length>1||
     (p.has('iss')&&p.get('iss')!==ISSUER))return 'state'
  const grant=await store.get('login')
  const state=p.get('state')
  const code=p.has('error')?'':p.get('code')||''
  if(!grant||grant.state!==state){
    // A response from a second window is never itself a login. It must
    // match this owner's opt-in pending request and return to the first.
    return await store.reply(state,'return',code)||'state'
  }
  if(grant.bridge&&!await store.reply(state,'direct'))return 'state'
  return complete(store,grant,code)
}
// Preserve the exact integer lexeme before a long broker ID can be rounded.
// Match complete JSON strings first, so encoded inner text is left untouched
// until its own parse. Never infer an ID from an account card number.
function wireJSON(text) {
  if(/\d{16}/.test(text)){
    text=text.replace(/"(?:[^"\\]|\\.)*"|-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?/g,raw=>
      /^\d{16,}$/.test(raw)?'"'+raw+'"':raw)
  }
  return JSON.parse(text)
}
function decodeText(value) {
  const s=value.trim()
  try {return wireJSON(s)} catch {}
  // Some MCP responses include a code fence or descriptive lines.
  const fence=s.match(/\x60{3}(?:json)?\s*([\s\S]*?)\s*\x60{3}/i)
  const candidate=fence?.[1]??s.match(/(?:^|\n)\s*([\[{][\s\S]*[\]}])\s*(?:\n|$)/)?.[1]
  if(candidate)try{return wireJSON(candidate)}catch{}
  return undefined
}
const isRecord=o=>o!=null&&typeof o==='object'&&!Array.isArray(o)
const accountKey=a=>a?.acc_id??a?.accId??a?.accID??a?.account_id??a?.accountId
function fieldsFor(field){
  if(field==='accounts')return ['accounts','account_list','accountList','acc_list','accList','trd_accs','trdAccs']
  if(field==='positions')return ['positions','position_list','positionList']
  if(field==='snapshot_list')return ['snapshot_list','snapshotList']
  if(field==='kline_list')return ['kline_list','klineList']
  return []
}
// Trading tools use {s:"ok", d: ...}, quotes use {ret_code:0, data: ...}.
// Application errors can arrive inside a successful HTTP and MCP response.
// Classify them locally; never forward a broker message or its account details.
function checkEnvelope(o) {
  const status=typeof o.s==='string'?o.s.toLowerCase():''
  const code=Number(o.ret_code??o.retCode??o.errcode??o.errCode??0)
  const failed=(status&&status!=='ok'&&status!=='success')||code!==0||
    o.success===false||o.isError===true||o.error||Number(o.ret_type||o.retType||0)!==0
  if(!failed)return
  const reason=[o.errmsg,o.ret_msg,o.message,o.error?.code,o.error?.message].filter(v=>typeof v==='string').join(' ').slice(0,1024)
  if(code===-12102)throw new Problem('reauth',401)
  if([-11,-12,-13,-12011,429].includes(code)||/rate.?limit|quota|too many|频率|頻率|限流/i.test(reason))throw new Problem('rate',429)
  if([-9,403].includes(code)||/permission|scope|access denied|not authorized|权限|權限|未授权|未授權/i.test(reason))throw new Problem('permission',403)
  if(code===-10||status==='no_data')throw new Problem('unavailable')
  if(code===-7)throw new Problem('symbol',400)
  if(/invalid currency/i.test(reason))throw new Problem('currency')
  throw new Problem('broker')
}
function decodeResult(result,field) {
  const names=fieldsFor(field)
  const accounts=field==='accounts'
  let parsed=false
  function unpack(o,depth=0){
    if(depth>7||o==null)return
    if(typeof o==='string')return unpack(decodeText(o),depth+1)
    if(!Array.isArray(o)&&!isRecord(o))return
    parsed=true
    if(Array.isArray(o)){
      if(o.length===1&&isRecord(o[0])&&names.some(k=>o[0][k]!=null))return unpack(o[0],depth+1)
      if(!field)return o.length===1?unpack(o[0],depth+1):undefined
      return o
    }
    checkEnvelope(o)
    // Inspect the payload first. An ID on an outer envelope is not an account.
    if(Object.hasOwn(o,'d')&&typeof o.s==='string')return unpack(o.d,depth+1)
    if(!field&&(o.total_assets!=null||o.market_val!=null))return o
    for(const name of [...names,'data','result','payload']){
      if(o[name]==null)continue
      const answer=unpack(o[name],depth+1)
      if(answer!==undefined)return answer
    }
    if(accounts&&accountKey(o)!=null)return [o]
    if(field==='positions'&&o.code&&o.qty!=null)return [o]
    if(field==='snapshot_list'&&o.code&&o.last_price!=null)return [o]
    if(field==='kline_list'&&o.close!=null&&(o.date||o.timeKey))return [o]
  }
  const structured=unpack(result.structuredContent)
  if(structured!==undefined)return structured
  const blocks=Array.isArray(result.content)?result.content:[]
  const parts=[]
  for(const item of blocks){
    if(item?.type!=='text'||typeof item.text!=='string')continue
    const value=unpack(item.text)
    if(value!==undefined)parts.push(value)
  }
  if(parts.length)return field?parts.flat():parts[0]
  if(blocks.length===0){
    const direct=unpack(result)
    if(direct!==undefined)return direct
  }
  throw new Problem(accounts?(parsed?'accountList':'accountText'):'format')
}
async function rpcResult(r,id) {
  const match=obj=>obj?.id===id||obj?.id===String(id)
  if ((r.headers.get('content-type')||'').toLowerCase().includes('text/event-stream')) {
    const reader=r.body.getReader(),decoder=new TextDecoder()
    let buf='',size=0
    try {
      for (;;) {
        const {done,value}=await reader.read()
        if (value) size+=value.byteLength
        check(size<=4_000_000)
        buf+=decoder.decode(value,{stream:!done})
        const frames=buf.split(/\r?\n\r?\n/)
        buf=done?'':frames.pop()
        for (const f of frames) {
          const json=f.split(/\r?\n/).filter(s=>s.startsWith('data:')).map(s=>s.slice(5).trimStart()).join('\n')
          if(!json||json==='[DONE]') continue
          const parsed=wireJSON(json)
          if(match(parsed)) return parsed
        }
        if(done) break
      }
    } finally { await reader.cancel().catch(()=>{}) }
    throw new Problem('format')
  }
  const raw=await r.text()
  check(raw.length<=4_000_000,'rpcReply')
  // A few gateways omit the stream MIME type on complete, buffered events.
  if (/^(?:event:|data:|:)/.test(raw.trimStart())){
    for(const frame of raw.split(/\r?\n\r?\n/)){
      const json=frame.split(/\r?\n/).filter(s=>s.startsWith('data:')).map(s=>s.slice(5).trimStart()).join('\n')
      if(!json||json==='[DONE]')continue
      const parsed=wireJSON(json)
      if(match(parsed))return parsed
    }
    throw new Problem('rpcReply')
  }
  const obj=wireJSON(raw)
  check(match(obj),'rpcReply')
  return obj
}
const READS = Object.freeze({
  accounts:'account_authorized_trd_accs', funds:'account_funds', positions:'account_positions',
  snapshot:'quote_market_snapshot', history:'quote_history_kline'
})
async function openMcp(token) {
  let session,seq=0,version='2025-06-18'
  async function send(method,params,notify=false) {
    const headers={'Content-Type':'application/json','Accept':'application/json, text/event-stream',Authorization:'Bearer '+token.access}
    if (session) headers['Mcp-Session-Id']=session
    if(method!=='initialize') headers['MCP-Protocol-Version']=version
    const id=notify?undefined:++seq
    const r=await checkedFetch(ISSUER+'/mcp',{method:'POST',headers,body:JSON.stringify({jsonrpc:'2.0',method,id,params})})
    if(notify) {await r.body?.cancel().catch(()=>{});return}
    if(method==='initialize') session=r.headers.get('Mcp-Session-Id')
    let obj
    try { obj=await rpcResult(r,id) }
    catch { throw new Problem(method==='initialize'?'mcpStart':'rpcReply') }
    if (obj.error || obj.result?.isError) {
      const detail=JSON.stringify(obj.error||obj.result).slice(0,3000)
      if(Number(obj.error?.code??obj.result?.structuredContent?.errcode)===-12102)throw new Problem('reauth',401)
      if(/429|too many|rate.?limit|频率|頻率/i.test(detail)) throw new Problem('rate',429)
      if(/subscribe|订阅|訂閱|权限|權限|scope|permission/i.test(detail)) throw new Problem('permission',403)
      throw new Problem('broker')
    }
    check(obj.result,'rpcReply')
    return obj.result
  }
  const init=await send('initialize',{protocolVersion:version,capabilities:{},clientInfo:{name:'Jarvis-Read-Only',version:'1.0'}})
  check(/^\d{4}-\d{2}-\d{2}$/.test(init.protocolVersion),'mcpStart')
  version=init.protocolVersion
  await send('notifications/initialized',{},true)
  return async (op,args,field) => {
    check(Object.hasOwn(READS,op),'unsupported',400)
    const quote=op==='snapshot'||op==='history'
    check(token.scope.split(' ').includes(quote?'quote:read':'trade:read'),'permission',403)
    const result=await send('tools/call',{name:READS[op],arguments:args})
    return decodeResult(result,field)
  }
}
const safe = v=>typeof v==='string'?v.slice(0,100):Number.isSafeInteger(v)?String(v):''
const num=v=>(typeof v==='number'||(typeof v==='string'&&v.trim()))&&Number.isFinite(+v)?+v:null
const pick=(row,keys)=>Object.fromEntries(keys.map(k=>[k,num(row[k])]))
const ymd=d=>safe(d).replace(/^(\d{4})(\d\d)(\d\d)$/,'$1-$2-$3').slice(0,10)
// Require distinct timestamps from the feed. A last trade is not a book update.
function feedTime(value){
  const n=num(value)
  const ms=n>=1e12?n:n*1000
  return Number.isSafeInteger(ms)&&ms>=946684800000&&ms<=Date.now()?ms:null
}
function bookSnapshot(s,symbol){
  const bid=num(s.bid_price), ask=num(s.ask_price)
  const bt=feedTime(s.bid_time), at=feedTime(s.ask_time)
  if(!(bid>0&&ask>=bid&&bt&&at&&Math.abs(bt-at)<=30000))return null
  const zone=symbol.startsWith('US.')?'America/New_York':'Asia/Hong_Kong'
  const date=new Intl.DateTimeFormat('sv-SE',{timeZone:zone})
  if(date.format(bt)!==ymd(s.data_date)||date.format(at)!==ymd(s.data_date))return null
  return {bid,ask,bidAt:bt,askAt:at}
}
async function dispatch(body,token,env,owner) {
  const {action}=body
  const quotes=action==='quote'
  check(quotes||action==='accounts'||action==='portfolio','unsupported',400)
  check(token.scope.includes(quotes?'quote:read':'trade:read'),'permission',403)
  if (quotes) {
    const symbol=safe(body.symbol).toUpperCase().trim()
    check(/^(US\.[A-Z][A-Z0-9.-]{0,13}|HK\.\d{5})$/.test(symbol),'symbol',400)
    const call=await openMcp(token)
    const result={symbol,bars:[],snapshot:null}
    try {
      const rows=await call('snapshot',{code_list:[symbol]},'snapshot_list')
      const s=rows.find(r=>r.code===symbol)
      check(s&&num(s.last_price)>0,'unavailable')
      result.snapshot={name:safe(s.name),date:ymd(s.data_date),time:feedTime(s.update_time),book:bookSnapshot(s,symbol),
        ...pick(s,['last_price','prev_close_price','high_price','low_price','volume'])}
    } catch(e) {
      if(e.status===401||e.status===429) throw e
      result.snapshotError=e instanceof Problem?e.message:'format'
    }
    try {
      const fmt=d=>new Intl.DateTimeFormat('en-CA',{timeZone:symbol.startsWith('US.')?'America/New_York':'Asia/Hong_Kong',year:'numeric',month:'2-digit',day:'2-digit'}).format(d)
      const rows=await call('history',{symbol,ktype:2,autype:0,extended_time:0,num:30,start:fmt(Date.now()-55*86400000),end:fmt(Date.now())},'kline_list')
      result.bars=rows.map(r=>({date:ymd(r.date||r.timeKey),close:num(r.close)}))
        .filter(r=>/^\d{4}-\d\d-\d\d$/.test(r.date)&&r.close>0).sort((a,b)=>a.date.localeCompare(b.date)).slice(-30)
      check(result.bars.length,'unavailable')
    } catch(e) {
      if(e.status===401) throw e
      result.historyError=e instanceof Problem?e.message:'format'
    }
    return result
  }
  const call=await openMcp(token)
  const list=await call('accounts',{},'accounts')
  const accounts=await Promise.all(list.map(async a=>{
    const raw=accountKey(a)
    const id=typeof raw==='string'?raw.trim():Number.isSafeInteger(raw)&&raw>0?String(raw):''
    check(/^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}$/.test(id)&&!/^\d+(?:\.\d+)?[eE][+-]?\d+$/.test(id)&&!/^\d+\.\d+$/.test(id),'accountId')
    const label=[safe(a.security_firm??a.securityFirm),safe(a.acc_type??a.accType),
      '•••• '+(id.length>4?id.slice(-4):'')].filter(Boolean).join(' · ')
    return {id,key:await hash(token.nonce+'|'+id),label}
  }))
  if(action==='accounts') return {accounts:accounts.map(({key,label})=>({key,label}))}
  const acc_id=accounts.find(a=>a.key===body.key)?.id
  check(acc_id,'account',400)
  const currency=body.currency
  check(['HKD','USD'].includes(currency),'currency',400)
  // Stable only within this owner and deployment. Never use as a lookup credential.
  const mac=await crypto.subtle.importKey('raw',bytes(env.SESSION_KEY),{name:'HMAC',hash:'SHA-256'},false,['sign'])
  const accountRef=b64(await crypto.subtle.sign('HMAC',mac,bytes(JSON.stringify(['local-risk',owner,acc_id]))))
  const out={accountRef}
  try {
    const funds=await call('funds',{acc_id,currency})
    check(!funds.currency||funds.currency===currency,'currency')
    out.funds={currency,...pick(funds,['total_assets','market_val','cash','unrealized_pl'])}
  } catch(e) {
    if(e.status===401||e.status===429) throw e
    out.fundsError=e instanceof Problem?e.message:'format'
  }
  try {
    const rows=await call('positions',{acc_id},'positions')
    out.positions=rows.map(p=>({code:safe(p.code),name:safe(p.stock_name),side:safe(p.position_side),currency:safe(p.currency),
      ...pick(p,['qty','nominal_price','market_val','unrealized_pl']),
      cost_price:[false,0,'0','false'].includes(p.cost_price_valid)?null:num(p.cost_price)}))
  } catch(e) {
    if(e.status===401) throw e
    out.positionsError=e instanceof Problem?e.message:'format'
  }
  return out
}
// Do not contact Futu at startup. Renew on the first explicit read and at
// most once per request. An outage, quota error or malformed response does
// not mean the customer withdrew their grant.
async function readWithGrant(body,store,env,owner) {
  let token=await store.get('session')
  check(token,'reauth',401)
  check(token.scope.split(' ').includes(body.action==='quote'?'quote:read':'trade:read'),'permission',403)
  let renewed=false
  async function refresh() {
    if(!token.refresh) {
      await store.forget()
      throw new Problem('reauth',401)
    }
    try {
      token=await issue({grant_type:'refresh_token',refresh_token:token.refresh},token)
    } catch(e) {
      if(e.message==='reauth')await store.forget()
      throw e
    }
    await store.set('session',token)
    renewed=true
  }
  if(token.refresh&&token.expiry<=Date.now()+60000)await refresh()
  for(;;) {
    try {return await dispatch(body,token,env,owner)}
    catch(e) {
      if(e.message!=='reauth')throw e
      if(renewed)throw new Problem('renew',502)
      await refresh()
    }
  }
}
export default {
 async fetch(request,env) {
   const headers=new Headers({
     'Cache-Control':'private, no-store, max-age=0',
     'Referrer-Policy':'no-referrer',
     'X-Content-Type-Options':'nosniff',
     'Permissions-Policy':'camera=(), microphone=(), geolocation=()',
     'Content-Security-Policy':"default-src 'none'; style-src 'self' 'unsafe-inline'; script-src 'self'; img-src 'self' data: blob:; manifest-src 'self'; connect-src 'self' https://generativelanguage.googleapis.com; base-uri 'none'; frame-ancestors 'none'; form-action 'self' https://webapi.futunn.com https://*.futunn.com"
   })
   const url=new URL(request.url)
   const path=url.pathname
   const get=request.method==='GET'
   const json=(obj,status=200)=>{headers.set('Content-Type','application/json; charset=utf-8');return new Response(JSON.stringify(obj),{headers,status})}
   const redirect=to=>{headers.set('Location',to);return new Response(null,{status:303,headers})}
   try {
     if(path==='/api/v6')return await v6Route(request,env,headers,json)
     if(get && path==='/v6')return redirect('/v6.html')
     if(get && path==='/v6.html')headers.set('Referrer-Policy','same-origin')
     if(get && Object.hasOwn(PAGES,path)) {
       // A no-referrer document can turn the Origin of a same-site form POST
       // into "null". Send no referrer to external sites or from OAuth redirects.
       if(path==='/') headers.set('Referrer-Policy','same-origin')
       const suffix=path==='/'?'html':path.split('.').pop()
       const type={html:'text/html',js:'application/javascript',css:'text/css',json:'application/manifest+json',svg:'image/svg+xml'}[suffix]
       headers.set('Content-Type',type+'; charset=utf-8')
       return new Response(PAGES[path],{headers})
     }
     // Fixed, public, data-only URLs. Never forward a query, browser cookie,
     // identity header, or brokerage credential to the publication service.
     if(path==='/api/sweep/quotes'){
       check(get,'method',405)
       return json(await sweepQuotes())
     }
     if(get && (path==='/snapshot'||path==='/charts')){
       // Browser no-store alone does not bypass the Worker's upstream cache.
       // The list, charts and the version catalog can change in the same release.
       const options={cache:'no-store',headers:{'Accept-Encoding':'identity'}}
       let object=path==='/snapshot'?'jarvis-main.json.gz':'jarvis-charts.json.gz'
       const wanted=path==='/charts'?request.headers.get('X-Jarvis-Chart-Version'):null
       if(wanted!==null){
         // Only a confirmed public digest from this release catalog can
         // select an archive. No caller-provided query or header goes upstream.
         check(/^[a-f0-9]{64}$/.test(wanted),'version',400)
         const manifest=await checkedFetch(RESEARCH_ROOT+'scan-status.json',options)
         const catalog=await manifest.json()
         const version=catalog?.format===1&&Array.isArray(catalog.revisions)&&
           catalog.revisions.slice(0,3).find(id=>id===wanted)
         check(version,'version',409)
         object='chart-revisions/'+version+'.json.gz'
       }
       let r,primary=true
       try{r=await checkedFetch(RESEARCH_ROOT+object,options)}
       catch(e){
         if(path!=='/snapshot'||e.message!=='upstream')throw e
         primary=false
         r=await checkedFetch(RESEARCH_ROOT+'jarvis-data.json.gz',options)
       }
       headers.set('Content-Type','application/json; charset=utf-8')
       if(path==='/snapshot'&&primary){
         const latest=await newerSnapshot(r,options)
         if(latest){
           r.body?.cancel().catch(()=>{})
           headers.set('X-Jarvis-Snapshot','verified-full')
           return new Response(latest,{headers})
         }
       }
       return new Response(r.body.pipeThrough(new DecompressionStream('gzip')),{headers})
     }
     if(get && (['/scan-status.json','/apple-touch-icon.png','/icon-192.png','/icon-512.png','/scan-index.json',
       '/funds.json','/history/providers.json','/history/benchmarks.json','/history/strategy-review.json','/history/screen-retry.json',
       '/research/prior-momentum-ledger.csv'].includes(path) ||
       /^\/history\/(?:scans|observations|market)\/[0-9T:Z+.-]+\.(?:sqlite|json)\.gz$/.test(path))){
       const r=await checkedFetch(RESEARCH_ROOT+path.slice(1),['/scan-index.json','/scan-status.json'].includes(path)?{cache:'no-store'}:undefined)
       const type={png:'image/png',json:'application/json',csv:'text/csv',gz:'application/gzip'}[path.split('.').pop()]
       headers.set('Content-Type',type)
       if(type==='application/gzip'||type==='text/csv')headers.set('Content-Disposition','attachment')
       return new Response(r.body,{headers})
     }
     if(get && path==='/market') {
       const r=await checkedFetch(MARKET)
       const data=await r.json()
       check(data.stocks && data.session,'research')
       return json(data)
     }
     if(get && path==='/health') {
       // Platform-private reachability check. No visitor or broker credentials.
       const probe=async (url,opts={})=>{
         try {
           const r=await fetch(url,{...opts,redirect:'manual',signal:AbortSignal.timeout(8000)})
           await r.body?.cancel()
           return r.status
         } catch(e) {return e.name==='TimeoutError'?'timeout':'unavailable'}
       }
       const [issuer,mcp,saved]=await Promise.all([
         probe(ISSUER+'/.well-known/oauth-authorization-server'),
         probe(ISSUER+'/mcp',{method:'POST',headers:{'Content-Type':'application/json','Accept':'application/json, text/event-stream'},
          body:JSON.stringify({jsonrpc:'2.0',id:1,method:'initialize',params:{protocolVersion:'2025-06-18',capabilities:{},clientInfo:{name:'Jarvis-Read-Only',version:'1.0'}}})}),
         env.BUCKET?env.BUCKET.head('health/connection-store').then(()=>true,()=>false):false
       ])
       return json({issuer,mcp,saved,config:!!(env.SESSION_KEY?.length>=32&&url.origin===ORIGIN)})
     }
     const store=await vault(request,env,headers)
     if(get&&path==='/status') {
       const t=await store.get('session')
       const pending=store.durable&&!!(await store.get('login'))?.bridge
       if(t&&!store.durable)await store.set('session',t)
       // This is a separate random CSRF value, never an OAuth credential.
       let proof=await store.get('csrf')
       if(!proof) {
         proof={value:random(),until:Date.now()+86400000}
         await store.set('csrf',proof)
       }
       return json({csrf:proof.value,scope:t?.scope||'',until:t?.until??null,renewable:!!t?.refresh,
         pending,saved:store.durable,preview:!!env.PREVIEW_ONLY})
     }
     check(!env.PREVIEW_ONLY && url.origin===ORIGIN,'preview',403)
     if(get&&path==='/futu/return') return redirect('/?auth='+await callback(store,url.searchParams))
     const isForm=path==='/connect'||path==='/disconnect'
     if(get&&isForm) return redirect('/')
     const origin=request.headers.get('origin')
     const site=request.headers.get('sec-fetch-site')
     const opaque=origin===null||origin==='null'
     check(request.method==='POST' && (!site||site==='same-origin') &&
       (origin===ORIGIN||opaque),'origin',403)
     const form=isForm?await request.formData():null
     if(opaque||path==='/resume') {
       // Privacy-preserving webviews may still omit Origin. Require a proof
       // from authenticated /status matching this browser's sealed cookie.
       const sent=isForm?form.get('csrf'):request.headers.get('X-Jarvis-CSRF')
       const proof=await store.get('csrf')
       if(!proof||!sent||sent!==proof.value) {
         if(isForm&&site==='same-origin'&&request.headers.get('sec-fetch-mode')==='navigate')
           return redirect('/?auth=stale')
         throw new Problem('origin',403)
       }
     }
     if(path==='/resume') {
       check(request.headers.get('content-type')==='application/json','unsupported',400)
       const grant=await store.get('login')
       if(!store.durable||!grant?.bridge)return json({result:'idle'})
       const r=await store.reply(grant.state,'claim')
       if(!r){store.clear('login');return json({result:'changed'})}
       if(r==='waiting')return json({result:r})
       return json({result:await complete(store,grant,r.code)})
     }
     if(path==='/disconnect') {
       await store.forget(true)
       store.clear('login');store.clear('csrf')
       return redirect('/?auth=bye')
     }
     if(path==='/connect') {
       check(['quotes','portfolio'].includes(form.get('mode')),'unsupported',400)
       const both=form.get('mode')==='portfolio'
       if(form.get('continuity')==='1'){
         const existing=await store.get('session')
         if(existing?.scope.includes('quote:read')&&(!both||existing.scope.includes('trade:read')))return redirect('/?auth=restored')
       }
       return redirect(await login(store,both,form.get('continuity')==='1'))
     }
     check(path==='/read' && request.headers.get('content-type')==='application/json','unsupported',400)
     const body=await request.json()
     check(['quote','accounts','portfolio'].includes(body?.action),'unsupported',400)
     return json(await readWithGrant(body,store,env,request.headers.get('oai-authenticated-user-id')))
   } catch(e) {
     if(path==='/futu/return') return redirect('/?auth=oauth')
     if((path==='/connect'||path==='/disconnect')&&e.message==='storage')return redirect('/?auth=storage')
     return e instanceof Problem?json({error:e.message},e.status):json({error:'format'},502)
   }
 }
}
