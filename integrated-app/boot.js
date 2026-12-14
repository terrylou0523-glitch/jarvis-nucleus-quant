'use strict'
;(async()=>{
  const stage=document.getElementById('jarvis-scroll')
  const loading=document.getElementById('loading')
  const fallback=()=>{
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
    ui.onload=()=>{if(loading.isConnected)fallback()}
    document.body.append(ui)
  } catch{fallback()}
})()
