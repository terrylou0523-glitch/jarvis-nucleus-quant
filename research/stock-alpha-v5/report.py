"""Print the frozen V5 report. Numeric claims are specific to the 2026-12-14 study."""
from pathlib import Path
import pandas as pd
import numpy as np
from weasyprint import HTML
import sys
root='https://github.com/terrylou0523-glitch/jarvis-nucleus-quant'
def tab(headers,rows):
    return '<table><thead><tr>'+''.join('<th>'+c+'</th>' for c in headers.split('|'))+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+str(c)+'</td>' for c in row)+'</tr>' for row in rows)+'</tbody></table>'
def p(v,n=2):return f'{v*100:.{n}f}%'.replace('-','−')
def d(v,n=2):return f'{v*100:+.{n}f}'.replace('-','−')
def ref(url,label):return '<a href="'+url+'">'+label+'</a>'
def plot():
    m=pd.read_csv('results/monthly.csv')
    m=m[m.month>='2023-01']
    assert (m.factor=='flow').sum()==43
    x=lambda i:40+540*i/43
    y=lambda val:218-(val-70)*1.38
    lines=['<svg xmlns="http://www.w3.org/2000/svg" width="677" height="252" viewBox="0 0 677 252" font-family="DejaVu Sans" font-size="11">']
    for h in (80,100,125,150,175,200):
        a=y(h)
        col='#87a3af' if h==100 else '#dce7ed'
        lines.append(f'<path d="M40 {a}H580" stroke="{col}" fill="none"/><text x="31" y="{a+4}" text-anchor="end" fill="#516e81">{h}</text>')
    for k,l in [(0,'2023.01'),(12,'2024.01'),(24,'2025.01'),(36,'2026.01'),(43,'2026.08')]:
        lines.append(f'<text x="{x(k)}" y="239" text-anchor="middle" fill="#516e81">{l}</text>')
    for f,col in [('spy','#162e51'),('flow','#008779'),('accel','#a87000'),('sector','#be4b44')]:
        q=m[m.factor==('flow' if f=='spy' else f)]
        v=100*np.r_[1,(1+q['spy' if f=='spy' else 'top_net']).cumprod()]
        pts=' '.join(f'{x(i):.1f},{y(z):.1f}' for i,z in enumerate(v))
        lines.append(f'<polyline fill="none" stroke="{col}" stroke-linejoin="round" stroke-width="2.5" points="{pts}"/><circle cx="580" cy="{y(v[-1])}" r="3.6" fill="{col}"/><text x="592" y="{y(v[-1])+5}" fill="{col}" font-size="13" font-weight="bold">{v[-1]:.2f}</text>')
    return ''.join(lines)+'</svg>'
style="""
@page {size:A4;margin:0}
*{box-sizing:border-box}
body{margin:0;color:#1d344b;background:white;font-family:'Noto Sans CJK HK',sans-serif;font-size:10.7pt;line-height:1.62}
section {position:relative;page-break-after:always;height:297mm;width:210mm;padding:13mm 15mm 15mm;border-top:2mm solid #007f77}
section:last-child{page-break-after:auto}
header,footer{color:#51718a;font:bold 9.1pt 'DejaVu Sans';letter-spacing:.06em}
header{border-bottom:1px solid #bbcdd9;padding-bottom:9px}
footer{position:absolute;left:15mm;right:15mm;bottom:11mm;padding-top:9px;border-top:1px solid #bbcdd9;letter-spacing:.03em;font-size:8.1pt}
.right{float:right}.tag{color:#007f77;font-size:10pt;font-weight:700;letter-spacing:1.2px;margin:20px 0 3px}
h1,h2,h3{margin:0;color:#112f4b;line-height:1.35;letter-spacing:.01em}
h1{font-size:23.5pt;line-height:1.4;margin:0 0 10px}
h2{font-size:14pt;margin:18px 0 6px}
h3{font-size:11pt;color:#00695f;margin:14px 0 3px}
p{margin:4px 0 8px}b,strong{color:#122f48}
.lead {font-size:11.2pt;margin-bottom:14px}
.note{font-size:9.3pt;line-height:1.58;color:#506779}
.call{background:#e9f5f2;border-left:3.7px solid #078b79;padding:11px 15px;margin:14px 0 10px}
table{width:100%;border-collapse:collapse;line-height:1.45;font-variant-numeric:tabular-nums;margin:8px 0 10px;white-space:nowrap;font-size:10pt}
th,td{padding:7.6px 7px;text-align:right;border-bottom:1px solid #dae4e9}
th{color:white;background:#153855;font-size:9.1pt}
tr:nth-child(even){background:#f0f5f8}th:first-child,td:first-child{text-align:left;padding-left:10px;font-weight:700}
a{color:#006960;text-decoration:underline}
.legend{font-size:9.5pt;font-weight:bold;margin-top:8px;text-align:center}
svg{display:block;margin-top:1px}
.tight td,.tight th{padding:6.4px;font-size:9.3pt}
.two{display:flex;gap:18px}.two>div{width:50%}.two h3{margin-top:7px}
"""
pages=[]
def page(kicker,title,content):
    i=len(pages)+1
    pages.append(f'<section><header>JARVIS &nbsp; / &nbsp; EQUITY RESEARCH &nbsp; 05 <span class="right">2026.12.14 &nbsp; · &nbsp; US EQUITIES</span></header><div class="tag">{kicker}</div><h1>{title}</h1>{content}<footer>JARVIS &nbsp; / &nbsp; STOCK ALPHA &nbsp; &nbsp; &nbsp; RESEARCH ONLY <span class="right">0{i} &nbsp; / &nbsp; 04</span></footer></section>')
order={'flow':'機構持股廣度','accel':'盈利加速','sector':'行業輪動','revision':'盈利預測上調*'}
seg=pd.read_csv('results/segments.csv').set_index(['factor','segment'])
summ=pd.read_csv('results/summary.csv').set_index('factor')
hold=seg.xs('holdout',level='segment')
event=pd.read_csv('results/events.csv').set_index(['factor','segment','horizon'])
assert np.isclose(hold.loc['flow','top_net'],.19347257) and not summ.pass_gate.any()
page('01　第一階段研究結論','四項選股訊號暫時都未通過驗證',f"""
<p class="lead">最接近 20% 目標的是機構持股廣度。2023 年 1 月至 2026 年 7 月，持股機構數目增幅最高的一組，扣成本後年化 <b>19.35%</b>，同期 SPY 為 <b>22.00%</b>。增加交易成本後，強組只剩 15.13%。</p>
<h2>最後一段的年化回報及最大回撤</h2>
{tab("強組|扣成本|壓力成本|同樣本等權|同期 SPY|最大回撤",[[n]+[p(hold.loc[f,k]) for k in ('top_net','stress','base_net','spy_cagr','mdd')] for f,n in order.items()])}
<p class="note">月末定訊號，下個交易日開市買入，持有至再下一個月首個開市。每邊成本 0.10%，壓力測試 0.25%，按月全組換倉。同樣本等權使用相同成本。SPY 為含息買入持有基準，未扣交易費。回撤按每月開市調倉點計，月內跌幅可能更大。</p>
<h2>同樣由 100 美元開始，43 個月後剩多少</h2>
<div class="legend"><span style="color:#162e51">━　SPY</span>　　 <span style="color:#008779">━　機構持股廣度</span>　　 <span style="color:#a87000">━　盈利加速</span>　　 <span style="color:#be4b44">━　行業輪動</span></div>
{plot()}
<p class="note">* 預測上調只作探索。最後一段截至 2026 年 2 月，共 38 個月中有 33 個有效月份，缺訊號時持有現金。上圖只比較完整的 43 個月，終值取 2026 年 8 月 3 日開市。</p>
<p><b>拉長至 2015 年 1 月起的 139 個月，</b>盈利加速扣成本年化 12.03%，機構持股廣度 10.93%，行業輪動 4.17%，同期 SPY 13.64%。機構廣度最近一段的表現未能代表完整週期。</p>
<div class="call"><b>研究決定　</b>保留機構持股及盈利加速作前瞻觀察。未有足夠把握提高實盤權重，亦沒有按結果調換強弱方向。Jarvis 現行策略及富途連接維持原狀。</div>
""")
page('02　跨時段重複性','盈利加速三段同向，但優勢很小',f"""
<p class="lead">每月先按公開資料分組，再比較下月回報。表內顯示強組減弱組的平均月差，單位為百分點。正數代表強組領先。這個差距用來檢驗排序能力，並非可直接取得的交易收益。</p>
{tab('因素|2015–18|2019–22|2023–26¹|全段|正回報差年份',[[n]+[d(seg.loc[(f,s),'spread'],3) if (f,s) in seg.index else '無資料' for s in ['early','repeat','holdout','full']]+[f"{int(summ.loc[f,'positive_years'])} / {int(summ.loc[f,'years'])}"] for f,n in order.items()])}
<p class="note">¹ 截至 2026 年 7 月，最後一年未滿一年。* 預測資料只涵蓋 2021 年 6 月起的 49 個有效月份。其餘各項 139 個月。各年份以當年有效月份的平均回報差判定正負。</p>
<h2>剔除最佳年份，再檢查有沒有獨立解釋力</h2>
{tab('因素|95% 區間（月差）|去最佳年|控制後|校正後 p',[[n,d(summ.loc[f,'lo'])+' 至 '+d(summ.loc[f,'hi']),d(summ.loc[f,'ex_best'],3),d(summ.loc[f,'controlled'],3),f"{summ.loc[f,'holm']:.3f}"] for f,n in order.items()])}
<p class="note">按月控制個股 12 至 1 個月動量、126 日波動、20 日平均美元成交額對數，另控制行業分類，輪動本身除外。六個月循環區塊重抽 5,000 次，區間未作多重調整。四項正向假設以 Holm 校正，缺正式資料的預測項按 p = 1 處理，區間只描述代理數據。</p>
<h3>機構廣度最接近目標，回報依賴其他特徵</h3>
<p>最後一段強組相對同一母體每月高 0.564 個百分點，弱組低 0.105 個百分點。但強弱差由 +0.668 降至控制後 −0.082。2019–22 年的方向亦相反。單憑持有人數增加，難以解釋額外回報。</p>
<h3>盈利加速對舊成分股的覆蓋敏感</h3>
<p>全期 12 年中只有 7 年為正，少於門檻的 8 年。補入歷史申報及名稱可交叉核對的舊成分股後，樣本由 36,275 增至 39,131 個股月，最後一段月差由 +0.067 變成 −0.080 個百分點。</p>
<h3>行業輪動未能重複早期優勢</h3>
<p>最後一段 43 個月只有 14 個月強組勝出。改在三項都有資料的共同樣本比較，月差仍是 −2.27 個百分點。用同一段跌幅反向設計交易，會引入事後選擇偏差。</p>
""")
cont=pd.read_csv('results/continued.csv').set_index(['factor','segment','horizon'])
page('03　訊號時點與外部證據','首次進入強組之後，股價有領先嗎？',f"""
<p class="lead">當月剛進入強組的股票，可能已經反映了消息。要判斷訊號有沒有走在股價之前，先找上月可評分但未入強組的股票，由下個交易日開市開始計算超越 SPY 的回報。</p>
<h2>最後一段的相對回報，單位為百分點</h2>
{tab('因素|新入次數¹|新入 5 日|新入 21 日|新入 63 日|持續 63 日',[[n,f"{event.loc[(f,'holdout',21),'n']:,}"]+[d(event.loc[(f,'holdout',h),'excess']) for h in (5,21,63)]+[d(cont.loc[(f,'holdout',63),'excess'])] for f,n in order.items()])}
<p class="note">¹ 次數按 21 個交易日完整窗口。新入事件同股最少相隔 63 個交易日。只計完整窗口，先同月等權，再跨月平均，未扣成本。「持續」為事後補充，指連續兩個月入強組，同一持倉可以重複出現。兩種窗口會重疊，不能將事件數當成獨立樣本數。</p>
<div class="call"><b>最值得跟進的差異　</b>機構持股廣度新入組後 63 日落後 0.46 個百分點，持續入組則領先 1.00 個百分點。但持續組在前兩段分別落後 0.01 和 0.16 個百分點，未見穩定重複。13F 屬季度申報，連續兩月入選可能沿用同一份資料。</div>
<h2>用早於主測試的資料交叉核對</h2>
<h3>分析員修訂有歷史文獻支持，效果隨權重而變</h3>
<p>Open Source Asset Pricing 的 REV6 由 1976 年 9 月至 2013 年 12 月，448 個月等權強弱差平均 +0.87 個百分點。研究發表後的 1997–2013 年縮至 +0.52，市值加權再降至 +0.21，後者 95% 區間由 −0.34 至 +0.74。原碼使用年度預測及多月變化，與本次固定財季的 30 日變動不同。</p>
<h3>行業動量的歷史證據未能移植到本次個股分類</h3>
<p>Kenneth French 49 行業組合在 1970–2013 年，過去第 6 至第 2 個月表現最佳十組對最差十組，月差 +0.32 個百分點，95% 區間 −0.04 至 +0.70。同一歷史時代亦有其他分類錄得正回報，定義改變會影響結果。</p>
<h3>排除過早使用申報資料的結果</h3>
<p>外部 DelBreadth 由季末起算，可能早於公開披露。今次直接重建 SEC 申報，固定季結後第 61 日才可使用。盈利加速另用四筆皆有直接披露的利潤重測，全段月差 +0.19 個百分點，95% 區間仍跨過零。</p>
""")
page('04　核實方法與下一步','哪些條件會改變結論？',f"""
<h2>首要限制是舊成分股缺價</h2>
<p>按當時標普 500 名單逐月篩選，共 767 個代號、70,060 個股月。經價格、流動性及身份檢查，有 576 個代號、59,783 個股月合格。每個因子再獨立檢查資料。研究只涵蓋這批美國大型股，不能推論全美股市。</p>
{tab('截至 2026 年 8 月 18 日的身份|原始股月|合格股月|覆蓋率',[['仍屬指數','55,289','54,226','98.08%'],['已離開指數或代號已變','14,771','5,557','37.62%'],['全部','70,060','59,783','85.33%']])}
<p class="note">這個身份分類只用於事後審計。退市及改名缺漏形成倖存者偏差。未有股票於入選後缺開市或終價，無法藉此證明未入樣本的股票沒有損失。重用代號、重列財報及回溯修正仍有風險。</p>
<h2>四項資料如何進入排序</h2>
<p><b>機構持股廣度　</b>同一批連續兩季申報機構的新增持有人減退出者，除以上季持有人數，分母至少 20。量度持有人數，不能推算淨買入金額。</p>
<p><b>盈利加速　</b>首次申報的單季淨利潤按年增長，減去前季按年增長。比較期均須盈利，送交日後才生效。未單列第四季時以全年減首九個月計算。</p>
<p><b>行業輪動　</b>以 126 日相對 SPY 的日回報，配對相關度最高的行業 ETF。按 126 至 21 個交易日前表現比較最強和最弱各兩個行業。其餘三項按個股首尾各 20% 分組。</p>
<p><b>預測上調　</b>核對同一財季、相隔 25 至 35 日、正數 EPS、兩次各至少五位分析員、拆股及上傳日期。453 個記錄日只有 237 個可對應唯一提交。缺幣種及會計口徑的資料不列作正式驗證。</p>
<div class="call"><b>下一個可驗證的里程碑　</b>已保存 2026 年 12 月 14 日的 503 個代號，438 個通過本季預測初檢。2027 年 1 月 8 至 18 日可首次配對，目標日 1 月 13 日。須核對同一財季、美元、會計口徑及拆股。這次屬資料演練，正式驗證仍要持續保存月末快照，補齊歷史退市回報，再用新期間測試。</div>
<p class="note">來源及核對　{ref(root+'/blob/ff3ea95/docs/stock-alpha-protocol-v5.md','事前規格')}　{ref(root+'/tree/6547d4d/research/stock-alpha-v5','前段結果')}　{ref('https://github.com/fja05680/sp500/tree/a2430f2af0c79ddf0748e91de11bdeb1616ab5a7','歷史成分')}　{ref('https://finance.yahoo.com/','Yahoo Finance')}　{ref('https://www.sec.gov/data-research/sec-markets-data/form-13f-data-sets','SEC 13F')}　{ref('https://www.sec.gov/search-filings/edgar-application-programming-interfaces','SEC XBRL')}<br>{ref('https://www.dolthub.com/repositories/post-no-preference/earnings','DoltHub earnings')}　{ref('https://www.openassetpricing.com/data/','Open Source Asset Pricing')}　{ref('https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html','Kenneth French Data Library')}　{ref('https://13f.info/manager/0000093751-state-street-corp','13F 發行人對照')}</p>
""")
html='<!doctype html><html lang="zh-HK"><meta charset="utf-8"><title>Jarvis 個股超額回報研究 · 第一階段</title><style>'+style+'</style><body>'+''.join(pages)+'</body></html>'
HTML(string=html).write_pdf(sys.argv[1] if len(sys.argv)>1 else 'Jarvis-Alpha-V5.pdf')
