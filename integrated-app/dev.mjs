import {createServer} from 'node:http'
import {randomBytes} from 'node:crypto'
import {existsSync,readFileSync} from 'node:fs'
const {default:app}=await import('./dist/preview/index.js')
const env={PREVIEW_ONLY:true,SESSION_KEY:randomBytes(32).toString('hex')}
const arg=name=>process.argv.includes(name)?process.argv[process.argv.indexOf(name)+1]:null
createServer(async(req,res)=>{
  const url=new URL(req.url,'http://localhost')
  if(url.pathname==='/snapshot'&&existsSync('.preview.snapshot.json')){
    res.writeHead(200,{'Content-Type':'application/json'})
    return res.end(readFileSync('.preview.snapshot.json'))
  }
  const request=new Request(url,{method:req.method,headers:{'oai-authenticated-user-id':'preview'}})
  const result=await app.fetch(request,env)
  res.writeHead(result.status,Object.fromEntries(result.headers))
  res.end(Buffer.from(await result.arrayBuffer()))
}).listen(Number(arg('--port')||process.env.PORT)||5173,arg('--host')||'127.0.0.1')
