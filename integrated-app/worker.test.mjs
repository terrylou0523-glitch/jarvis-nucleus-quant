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
const sweepURL='/api/sweep/quotes'
const quoteRows=()=>Array.from({length:6100},(_,i)=>({symbol:'T'+i,lastsale:'$185.35',volume:'123',marketCap:'52180069522.00'}))
test('manual sweep fetches one fixed public list without cookies or account identity, never dates undated quotes',async()=>{
 const rows=quoteRows()
 rows[0]={symbol:' BRK/B ',lastsale:'$1,234.50',volume:'1,000',marketCap:'N/A',name:'unneeded'}
 rows[1]={symbol:'ABC^P',lastsale:'$0.153',volume:'1.5',marketCap:'0'}
 rows[2].lastsale='$0'
 rows[3].lastsale='125.31junk'
 rows[4].symbol='__proto__'
 rows[5].volume='0'
 let calls=0
 globalThis.fetch=async(url,opts)=>{
   calls++
   assert.equal(url,'https://api.nasdaq.com/api/screener/stocks?tableonly=true&limit=0&offset=0&download=true')
   assert.deepEqual(opts.headers,{'User-Agent':'Jarvis Research US Daily Scanner/1.0',Accept:'application/json'})
   assert.equal(opts.redirect,'manual')
   assert.equal(opts.cache,'no-store')
   assert.ok(opts.signal instanceof AbortSignal)
   assert.equal(opts.body,undefined)
   return Response.json({data:{asOf:calls===1?null:'2026-12-24',rows},status:{rCode:200}})
 }
 const r=await run(sweepURL+'?symbol=secret&url=other',null,'sensitive=cookie')
 assert.equal(r.status,200)
 assert.match(r.headers.get('cache-control'),/no-store/)
 assert.equal(r.headers.get('set-cookie'),null)
 const {received_at,as_of,quotes}=await r.json()
 assert.equal(as_of,null)
 assert.equal(new Date(received_at).toISOString(),received_at)
 assert.deepEqual(quotes['BRK-B'],{price:1234.5,volume:1000,market_cap:null})
 assert.deepEqual(quotes['ABC^P'],{price:0.153,volume:null,market_cap:null})
 assert.deepEqual(quotes.T5,{price:185.35,volume:0,market_cap:52180069522})
 assert.equal(Object.keys(quotes).length,rows.length-3)
 assert.equal(Object.hasOwn(quotes,'__proto__'),false)
 assert.equal((await(await run(sweepURL)).json()).as_of,'2026-12-24')
 assert.equal((await run(sweepURL,{})).status,405)
 assert.equal(calls,2)
})
test('manual sweep refuses upstream errors, partial lists, ambiguous prices and oversized downloads',async()=>{
 const rows=quoteRows()
 const checkFailure=async(reply,status=502)=>{
   globalThis.fetch=reply
   const result=await run(sweepURL)
   assert.equal(result.status,status)
   assert.deepEqual(Object.keys(await result.json()),['error'])
 }
 await checkFailure(async()=>{throw Error('SECRET')})
 for(const status of [302,429,503,206])await checkFailure(async()=>new Response('SECRET',{status}),status===429?429:502)
 await checkFailure(async()=>new Response('{'))
 await checkFailure(async()=>new Response('x'.repeat(8*1024*1024+1)))
 await checkFailure(async()=>Response.json({data:{rows:rows.slice(0,15)}}))
 await checkFailure(async()=>Response.json({data:{rows,totalrecords:'7100'}}))
 await checkFailure(async()=>Response.json({data:{rows:[...rows,rows[0]]}}))
 await checkFailure(async()=>Response.json({data:{rows:rows.map(r=>({...r,lastsale:'—'}))}}))
})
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
  assert.equal(options.cache,'no-store')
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

// In-memory stand-in for R2 conditional puts. Fresh requests intentionally omit
// all browser cookies, as when iOS launches a different isolated WebView.
function storeFor(t) {
 const rows=new Map()
 let count=0
 env.BUCKET={
  async head(key){return rows.get(key)||null},
  async get(key){return rows.get(key)||null},
  async put(key,content,{onlyIf}={}){
    if(onlyIf?.etagMatches&&rows.get(key)?.etag!==onlyIf.etagMatches)return null
    if(onlyIf?.etagDoesNotMatch==='*'&&rows.has(key))return null
    const entry={etag:String(++count),text:async()=>content}
    rows.set(key,entry)
    return entry
  }
 }
 t.after(()=>{delete env.BUCKET})
 return rows
}
async function authorizeSaved(reply=token,mode='portfolio') {
 const {state,c}=await start(mode)
 globalThis.fetch=async(url,options)=>{
   assert.equal(url,'https://webapi.futunn.com/oauth2/token')
   assert.equal(options.body.get('grant_type'),'authorization_code')
   return Response.json(reply)
 }
 const r=await run('/futu/return?code=test&state='+state,null,c)
 assert.equal(r.headers.get('location'),'/?auth=ok')
 assert.ok(!r.headers.getSetCookie().some(x=>x.startsWith('__Host-jfv1session=')))
}
const statusOf=async(...args)=>(await run('/status',null,...args)).json()
test('sealed grant survives a cookie-free restart, is owner-only, never reads balances at startup',async t=>{
 const rows=storeFor(t)
 await authorizeSaved()
 const calls=mcp()
 const s=await statusOf()
 assert.equal(s.scope,'quote:read trade:read')
 assert.ok(s.saved&&s.renewable)
 assert.ok(s.until>Date.now()+13*86400000)
 assert.equal(rows.size,1)
 const [[key,blob]]=rows
 assert.doesNotMatch(key+await blob.text()+JSON.stringify(s),/owner|mock|99990000|refresh_token|access_token/)
 assert.equal((await statusOf('','another')).scope,'')
 assert.equal((await run('/read',{action:'accounts'},'','another')).status,401)
 assert.equal((await run('/status',null,'',null)).status,401)
 const other='futu/v2/'+createHash('sha256').update(origin+'|another').digest('base64url')
 rows.set(other,blob)
 assert.equal((await statusOf('','another')).scope,'')
 assert.deepEqual(calls,[])
 assert.equal((await run('/read',{action:'accounts'})).status,200)
 assert.deepEqual(calls.map(c=>c.name),['account_authorized_trd_accs'])
 const bye=await run('/disconnect',new URLSearchParams())
 assert.equal(bye.headers.get('location'),'/?auth=bye')
 assert.equal((await statusOf()).scope,'')
 assert.notEqual(await rows.get(key).text(),await blob.text())
})
test('promotes a previous sealed cookie once, never replays it after disconnect or privilege downgrade',async t=>{
 const c=await login()
 const oldStatus=await run('/status',null,c)
 assert.match(oldStatus.headers.getSetCookie().find(v=>v.startsWith('__Host-jfv1session=')),/Max-Age=1209[0-9]{3}/)
 const rows=storeFor(t)
 assert.equal((await statusOf(c,'other')).scope,'')
 assert.equal(rows.size,0)
 const migrated=await run('/status',null,c)
 assert.match(migrated.headers.getSetCookie().find(v=>v.startsWith('__Host-jfv1session=')),/Max-Age=0/)
 assert.equal((await statusOf()).scope,'quote:read trade:read')
 await authorizeSaved({...token,scope:'quote:read'},'quotes')
 assert.equal((await statusOf(c)).scope,'quote:read')
 assert.equal((await run('/read',{action:'accounts'},c)).status,403)
 await run('/disconnect',new URLSearchParams())
 assert.equal((await statusOf(c)).scope,'')
 assert.equal((await run('/read',{action:'accounts'},c)).status,401)
})
test('refresh survives 503, 429, malformed replies and timeouts, reuses nonrotating grant and stops at expiry',async t=>{
 t.mock.timers.enable({apis:['Date'],now:Date.now()})
 storeFor(t)
 await authorizeSaved({...token,refresh_token_expires_in:3*3600})
 const initial=await statusOf()
 assert.equal(initial.until-Date.now(),10800000)
 t.mock.timers.tick(7300000)
 const read=()=>run('/read',{action:'accounts'})
 for(const reply of [new Response(null,{status:503}),new Response(null,{status:429}),new Response('not json'),null]){
  globalThis.fetch=async()=>{if(reply)return reply;throw Error('timeout')}
  const r=await read()
  assert.ok([429,502].includes(r.status))
  assert.equal((await statusOf()).until,initial.until)
 }
 mcp()
 const send=globalThis.fetch
 let renewed=0
 globalThis.fetch=async(url,opt)=>{
  if(!url.endsWith('/token'))return send(url,opt)
  assert.equal(opt.body.get('refresh_token'),renewed===2?'rotated':token.refresh_token)
  renewed++
  return Response.json({...token,expires_in:90,refresh_token:renewed===2?'rotated':undefined})
 }
 for(let i=0;i<3;i++){
   assert.equal((await read()).status,200)
   assert.equal((await statusOf()).until,initial.until)
   t.mock.timers.tick(92000)
 }
 assert.equal(renewed,3)
 t.mock.timers.tick(3600000)
 assert.equal((await statusOf()).scope,'')
 assert.equal((await read()).status,401)
 assert.equal(renewed,3)
})
test('a single premature MCP 401 or expired business token triggers exactly one renewal and retry',async t=>{
 storeFor(t)
 for(const failure of ['http','embedded','twice']){
   await authorizeSaved()
   mcp()
   const send=globalThis.fetch
   let refresh=0,opened=0
   globalThis.fetch=async(url,opt)=>{
     if(url.endsWith('/token')){refresh++;return Response.json(token)}
     const {id,method}=JSON.parse(opt.body)
     if(method==='initialize'&&++opened&&(failure==='twice'||(opened===1&&failure==='http')))return new Response(null,{status:401})
     if(method==='tools/call'&&opened===1&&failure==='embedded')return Response.json({id,result:{structuredContent:{errcode:-12102}}})
     return send(url,opt)
   }
   const r=await run('/read',{action:'accounts'})
   assert.equal(r.status,failure==='twice'?502:200)
   assert.equal(refresh,1);assert.equal(opened,2)
   assert.equal((await statusOf()).scope,'quote:read trade:read')
 }
})
test('confirmed revocation clears the owner grant, an access-only grant uses its own expiry',async t=>{
 storeFor(t)
 await authorizeSaved({...token,expires_in:30})
 globalThis.fetch=async()=>Response.json({error:'invalid_grant'},{status:400})
 assert.equal((await run('/read',{action:'accounts'})).status,401)
 assert.equal((await statusOf()).scope,'')
 await authorizeSaved({...token,refresh_token:undefined,expires_in:40})
 const info=await statusOf()
 assert.equal(info.renewable,false)
 assert.ok(info.until-Date.now()<=40000)
 mcp()
 assert.equal((await run('/read',{action:'accounts'})).status,200)
})
test('disconnect wins over both an in-flight renewal and a pending OAuth callback',async t=>{
 storeFor(t)
 await authorizeSaved({...token,expires_in:20})
 const pending=await start()
 globalThis.fetch=async()=>{
  await run('/disconnect',new URLSearchParams())
  return Response.json(token)
 }
 const r=await run('/read',{action:'accounts'})
 assert.equal(r.status,409)
 assert.equal((await statusOf()).scope,'')
 globalThis.fetch=async()=>Response.json(token)
 const callback=await run('/futu/return?code=test&state='+pending.state,null,pending.c)
 assert.equal(callback.headers.get('location'),'/?auth=changed')
 assert.equal((await statusOf()).scope,'')
})
test('storage outages never downgrade to browser tokens or falsely confirm disconnect',async t=>{
 storeFor(t)
 await authorizeSaved()
 const bucket=env.BUCKET
 env.BUCKET={get:async()=>{throw Error('private')},put:async()=>{throw Error('private')}}
 const r=await run('/status')
 assert.equal(r.status,503)
 assert.deepEqual(await r.json(),{error:'storage'})
 const bye=await run('/disconnect',new URLSearchParams())
 assert.equal(bye.headers.get('location'),'/?auth=storage')
 env.BUCKET=bucket
 assert.equal((await statusOf()).scope,'quote:read trade:read')
})
test('a pending browser-only authorization cannot overwrite a newer owner-wide disconnect',async t=>{
 const legacy=await start()
 storeFor(t)
 await run('/disconnect',new URLSearchParams())
 globalThis.fetch=async()=>{throw Error('must not exchange this code')}
 const r=await run('/futu/return?code=test&state='+legacy.state,null,legacy.c)
 assert.equal(r.headers.get('location'),'/?auth=changed')
 assert.equal((await statusOf()).scope,'')
})
test('health checks the private storage binding without using customer keys or contacting an account API',async t=>{
 storeFor(t)
 const keys=[]
 env.BUCKET.head=async k=>{keys.push(k);return null}
 globalThis.fetch=async(url,opts)=>{
  assert.equal(opts.headers?.Authorization,undefined)
  return new Response(null,{status:url.endsWith('/mcp')?401:200})
 }
 const health=await (await run('/health',null,'',null)).json()
 assert.deepEqual(keys,['health/connection-store'])
 assert.deepEqual(health,{issuer:200,mcp:401,config:true,saved:true})
})

test('mobile approval once followed by new WebView on each launch for two weeks',async t=>{
 t.mock.timers.enable({apis:['Date'],now:Date.now()})
 const rows=storeFor(t)
 const form=await mobilePost(await mobileContext())
 const state=new URL(form.headers.get('location')).searchParams.get('state')
 let logins=0,renewals=0
 globalThis.fetch=async (url,opt)=>{
  assert.equal(opt.body.get('grant_type'),'authorization_code')
  logins++
  return Response.json(token)
 }
 const r=await run('/futu/return?state='+state+'&code=mock',null,cookie(form,'login'))
 assert.equal(r.headers.get('location'),'/?auth=ok')
 const calls=mcp(),send=globalThis.fetch
 globalThis.fetch=async(url,opt)=>{
   if(!url.endsWith('/token'))return send(url,opt)
   assert.equal(opt.body.get('grant_type'),'refresh_token')
   assert.equal(opt.body.get('refresh_token'),token.refresh_token)
   renewals++
   return Response.json({...token,refresh_token:undefined})
 }
 for(let n=0;n<42;n++){
   const old=calls.length
   const worker=(await import('./dist/preview/index.js?_isolated='+n)).default
   const headers={'oai-authenticated-user-id':'owner'}
   const status=await worker.fetch(new Request(origin+'/status',{headers}),env)
   const s=await status.json()
   assert.equal(s.scope,'quote:read trade:read')
   assert.equal(calls.length,old)
   Object.assign(headers,{Cookie:cookie(status,'csrf'),'Content-Type':'application/json','X-Jarvis-CSRF':s.csrf,Origin:'null','Sec-Fetch-Site':'same-origin'})
   const read=body=>worker.fetch(new Request(origin+'/read',{method:'POST',headers,body:JSON.stringify(body)}),env)
   const a=await (await read({action:'accounts'})).json()
   const p=await (await read({action:'portfolio',key:a.accounts[0].key,currency:'USD'})).json()
   assert.equal(p.positions[0].code,'US.AAPL')
   assert.equal(p.funds.total_assets,501)
   assert.equal(rows.size,1)
   t.mock.timers.tick(8*60*60*1000)
 }
 assert.equal((await statusOf()).scope,'')
 assert.equal((await run('/read',{action:'accounts'})).status,401)
 assert.equal(logins,1)
 assert.equal(renewals,41)
})
async function connectFromApp(){
 const ctx=await mobileContext()
 const r=await run('/connect',new URLSearchParams({mode:'portfolio',continuity:'1',csrf:ctx.csrf}),ctx.jar)
 const uri=new URL(r.headers.get('location'))
 const login=cookie(r,'login')
 return {ctx,login,uri,path:'/futu/return?code=test-code&state='+uri.searchParams.get('state')}
}
function resumeFrom({ctx,login},overrides={}){
 const headers={'Content-Type':'application/json','Sec-Fetch-Site':'same-origin',Origin:'null',
 'oai-authenticated-user-id':'owner',cookie:ctx.jar+'; '+login,'X-Jarvis-CSRF':ctx.csrf,...overrides}
 return app.fetch(new Request(origin+'/resume',{method:'POST',headers,body:'{}'}),env)
}
test('iOS split cookie jars require same Site identity plus original browser proof and PKCE, only once',async t=>{
 const rows=storeFor(t)
 const flow=await connectFromApp()
 let issued=0
 globalThis.fetch=async (url,init)=>{
   assert.equal(createHash('sha256').update(init.body.get('code_verifier')).digest('base64url'),flow.uri.searchParams.get('code_challenge'))
   assert.equal(init.body.get('code'),'test-code')
   issued++
   return Response.json(token)
 }
 assert.equal((await statusOf(flow.login)).pending,true)
 assert.equal((await resumeFrom(flow)).status,200)
 assert.equal((await (await resumeFrom(flow)).json()).result,'waiting')
 assert.equal((await run(flow.path,null,'','someone-else')).headers.get('location'),'/?auth=state')
 assert.equal((await run(flow.path+'&iss=https://example.org')).headers.get('location'),'/?auth=state')
 assert.equal((await run(flow.path+'&code=duplicate')).headers.get('location'),'/?auth=state')
 const response=await run(flow.path)
 assert.equal(response.headers.get('location'),'/?auth=handoff')
 assert.equal((await run(flow.path)).headers.get('location'),'/?auth=state')
 assert.equal(issued,0)
 assert.equal((await statusOf()).scope,'')
 assert.equal((await resumeFrom(flow,{'X-Jarvis-CSRF':'other'})).status,403)
 assert.equal((await resumeFrom(flow,{'oai-authenticated-user-id':'other'})).status,403)
 assert.equal((await resumeFrom(flow,{Origin:'https://other.example'})).status,403)
 assert.equal((await (await resumeFrom({...flow,login:''})).json()).result,'idle')
 for(const entry of rows.values())assert.doesNotMatch(await entry.text(),/test-code|mock-only|refresh|code_verifier/)
 const result=await (await resumeFrom(flow)).json()
 assert.deepEqual(result,{result:'ok'})
 assert.equal((await statusOf()).scope,'quote:read trade:read')
 assert.equal((await (await resumeFrom(flow)).json()).result,'changed')
 assert.equal(issued,1)
 const reconnect=await run('/connect',new URLSearchParams({mode:'portfolio',continuity:'1'}))
 assert.equal(reconnect.headers.get('location'),'/?auth=restored')
})
test('owner handoff expires, cannot overwrite a disconnect or supersede newer intent',async t=>{
 t.mock.timers.enable({apis:['Date'],now:Date.now()})
 storeFor(t)
 globalThis.fetch=async()=>{throw Error('no token exchange allowed')}
 const first=await connectFromApp()
 const second=await connectFromApp()
 assert.equal((await run(first.path)).headers.get('location'),'/?auth=state')
 assert.equal((await run(second.path)).headers.get('location'),'/?auth=handoff')
 await run('/disconnect',new URLSearchParams())
 assert.equal((await (await resumeFrom(second)).json()).result,'changed')
 const third=await connectFromApp()
 t.mock.timers.tick(600001)
 assert.equal((await run(third.path)).headers.get('location'),'/?auth=state')
 assert.equal((await (await resumeFrom(third)).json()).result,'idle')
 assert.equal((await statusOf()).scope,'')
})
test('same-tab PKCE still completes directly; cancellation does not grant access',async t=>{
 storeFor(t)
 const first=await connectFromApp()
 assert.equal((await run(first.path+'&error=access_denied',null,first.login)).headers.get('location'),'/?auth=cancel')
 assert.equal((await statusOf()).scope,'')
 const second=await connectFromApp()
 let n=0
 globalThis.fetch=async()=>{n++;return Response.json(token)}
 assert.equal((await run(second.path,null,second.login)).headers.get('location'),'/?auth=ok')
 assert.equal((await run(second.path,null,second.login)).headers.get('location'),'/?auth=state')
 assert.equal((await statusOf()).scope,'quote:read trade:read')
 assert.equal(n,1)
})

test('only allow-listed public chart versions may recover a mixed release',async()=>{
 const {gzipSync}=await import('node:zlib')
 const root='https://terrylou0523-glitch.github.io/jarvis-nucleus-quant/'
 const good='a'.repeat(64),missing='b'.repeat(64),other='c'.repeat(64)
 const calls=[]
 const chart=version=>app.fetch(new Request(origin+'/charts?query=private',{
   headers:{'X-Jarvis-Chart-Version':version,'oai-authenticated-user-id':'not-for-public-data',Cookie:'session=private'}
 }),env)
 globalThis.fetch=async(url,options)=>{
   calls.push(url)
   assert.deepEqual(options.headers,{'Accept-Encoding':'identity'})
   assert.equal(options.redirect,'manual')
   if(url===root+'scan-status.json')return Response.json({format:1,revisions:[other,good]})
   assert.equal(url,root+'chart-revisions/'+good+'.json.gz')
   return new Response(gzipSync(JSON.stringify({version:good,charts:{}})))
 }
 assert.equal((await chart('US.AAPL')).status,400)
 assert.equal((await chart('../bad')).status,400)
 assert.deepEqual(calls,[])
 assert.equal((await chart(missing)).status,409)
 assert.deepEqual(calls,[root+'scan-status.json'])
 assert.equal((await (await chart(good)).json()).version,good)
 assert.deepEqual(calls,[root+'scan-status.json',root+'scan-status.json',
   root+'chart-revisions/'+good+'.json.gz'])
})

test('fresh market reads bypass the upstream cache and send no caller metadata',async()=>{
 const root='https://terrylou0523-glitch.github.io/jarvis-nucleus-quant/'
 const trace=[]
 const {gzipSync}=await import('node:zlib')
 globalThis.fetch=async(url,options)=>{
   trace.push(url)
   assert.equal(options.cache,'no-store')
   assert.equal(options.redirect,'manual')
   assert.deepEqual(options.headers||{},url.endsWith('scan-index.json')?{}:{'Accept-Encoding':'identity'})
   if(url.endsWith('jarvis-main.json.gz'))return new Response(null,{status:404})
   if(url.endsWith('scan-index.json'))return Response.json({ABC:['STALE_QUOTE']})
   return new Response(gzipSync(JSON.stringify({version:'verified'})))
 }
 for(const path of ['/snapshot','/charts','/scan-index.json']){
   const r=await run(path+'?private=yes',undefined,'private=yes')
   assert.equal(r.status,200)
   assert.deepEqual(await r.json(),path==='/scan-index.json'?{ABC:['STALE_QUOTE']}:{version:'verified'})
 }
 assert.deepEqual(trace,['jarvis-main.json.gz','jarvis-data.json.gz','jarvis-charts.json.gz','scan-index.json'].map(x=>root+x))
})

test('a cached compact list is replaced only by a newer, independently verified Pages release',async()=>{
 const {gzipSync}=await import('node:zlib')
 const root='https://terrylou0523-glitch.github.io/jarvis-nucleus-quant/'
 const current='{"data":"cached"}',next='{"data":"published"}'
 const digest=createHash('sha256').update(next).digest('hex')
 const older=new Date(Date.now()-600000).toUTCString()
 const newer=new Date(Date.now()-120000).toUTCString()
 const body=(text,stamp)=>new Response(gzipSync(text),{headers:{'Last-Modified':stamp}})
 for(const mode of ['new','unchanged','older','wrong-digest','network','429','bad-gzip','invalid-date','future','redirect']){
   const calls=[]
   globalThis.fetch=async(url,opts)=>{
     calls.push([url,opts.headers,opts.redirect])
     if(url===root+'jarvis-main.json.gz')return body(current,older)
     if(url===root+'scan-status.json')return Response.json({format:1,revisions:[mode==='wrong-digest'?'a'.repeat(64):digest]})
     if(mode==='network')throw Error('unavailable')
     if(mode==='unchanged')return new Response(null,{status:304})
     if(mode==='429')return new Response(null,{status:429})
     if(mode==='redirect')return Response.redirect('https://example.invalid/')
     if(mode==='bad-gzip')return new Response('invalid',{headers:{'Last-Modified':newer}})
     return body(next,mode==='older'?older:mode==='invalid-date'?'bad':mode==='future'?new Date(Date.now()+3600000).toUTCString():newer)
   }
   const res=await run('/snapshot?private=yes',undefined,'private=yes')
   assert.equal(res.status,200)
   assert.equal(await res.text(),mode==='new'?next:current,mode)
   assert.equal(res.headers.get('x-jarvis-snapshot'),mode==='new'?'verified-full':null)
   const opts={'Accept-Encoding':'identity'}
   const expected=[[root+'jarvis-main.json.gz',opts,'manual'],
      [root+'jarvis-data.json.gz',{...opts,'If-Modified-Since':older},'manual']]
   if(['new','wrong-digest','bad-gzip'].includes(mode))expected.push([root+'scan-status.json',opts,'manual'])
   assert.deepEqual(calls,expected,mode)
 }
})

test('spread needs independent same-session timestamps, with no inferred times',async()=>{
 const c=await login('quotes')
 const stamp=Date.parse('2025-12-11T19:20:00Z')
 const s={code:'US.AAPL',last_price:100,data_date:'2025-12-11',update_time:stamp/1000,bid_price:99,ask_price:101}
 mcp({quote_market_snapshot:id=>Response.json({id,result:{structuredContent:{snapshot_list:[s]}}})})
 const quote=async()=>(await (await run('/read',{action:'quote',symbol:s.code},c)).json()).snapshot
 assert.equal((await quote()).time,stamp)
 assert.equal((await quote()).book,null)
 s.bid_time=stamp/1000;s.ask_time=stamp+30000
 assert.deepEqual((await quote()).book,{bid:99,ask:101,bidAt:stamp,askAt:stamp+30000})
 s.ask_time++
 assert.equal((await quote()).book,null)
 s.ask_time=stamp;s.ask_price=98
 assert.equal((await quote()).book,null)
 s.ask_price=101;s.data_date='2025-12-10'
 assert.equal((await quote()).book,null)
})
test('public scan status is fixed and never forwarded identity',async()=>{
 const received=[]
 globalThis.fetch=async(url,opt)=>{
   received.push([url,opt])
   return Response.json({format:1,scan:{ready:false}})
 }
 const res=await run('/scan-status.json?position=AAPL',null,'private')
 assert.equal(res.status,200)
 assert.equal(received.length,1)
 assert.equal(received[0][0],'https://terrylou0523-glitch.github.io/jarvis-nucleus-quant/scan-status.json')
 assert.equal(received[0][1].cache,'no-store')
 assert.doesNotMatch(JSON.stringify(received),/AAPL|private|owner|cookie|authorization/i)
})
