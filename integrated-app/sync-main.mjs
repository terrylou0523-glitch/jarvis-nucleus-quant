import {readFileSync,writeFileSync,mkdirSync} from 'node:fs'
import {join} from 'node:path'
import {execFileSync} from 'node:child_process'
const root=process.argv[2]||'../backend/app/static'
const read=f=>readFileSync(join(root,f),'utf8')
const save=(f,txt)=>writeFileSync(join("jarvis",f),txt.replace(/[ \t]+$/gm,"").trimEnd()+"\n")
mkdirSync('jarvis',{recursive:true})
const raw=read('index.html')
const [html,js]=raw.split('  <script>\n')
if(!js||!js.includes('window.jarvisBroker.mount')||!html.includes('jarvis-scroll')) throw Error('Unsupported Jarvis template')
const main=js.slice(js.indexOf('    (() => {'),js.indexOf('</script>'))
if(main.includes('window.__META__ =')||main.includes('serviceWorker')||!main.endsWith('  '))throw Error('Unexpected script boundaries')
save('main.js',main)
const layout=html
 .replace(/<script src="https:\/\/www.gstatic.com[^"]+"><\/script>/,'<link rel="stylesheet" href="/base.css">')
 .replace(/<title>.*?<\/title>/,'<title>J.A.R.V.I.S. · 美股研究與富途持倉</title>')
 .replace('</head>','<link rel="stylesheet" href="/app.css"></head>')
 .replace(/<details class="text-xs">\s*<summary[^>]*>[^<]*Gemini Proxy[^<]*<\/summary>[\s\S]*?<\/details>/,'<p class="text-xs text-[#84a9c9]">截圖辨識會將你選擇嘅圖片傳到 Google Gemini。富途連線毋須上載圖片。</p>')
 .replace('<main id="jarvis-scroll" class="space-y-3"></main>', '<main id="jarvis-scroll" class="space-y-3"><div class="hud-card p-4 text-sm" role="status" id="loading">正在載入 Jarvis 市場數據…</div></main>')
 .replace('id="hdr-sub">105 美股 · 全美 7,350','id="hdr-sub">載入中')
 .replace('id="island-regime" class="text-[#00e5ff]">LIVE','id="island-regime" class="text-[#00e5ff]">JARVIS')
if(layout.includes('gstatic')||layout.includes('id="futu-api-base"'))throw Error('Remove third-party executable content')
save('layout.html',layout)
for(const name of ['funds','providers']) {
 const parts=read(name+'.html').split('<script>')
 if(!parts[1])throw Error('Check '+name+' markup')
 save(name+'.html',parts[0]+'<script src="/'+name+'.js"></script>'+parts[1].split('</script>')[1])
 save(name+'.js',parts[1].split('</script>')[0])
}
for(const f of ['manifest.json','icon.svg'])save(f,read(f))
execFileSync(process.env.TAILWIND_BIN||'tailwindcss',['--content','./jarvis/layout.html,./jarvis/main.js','--minify','--output','jarvis/base.css'],{stdio:'inherit'})
