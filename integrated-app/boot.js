'use strict'
;(async()=>{
  const stage=document.getElementById('jarvis-scroll')
  const loading=document.getElementById('loading')
  const dock=document.querySelector('.jarvis-dock')
  const choose=e=>{
    const button=e.target.closest('[data-tab]')
    if(!button)return
    const tab=button.dataset.tab
    for(const b of dock.querySelectorAll('[data-tab]')){
      if(b===button)b.setAttribute('aria-current','page')
      else b.removeAttribute('aria-current')
    }
    if(tab==='my')return openEarly()
    window.jarvisBroker.startInFutu=false
    window.jarvisBroker.startInScan=tab==='scan'
    window.jarvisBroker.initialScreen=tab
    document.getElementById('early-broker')?.remove()
    loading.textContent=tab==='scan'?'正在載入收市訊號及優先排名…':'正在載入'+button.textContent.trim()+'…'
  }
  const stopEarly=()=>dock.removeEventListener('click',choose)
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
  dock.addEventListener('click',choose)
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
