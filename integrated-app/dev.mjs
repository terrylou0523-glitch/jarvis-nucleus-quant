import {createServer} from 'node:http'
import {randomBytes} from 'node:crypto'
import {existsSync,readFileSync} from 'node:fs'
const {default:app}=await import('./dist/preview/index.js')
const env={PREVIEW_ONLY:true,SESSION_KEY:randomBytes(32).toString('hex')}
let version=1,stored=JSON.stringify({owner:null,fills:[],reports:[{id:'sample',date:'示範',session:'CHECK',action:'暫不操作',reason:'測試介面，未接入正式報告。',status:'預覽',next:'核實可用現金及未完成委託。',updated:new Date().toISOString()}]})
env.BUCKET={get:async()=>stored?{etag:String(version),json:async()=>JSON.parse(stored)}:null,put:async(k,s)=>{stored=s;return {etag:String(++version)}}}
const arg=name=>process.argv.includes(name)?process.argv[process.argv.indexOf(name)+1]:null
createServer(async(req,res)=>{
  const url=new URL(req.url,'http://localhost')
  if(url.pathname==='/snapshot'&&existsSync('.preview.snapshot.json')){
    res.writeHead(200,{'Content-Type':'application/json'})
    return res.end(readFileSync('.preview.snapshot.json'))
  }
  const body=[]
  for await(const part of req)body.push(part)
  const request=new Request(url,{method:req.method,body:body.length?Buffer.concat(body):undefined,headers:{...req.headers,origin:req.headers.origin===('http://'+req.headers.host)?url.origin:'','oai-authenticated-user-id':'preview'}})
  const result=await app.fetch(request,env)
  res.writeHead(result.status,Object.fromEntries(result.headers))
  res.end(Buffer.from(await result.arrayBuffer()))
}).listen(Number(arg('--port')||process.env.PORT)||5173,arg('--host')||'127.0.0.1')
