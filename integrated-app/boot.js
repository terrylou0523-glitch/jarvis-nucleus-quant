'use strict'
;(async()=>{
  const stage=document.getElementById('jarvis-scroll')
  const loading=document.getElementById('loading')
  const my=document.getElementById('nav-my')
  const scan=document.getElementById('nav-scan')
  const openScan=()=>{
    window.jarvisBroker.startInScan=true
    window.jarvisBroker.startInFutu=false
    document.getElementById('early-broker')?.remove()
    loading.textContent='正在載入收市訊號及優先排名…'
  }
  const stopEarly=()=>{
    my.removeEventListener('click',openEarly)
    scan.removeEventListener('click',openScan)
  }
  const openEarly=()=>{
    window.jarvisBroker.startInScan=false
    if(document.getElementById('early-broker'))return
    window.jarvisBroker.startInFutu=true
    loading.textContent='市場研究載入中，富途可先使用。'
    const holder=document.createElement('div')
    holder.id='early-broker'
    stage.append(holder)
    window.jarvisBroker.mount(holder,null,true)
  }
  my.addEventListener('click',openEarly)
  scan.addEventListener('click',openScan)
  if(window.jarvisBroker.startInFutu)openEarly()
  const fallback=()=>{
    stopEarly()
    loading.textContent='暫未能載入市場數據，富途查詢仍然可用。'
    const retry=document.createElement('button')
    retry.textContent='重新載入'
    retry.className='btn-cyan p-2 rounded-lg'
    retry.onclick=()=>location.reload()
    loading.append(' ',retry)
    const holder=document.createElement('div')
    stage.append(holder)
    window.jarvisBroker.mount(holder,null)
    for(const b of document.querySelectorAll('.dock-btn'))b.onclick=()=>location.reload()
  }
  try {
    const r=await fetch('/snapshot',{cache:'no-store'})
    if(!r.ok)throw Error()
    const {meta,stocks}=await r.json()
    if(!meta?.as_of_date||!meta?.risk_dashboard||!stocks||Object.keys(stocks).length===0)throw Error()
    window.__META__=meta
    window.__STOCKS__=stocks
    const ui=document.createElement('script')
    ui.src='/main.js'
    ui.onerror=fallback
    ui.onload=()=>{stopEarly();if(loading.isConnected)fallback()}
    document.body.append(ui)
  } catch{fallback()}
})()
