import test from 'node:test'
import assert from 'node:assert/strict'
import app from './dist/preview/index.js'
const origin='https://jarvis-futu-52q.xtgmdzwtt5.chatgpt.site'
test('Journal authentication, report replay, inventory and concurrent updates',async()=>{
 let n=0,data
 const env={BUCKET:{get:async()=>data?{etag:String(n),json:async()=>JSON.parse(data)}:null,put:async(k,v,o)=>{assert.equal(k,'v6/private/state-v1.json');assert.equal(n?o.onlyIf.etagMatches:o.onlyIf.etagDoesNotMatch,n?String(n):'*');data=v;return {etag:String(++n)}}}}
 async function call(role,b,expected=200){
 const headers={'content-type':'application/json'}
 if(role==='engine')headers['x-jarvis-v6']='engine'
 else if(role)Object.assign(headers,{'oai-authenticated-user-id':role,'x-jarvis-v6':'book',origin})
 const res=await app.fetch(new Request(origin+'/api/v6',{headers,method:b?'POST':'GET',body:JSON.stringify(b)}),env)
 assert.equal(res.status,expected);return res.json()
 }
 const date='2026-01-05',p={date,id:date+'-CHECK',session:'CHECK',action:'test',reason:'test',status:'ok',next:'test',seed:{date,id:'start1',qty:10,ticker:'SPYM',price:80}}
 await call('',undefined,403)
 await call('engine',p)
 assert.ok((await call('engine',p)).duplicate)
 assert.equal((await call('visitor')).positions.SPYM.qty,10)
 const b={id:'fill1',price:80,qty:2,bucket:'core',date,ticker:'SPYM',fee:2,rev:'1'}
 await call('visitor',b);await call('visitor',b)
 assert.equal((await call('engine')).positions.SPYM.qty,12)
 await call('visitor',{...b,id:'fill2'},409)
 await call('visitor',{...b,id:'fill3',qty:-13,rev:'2'},400)
 await call('other',undefined,403)
 await call('visitor',{...b,id:'fill4',qty:-2,rev:'2'})
 await call('engine',{...p,session:'OPEN',id:date+'-OPEN',rev:'3',fills:[{...b,id:'fill5',ticker:'QQQM'}]})
 const last=await call('visitor')
 assert.equal(last.positions.SPYM.qty,10);assert.equal(last.positions.QQQM.qty,2);assert.equal(last.reports.length,2)
})
