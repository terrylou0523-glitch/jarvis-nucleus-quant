import {readFileSync, mkdirSync, writeFileSync} from 'node:fs'
const preview=process.argv.includes('--preview')
const client=preview?'offline-test-client':process.env.FUTU_CLIENT_ID?.trim()
if(!client)throw Error('Set FUTU_CLIENT_ID for production, or use npm run build:preview')
const target=preview?'dist/preview':'dist/server'
const read=f=>readFileSync(f,'utf8')
const pages={'/':read('jarvis/layout.html')+read('index.html')+
  '<script src="/app.js"></script><script src="/boot.js"></script></body></html>'}
for(const f of ['app.js','app.css','boot.js','v6.html','v6.css','v6.js'])pages['/'+f]=read(f)
for(const f of ['main.js','base.css','providers.html','providers.js','funds.html','funds.js','manifest.json','icon.svg'])pages['/'+f]=read('jarvis/'+f)
mkdirSync(target,{recursive:true})
writeFileSync(target+'/index.js','const CLIENT = '+JSON.stringify(client)+';\nconst PAGES = '+JSON.stringify(pages)+';\n'+read('worker.mjs')+'\n'+read('v6-router.mjs'))
