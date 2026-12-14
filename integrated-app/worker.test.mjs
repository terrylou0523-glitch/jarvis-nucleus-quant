import test from 'node:test'
import assert from 'node:assert/strict'
import app from './dist/preview/index.js'
import {randomBytes,createHash} from 'node:crypto'
const env={SESSION_KEY:randomBytes(32).toString('hex')}
const origin='https://jarvis-futu-52q.xtgmdzwtt5.chatgpt.site'
const real=globalThis.fetch
const token={access_token:'mock-only',refresh_token:'mock-refresh',expires_in:7200,token_type:'Bearer'}
const accountId='99990000111122223333'
function run(path,body,cookie='',user='owner',site=origin) {
 const headers={Cookie:cookie,Origin:site}
 if(user)headers['oai-authenticated-user-id']=user
 if(body&&!(body instanceof URLSearchParams)){headers['content-type']='application/json';body=JSON.stringify(body)}
 return app.fetch(new Request(origin+path,{headers,body,method:body?'POST':'GET'}),env)
}
function cookie(r,name='session'){
 const c=r.headers.getSetCookie().find(v=>v.startsWith('__Host-jfv1'+name+'='))
 assert.match(c,/Secure; HttpOnly; Path=\/; SameSite=Lax/)
 assert.ok(!c.includes('mock'))
 return c.split(';')[0]
}
async function start(mode='portfolio'){
 const r=await run('/connect',new URLSearchParams({mode}))
 assert.equal(r.status,303)
 const u=new URL(r.headers.get('location'))
 assert.equal(u.origin,'https://webapi.futunn.com')
 const p=u.searchParams
 assert.equal(p.get('code_challenge_method'),'S256')
 assert.equal(p.get('scope'),mode==='portfolio'?'quote:read trade:read':'quote:read')
 assert.equal(p.get('redirect_uri'),origin+'/futu/return')
 return {state:p.get('state'),challenge:p.get('code_challenge'),c:cookie(r,'login')}
}
async function login(mode='portfolio',reply=token){
 const {c,state,challenge}=await start(mode)
 globalThis.fetch=async(url,init)=>{
   assert.equal(url,'https://webapi.futunn.com/oauth2/token')
   assert.equal(createHash('sha256').update(init.body.get('code_verifier')).digest('base64url'),challenge)
   assert.equal(init.body.get('code'),'mock-code')
   return Response.json(reply)
 }
 const r=await run('/futu/return?code=mock-code&state='+state,null,c)
 assert.equal(r.headers.get('location'),'/?auth=ok')
 return cookie(r)
}
function mcp(override={}) {
 const calls=[]
 globalThis.fetch=async(url,opts)=>{
   assert.equal(url,'https://mcp.futunn.com/mcp')
   assert.equal(opts.redirect,'manual')
   assert.equal(opts.headers.Authorization,'Bearer mock-only')
   const {method,params,id}=JSON.parse(opts.body)
   if(method==='initialize')return Response.json({id,result:{protocolVersion:'2025-06-18'}},{headers:{'mcp-session-id':'fake'}})
   assert.equal(opts.headers['Mcp-Session-Id'],'fake')
   if(method==='notifications/initialized')return new Response(null,{status:202})
   assert.equal(method,'tools/call')
   calls.push(params)
   const name=params.name
   if(override[name])return override[name](id)
   if(name==='account_positions'||name==='account_funds')assert.equal(params.arguments.acc_id,accountId)
   const answers={
     account_authorized_trd_accs:{accounts:[{acc_id:accountId,security_firm:'test',name:'SECRET'}]},
     account_positions:{positions:[{code:'US.AAPL',qty:'2.1',market_val:412,currency:'USD',private:'SECRET'}]},
     account_funds:{total_assets:501,currency:'USD',private:'SECRET'},
     quote_market_snapshot:{snapshot_list:[{code:'US.AAPL',last_price:'210.02',data_date:'2026-12-11'}]},
     quote_history_kline:{kline_list:[{date:20261211,close:209.97},{date:20261210,close:'207.77'}]}
   }
   assert.ok(Object.hasOwn(answers,name))
   const result={content:[{type:'text',text:JSON.stringify({data:answers[name]})}]}
   if(name==='quote_history_kline')return new Response(': open\r\n\r\ndata: '+JSON.stringify({id,result})+'\r\n\r\n',{headers:{'content-type':'text/event-stream; charset=utf-8'}})
   return Response.json({id,result})
 }
 return calls
}
test.afterEach(()=>globalThis.fetch=real)
test('requires Site identity, correct Origin and session',async()=>{
 assert.equal((await run('/status',null,'',null)).status,401)
 assert.equal((await run('/connect',new URLSearchParams(),'','owner','https://example.org')).status,403)
 assert.equal((await run('/read',{action:'quote'})).status,401)
 const {c,state}=await start()
 for(const [s,u] of [['other','owner'],[state,'other']]) assert.equal((await run('/futu/return?code=foo&state='+s,null,c,u)).headers.get('location'),'/?auth=state')
})
test('rejects upgraded grants and write scopes',async()=>{
 for(const scope of ['quote:read trade:write','quote:read trade:read','quote:write','quote:read unknown']){
  const {state,c}=await start('quotes')
  globalThis.fetch=async()=>Response.json({...token,scope})
  const r=await run('/futu/return?code=foo&state='+state,null,c)
  assert.equal(r.headers.get('location'),'/?auth=scope')
  assert.ok(!r.headers.getSetCookie().some(v=>v.startsWith('__Host-jfv1session=')))
 }
})
test('owner-bound session, masked account ID, USD/HKD validation and no raw arguments',async()=>{
 const c=await login()
 const calls=mcp()
 assert.equal((await run('/read',{action:'accounts'},c,'another')).status,401)
 assert.equal((await run('/read',{action:'tools/call',name:'trade_place_order'},c)).status,400)
 assert.equal((await run('/read',{action:'portfolio',key:accountId,currency:'USD'},c)).status,400)
 const data=await (await run('/read',{action:'accounts'},c)).json()
 assert.doesNotMatch(JSON.stringify(data),/SECRET|99990000|mock-/)
 const body={action:'portfolio',key:data.accounts[0].key,currency:'USD',name:'anything',args:{acc_id:'other'}}
 const r=await run('/read',body,c)
 const output=await r.json()
 assert.equal(output.positions[0].qty,2.1)
 assert.equal(output.funds.total_assets,501)
 assert.doesNotMatch(JSON.stringify(output),/SECRET|99990000|mock-/)
 assert.equal((await (await run('/read',{...body,currency:'HKD'},c)).json()).fundsError,'currency')
 assert.ok(calls.every(v=>['account_authorized_trd_accs','account_funds','account_positions'].includes(v.name)))
 const disconnect=await run('/disconnect',new URLSearchParams(),c)
 assert.ok(disconnect.headers.getSetCookie().every(s=>s.includes('Max-Age=0')))
})
test('quotes only, JSON and SSE, dates in market time and no adjusted prices',async()=>{
 const c=await login('quotes')
 const calls=mcp()
 assert.equal((await run('/read',{action:'accounts'},c)).status,403)
 assert.equal((await run('/read',{action:'quote',symbol:'US.AAPL/extra'},c)).status,400)
 const out=await (await run('/read',{action:'quote',symbol:'US.AAPL'},c)).json()
 assert.equal(out.snapshot.last_price,210.02)
 assert.equal(out.bars[0].date,'2026-12-10')
 assert.equal(calls[1].arguments.autype,0)
 assert.equal(calls[1].arguments.ktype,2)
 assert.match(calls[1].arguments.end,/^\d{4}-\d\d-\d\d$/)
})
test('missing snapshot permission does not replace the snapshot with a close',async()=>{
 const c=await login()
 mcp({quote_market_snapshot:id=>Response.json({id,result:{isError:true,content:[{type:'text',text:'subscription permission denied'}]}})})
 const out=await (await run('/read',{action:'quote',symbol:'US.AAPL'},c)).json()
 assert.equal(out.snapshot,null)
 assert.equal(out.snapshotError,'permission')
 assert.equal(out.bars.length,2)
})
test('rate limit stops further queries',async()=>{
 const c=await login()
 const calls=mcp({quote_market_snapshot:()=>new Response(null,{status:429})})
 assert.equal((await run('/read',{action:'quote',symbol:'US.AAPL'},c)).status,429)
 assert.equal(calls.length,1)
})
test('refresh token rotation and session replacement',async()=>{
 const c=await login('portfolio',{...token,expires_in:15})
 mcp()
 const original=globalThis.fetch
 globalThis.fetch=async(url,opts)=>{
  if(url.includes('/oauth2/token')) {
    assert.equal(opts.body.get('refresh_token'),'mock-refresh')
    assert.equal(opts.body.get('grant_type'),'refresh_token')
    return Response.json({...token,refresh_token:'rotated'})
  }
  return original(url,opts)
 }
 const r=await run('/read',{action:'accounts'},c)
 assert.equal(r.status,200)
 assert.notEqual(cookie(r),c)
})
test('research fetch never forwards browser data, account or query strings',async()=>{
 globalThis.fetch=async (url,opts)=>{
  assert.equal(url,'https://terrylou0523-glitch.github.io/jarvis-nucleus-quant/history/research-index.json')
  assert.ok(!opts.headers && !opts.body)
  return Response.json({stocks:{},session:'2026-12-11'})
 }
 const r=await run('/market?account=other',null,'foo=bar')
 assert.match(r.headers.get('cache-control'),/no-store/)
 assert.equal(r.status,200)
})

test('no automatic redirects to another host, even with a valid token',async()=>{
 const c=await login()
 globalThis.fetch=async(url,init)=>{
  assert.equal(init.redirect,'manual')
  return new Response(null,{status:302,headers:{Location:'https://example.org'}})
 }
 assert.equal((await run('/read',{action:'accounts'},c)).status,502)
})

async function mobileContext(){
 const r=await run('/status')
 const {csrf}=await r.json()
 assert.match(csrf,/^[A-Za-z0-9_-]{43}$/)
 assert.equal(r.headers.get('access-control-allow-origin'),null)
 return {csrf,jar:cookie(r,'csrf')}
}
function mobilePost({csrf,jar}, {path='/connect',mode='portfolio',site='same-origin',source='null',user='owner',navigate=true}={}) {
 const headers={'oai-authenticated-user-id':user,'Cookie':jar}
 if(site) headers['Sec-Fetch-Site']=site
 if(source) headers.Origin=source
 if(navigate) headers['Sec-Fetch-Mode']='navigate'
 const body=new URLSearchParams({csrf})
 if(path==='/connect') body.set('mode',mode)
 return app.fetch(new Request(origin+path,{method:'POST',headers,body}),env)
}

test('same-origin mobile POST with null Origin reaches OAuth for both buttons',async()=>{
 const home=await run('/')
 assert.equal(home.headers.get('Referrer-Policy'),'same-origin')
 const html=await home.text()
 assert.equal(html.match(/type="hidden" id="(?:connect|disconnect)Proof" name="csrf"/g)?.length,2)
 const ctx=await mobileContext()
 for(const [mode,scope] of [['portfolio','quote:read trade:read'],['quotes','quote:read']]){
   for(const source of ['null',null,origin]){
     const r=await mobilePost(ctx,{mode,source})
     assert.equal(r.status,303)
     const url=new URL(r.headers.get('Location'))
     assert.equal(url.origin,'https://webapi.futunn.com')
     assert.equal(url.pathname,'/oauth2/authorize/confirm')
     assert.equal(url.searchParams.get('scope'),scope)
     assert.equal(url.searchParams.get('code_challenge_method'),'S256')
     assert.equal(url.searchParams.get('redirect_uri'),origin+'/futu/return')
     assert.equal(url.href.includes(ctx.csrf),false)
     assert.equal(r.headers.get('Referrer-Policy'),'no-referrer')
     cookie(r,'login')
   }
 }
 const end=await mobilePost(ctx,{path:'/disconnect'})
 assert.equal(end.headers.get('Location'),'/?auth=bye')
 assert.equal(end.headers.getSetCookie().length,3)
})
test('foreign origins, cross-site submissions, replay in a different browser and missing proofs are blocked',async()=>{
 const ctx=await mobileContext(),other=await mobileContext()
 for(const [context,opts] of [
   [ctx,{source:'https://example.org'}],[ctx,{source:origin,site:'cross-site'}],
   [ctx,{site:'cross-site'}],[ctx,{site:'same-site'}],[ctx,{user:'someone-else'}],
   [{...ctx,jar:other.jar},{}],[{...ctx,jar:''},{}],[{...ctx,csrf:''},{}],
   [{...ctx,csrf:'bad'},{source:null,site:null}]
 ]) {
   const r=await mobilePost(context,{...opts,navigate:false})
   assert.equal(r.status,403)
   assert.equal(r.headers.get('Location'),null)
   assert.equal(r.headers.getSetCookie().length,0)
 }
})
test('an old WebView form recovers at the dashboard instead of displaying JSON or authorizing',async()=>{
 const r=await mobilePost({jar:'',csrf:''})
 assert.equal(r.status,303)
 assert.equal(r.headers.get('Location'),'/?auth=stale')
 assert.equal(r.headers.getSetCookie().length,0)
 assert.equal((await run('/connect')).headers.get('Location'),'/')
})
test('private JSON queries also check browser proof if Origin is missing',async()=>{
 const c=await login('quotes')
 const {csrf,jar}=await mobileContext()
 const calls=mcp()
 const headers={'Content-Type':'application/json',Cookie:c+'; '+jar,'oai-authenticated-user-id':'owner'}
 const post=()=>app.fetch(new Request(origin+'/read',{method:'POST',headers,body:JSON.stringify({action:'quote',symbol:'US.AAPL'})}),env)
 assert.equal((await post()).status,403)
 assert.equal(calls.length,0)
 headers['X-Jarvis-CSRF']=csrf
 assert.equal((await post()).status,200)
 assert.equal(calls.length,2)
})
test('all Jarvis tabs and Futu controls share an authenticated shell and local scripts',async()=>{
 const r=await run('/')
 const html=await r.text()
 for(const id of ['nav-core','nav-scan','nav-stock','nav-my','nav-auto','broker-panel','connect','portfolio','futu-import-modal']){
   assert.ok(html.includes('id="'+id+'"'),id)
 }
 assert.doesNotMatch(html,/iframe|script src="https:|privateFutuOrigin|私人工作台|jarvis\.futu\.workspace/)
 assert.match(r.headers.get('Content-Security-Policy'),/script-src 'self';/)
 for(const file of ['/main.js','/app.js','/boot.js','/funds.js','/providers.js']) {
   const script=await run(file)
   assert.match(script.headers.get('Content-Type'),/javascript/)
   const text=await script.text()
   assert.doesNotThrow(()=>new Function(text))
 }
})
test('snapshot only requests the fixed initial public data file and never forwards user metadata',async()=>{
 const data={meta:{as_of_date:'2026-12-11'},stocks:{AAPL:{row:{price:338.45}}}}
 const {gzipSync}=await import('node:zlib')
 globalThis.fetch=async(url,options)=>{
  assert.equal(url,'https://terrylou0523-glitch.github.io/jarvis-nucleus-quant/jarvis-main.json.gz')
  assert.deepEqual(options.headers,{'Accept-Encoding':'identity'})
  assert.equal(options.redirect,'manual')
  return new Response(gzipSync(JSON.stringify(data)))
 }
 const r=await run('/snapshot?account=never',undefined,'any=private')
 assert.equal(r.status,200)
 assert.match(r.headers.get('cache-control'),/no-store/)
 assert.deepEqual(await r.json(),data)
})

test('long numeric account IDs survive both MCP JSON layers, including SSE',async()=>{
 const c=await login()
 const wire='{"accounts":[{"acc_id":'+accountId+',"security_firm":"Broker","acc_type":"cash"}]}'
 const formats=[
   id=>new Response('{"jsonrpc":"2.0","id":"'+id+'","result":{"structuredContent":'+wire+'}}',{headers:{'content-type':'application/json'}}),
   id=>Response.json({id,result:{content:[{type:'text',text:wire}]}}),
   id=>new Response('event: message\ndata: {"id":'+id+',"result":{"structuredContent":{"data":'+wire+'}}}\n\n',{headers:{'content-type':'text/event-stream'}})
 ]
 for(const reply of formats){
   const calls=mcp({account_authorized_trd_accs:reply})
   const res=await run('/read',{action:'accounts'},c)
   const body=await res.json()
   assert.equal(res.status,200,body.error)
   assert.equal(body.accounts.length,1)
   assert.match(body.accounts[0].label,/3333$/)
   assert.doesNotMatch(JSON.stringify(body),/99990000/)
   const p=await run('/read',{action:'portfolio',key:body.accounts[0].key,currency:'USD'},c)
   assert.equal(p.status,200)
   assert.equal(calls.find(x=>x.name==='account_positions').arguments.acc_id,accountId)
 }
})
test('text hints and wrapped JSON records do not hide an authorized account',async()=>{
 const c=await login()
 const record={accId:accountId,securityFirm:'Broker',accType:'margin'}
 const wrap={accounts:[record]}
 const fenced=['\u0060\u0060\u0060json',JSON.stringify({data:wrap}),'\u0060\u0060\u0060'].join('\n')
 for(const result of [
   {structuredContent:{},content:[{type:'text',text:'Authorized accounts'},{type:'text',text:fenced}]},
   {structuredContent:{result:{data:{accounts:wrap}}}},
   {structuredContent:{accountList:[record]}},
   {content:[{type:'text',text:JSON.stringify(JSON.stringify(wrap))}]},
   {content:[{type:'text',text:'Accounts:\n'+JSON.stringify(wrap)+'\nEnd of response.'}]},
   {content:[{type:'text',text:JSON.stringify(record)}]},
   {structuredContent:{data:[record]}}
 ]){
   mcp({account_authorized_trd_accs:id=>Response.json({id,result})})
   const r=await run('/read',{action:'accounts'},c)
   const data=await r.json()
   assert.equal(r.status,200,data.error)
   assert.match(data.accounts[0].label,/Broker.*margin.*3333/)
   assert.doesNotMatch(JSON.stringify(data),/99990000/)
 }
})
test('unknown account structure, rounded IDs and card numbers cannot authorize a query',async()=>{
 const c=await login()
 for(const payload of [
    '{"accounts":[{"account_card_number":"9999000011112222"}]}',
    '{"accounts":[{"acc_id":1.23456789901e+19}]}',
    '{"accounts":[{"acc_id":"a/b"}]}',
    '{"other":{"id":11112222}}',
    'Unexpected response with private data'
 ]){
  const calls=mcp({account_authorized_trd_accs:id=>Response.json({id,result:{content:[{type:'text',text:payload}]}})})
  const r=await run('/read',{action:'accounts'},c)
  const out=await r.json()
  assert.equal(r.status,502)
  assert.ok(['accountList','accountId','accountText'].includes(out.error))
  assert.doesNotMatch(JSON.stringify(out),/private|99990000|11112222/)
  assert.equal(calls.length,1)
 }
})
test('an empty authorized list is distinct from a broken reply',async()=>{
 const c=await login()
 mcp({account_authorized_trd_accs:id=>Response.json({id,result:{structuredContent:{accounts:[]}}})})
 const r=await run('/read',{action:'accounts'},c)
 assert.deepEqual(await r.json(),{accounts:[]})
})
test('buffered SSE from a plain-text gateway preserves numeric IDs and checks the RPC request ID',async()=>{
 const c=await login()
 for(const valid of [true,false]){
   mcp({account_authorized_trd_accs:id=>new Response('event: message\ndata: {"id":'+(valid?id:id+1)+',"result":{"structuredContent":{"accounts":[{"acc_id":'+accountId+'}]}}}\n\n')})
   const r=await run('/read',{action:'accounts'},c)
   const out=await r.json()
   if(valid)assert.match(out.accounts[0].label,/3333$/)
   else assert.equal(out.error,'rpcReply')
 }
})

// Public wire shape, synthetic values. Futu examples are under
// https://open.futunn.com/api/trading/account/get-accounts
test('Futu trading s/d envelope: select the second account, preserve uint64 and read both balances and positions',async()=>{
 const c=await login()
 const encoded='{"s":"ok","d":{"accounts":[{"account_id":100000000000000002,"security_firm":"Broker","acc_type":"cash"},{"account_id":180000000000000003,"security_firm":"Broker","acc_type":"margin","account_card_number":"PRIVATE"}]}}'
 const mockText=value=>id=>Response.json({id,result:{content:[{type:'text',text:value}]}})
 const calls=mcp({
   account_authorized_trd_accs:mockText(encoded),
   account_funds:id=>Response.json({id,result:{structuredContent:{s:'ok',d:{currency:'USD',total_assets:'125.35',cash:'50.20'}}}}),
   account_positions:mockText(JSON.stringify({s:'ok',d:[
     {code:'US.AAPL',qty:'1.5',currency:'USD',cost_price:'75.30',cost_price_valid:true},
     {code:'HK.00700',qty:'2',currency:'HKD',cost_price:'200',cost_price_valid:false}
   ]}))
 })
 const a=await (await run('/read',{action:'accounts'},c)).json()
 assert.equal(a.accounts.length,2)
 assert.notEqual(a.accounts[0].key,a.accounts[1].key)
 assert.match(a.accounts[1].label,/margin.*0003/)
 assert.doesNotMatch(JSON.stringify(a),/1800000000|PRIVATE/)
 const p=await (await run('/read',{action:'portfolio',key:a.accounts[1].key,currency:'USD'},c)).json()
 for(const method of ['account_funds','account_positions']){
   assert.equal(calls.find(x=>x.name===method).arguments.acc_id,'180000000000000003')
 }
 assert.equal(p.funds.total_assets,125.35)
 assert.equal(p.funds.cash,50.2)
 assert.equal(p.positions[0].qty,1.5)
 assert.equal(p.positions[0].cost_price,75.3)
 assert.equal(p.positions[1].cost_price,null)
 assert.equal(p.positions[1].currency,'HKD')
})
test('Futu success envelopes can include an explicitly empty account list',async()=>{
 const c=await login()
 mcp({account_authorized_trd_accs:id=>Response.json({id,result:{structuredContent:{s:'ok',d:{accounts:[]}}}})})
 assert.deepEqual(await (await run('/read',{action:'accounts'},c)).json(),{accounts:[]})
})
test('Futu business failures never select embedded data and never leak errtext',async()=>{
 const c=await login()
 for(const [payload,expected] of [
   [{s:'error',errcode:485210001,errmsg:'invalid currency'},'currency'],
   [{s:'error',errcode:403,errmsg:'access denied'},'permission'],
   [{s:'error',errcode:123,errmsg:'unknown failure'},'broker'],
   [{ret_code:-11,ret_msg:'rate limited'},'rate'],
   [{ret_code:-9,ret_msg:'access denied'},'permission']
 ]){
   const reply={...payload,d:{accounts:[{account_id:accountId}]},message:'private account details'}
   mcp({account_authorized_trd_accs:id=>Response.json({id,result:{content:[{type:'text',text:JSON.stringify(reply)}]}})})
   const response=await run('/read',{action:'accounts'},c)
   assert.deepEqual(await response.json(),{error:expected})
 }
})
test('Futu quote errors with HTTP 200 are not mistaken for a missing symbol',async()=>{
 const c=await login('quotes')
 mcp({
  quote_market_snapshot:id=>Response.json({id,result:{structuredContent:{ret_code:-9,ret_msg:'permission_denied',data:{snapshot_list:[]}}}}),
  quote_history_kline:id=>Response.json({id,result:{structuredContent:{ret_code:0,data:{kline_list:[{date:20261211,close:211}]}}}})
 })
 const q=await (await run('/read',{action:'quote',symbol:'US.AAPL'},c)).json()
 assert.equal(q.snapshotError,'permission')
 assert.equal(q.bars[0].close,211)
})
test('chart requests share one fixed URL, including when user data is in query parameters',async()=>{
 const {gzipSync}=await import('node:zlib')
 globalThis.fetch=async(url,options)=>{
   assert.equal(url,'https://terrylou0523-glitch.github.io/jarvis-nucleus-quant/jarvis-charts.json.gz')
   assert.deepEqual(options.headers,{'Accept-Encoding':'identity'})
   return new Response(gzipSync('{"version":"same"}'))
 }
 assert.equal((await (await run('/charts?private=yes')).json()).version,'same')
})
