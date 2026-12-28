from __future__ import annotations

from typing import Any

# Curated institutional Cantonese business overviews & economic moat profiles
# covering S&P 500 / Nasdaq-100 leaders and PIT model benchmarks.
STOCK_DOSSIERS: dict[str, dict[str, Any]] = {
    "AAPL": {
        "business": "全球消費科技與生態系統龍頭，核心業務涵蓋 iPhone、Mac、iPad、穿戴裝置，以及高毛利服務生態（App Store、iCloud、Apple Pay、音樂與廣告）。",
        "moat_rating": "WIDE",
        "moat_sources": ["極高生態轉換成本", "全球頂級品牌無形資產", "自研晶片軟硬整合"],
        "catalysts": ["Apple Intelligence 裝置端 AI 帶動換機週期", "服務業務營收占比與毛利率持續創高", "巨額自由現金流持續回購股票"],
        "risks": ["大中華區高階手機競爭加劇", "歐美反壟斷監管影響 App Store 抽成"],
    },
    "MSFT": {
        "business": "企業級軟件與雲端基礎設施霸主，三大核心板塊為 Azure 雲端與 AI 運算、生產力軟件（Microsoft 365、LinkedIn、Copilot）及個人運算（Windows、Xbox）。",
        "moat_rating": "WIDE",
        "moat_sources": ["企業作業流程極高轉換成本", "Azure 全球超大規模網絡效應", "生態綁定定價權"],
        "catalysts": ["Azure AI 雲端工作負載高速擴張", "企業 Copilot 席次滲透率與 ARPU 提升"],
        "risks": ["AI 資料中心資本開支龐大短期壓抑自由現金流利潤率", "企業 IT 預算週期性放緩"],
    },
    "NVDA": {
        "business": "全球 AI 加速運算與 GPU 晶片絕對霸主，提供資料中心 AI 訓練／推論晶片（Blackwell / Hopper）、高速網絡（InfiniBand / NVLink）及 CUDA 軟件平台。",
        "moat_rating": "WIDE",
        "moat_sources": ["CUDA 開發者生態鎖定效應", "軟硬體與高速互連全棧整合", "GPU 架構與加速運算函式庫"],
        "catalysts": ["主權 AI 與超大規模雲端廠 Blackwell 集群放量", "企業級推論與機器人邊緣運算新市場"],
        "risks": ["雲端巨頭自研 ASIC 晶片分流", "高估值對資本開支見頂高度敏感", "出口管制政策風險"],
    },
    "AVGO": {
        "business": "結合高壁壘客製化晶片（AI ASIC、高速網通交換晶片、射頻）與高毛利企業基礎設施軟件（VMware）的半導體併購複利巨頭。",
        "moat_rating": "WIDE",
        "moat_sources": ["客製化 AI ASIC 深度共同設計壁壘", "VMware 企業虛擬化高轉換成本", "頂級規模與定價能力"],
        "catalysts": ["超大規模雲端客戶客製化 AI XPU 訂單倍增", "VMware 轉向訂閱制釋放高現金流利潤率"],
        "risks": ["單一大客戶集中度風險", "併購後高槓桿對利率敏感"],
    },
    "KLAC": {
        "business": "全球半導體製程控制（Process Control）與晶圓檢測設備供應商，先進製程微縮越複雜對其光學與電子束檢測需求越剛性。",
        "moat_rating": "WIDE",
        "moat_sources": ["光學與電子束缺陷檢測技術", "晶圓廠認證極高轉換成本", "龐大裝機量帶來高毛利維護服務"],
        "catalysts": ["2nm / GAA 與 HBM 先進封裝推升檢測步驟倍增", "長期高 ROIC 與穩定回購分紅"],
        "risks": ["晶圓廠資本開支週期性波動", "半導體設備出口限制"],
    },
    "MLI": {
        "business": "北美銅管、黃銅棒材、鋁製品及暖通空調（HVAC）流體控制零組件龍頭，擁有高度垂直整合製造能力與極佳淨現金資產負債表。",
        "moat_rating": "NARROW",
        "moat_sources": ["北美規模化產能與成本優勢", "深耕建築與工業經銷網絡", "零淨債強健現金緩衝"],
        "catalysts": ["北美電網升級、資料中心散熱與基建翻新需求", "同業整合與高回報資本配置"],
        "risks": ["銅鋁原物料價格劇烈波動", "美國商業與住宅營建週期放緩"],
    },
    "BLDR": {
        "business": "全美最大結構建築材料與預製組件供應商，為大型建商提供桁架、門窗、數位化施工設計與物流整合服務，顯著縮短建商施工週期。",
        "moat_rating": "NARROW",
        "moat_sources": ["全美最大規模採購與配送網絡", "高附加價值預製件轉換成本", "高度分散市場的併購整合者"],
        "catalysts": ["美國長期住房結構性短缺支撐新屋開工", "數位設計平台提高高毛利增值產品占比"],
        "risks": ["房貸利率維持高檔壓抑短期開工率", "木材與建材價格週期起伏"],
    },
    "EXP": {
        "business": "美國本土水泥、骨料與石膏牆板核心生產商，專注於美國內陸與陽光帶高成長區域，天然受惠於水泥高運費半徑保護的區域壟斷格局。",
        "moat_rating": "WIDE",
        "moat_sources": ["礦場許可證稀缺與有效規模壁壘", "重物運費高築區域定價護城河", "極高毛利與資本效率"],
        "catalysts": ["美國聯邦基建法案與製造業回流帶動水泥長線需求", "區域產能受限維持強勁提價能力"],
        "risks": ["惡劣天氣影響施工進度", "能源與運輸成本上漲"],
    },
    "PHM": {
        "business": "全美前三大型住宅建商，產品線覆蓋首購、換屋與 Del Webb 退休社區，近年成功轉型輕資產「土地選擇權（Lot Option）」模式，大幅提升 ROIC。",
        "moat_rating": "NARROW",
        "moat_sources": ["全國規模採購與供應鏈優勢", "輕資產土地選擇權高資本效率", "Del Webb 銀髮社區品牌壁壘"],
        "catalysts": ["美國人口結構剛性住房需求", "穩健現金流持續回購股份推升每股淨值"],
        "risks": ["按揭利率攀升壓抑買家負擔能力", "建築勞工與地價通脹"],
    },
    "DECK": {
        "business": "高成長鞋履品牌營運商，旗下擁有跑鞋現象級品牌 HOKA 與經典生活方式品牌 UGG，透過直營電商（DTC）與精準庫存控制創造極高毛利率與 ROIC。",
        "moat_rating": "NARROW",
        "moat_sources": ["HOKA 與 UGG 強大品牌無形資產", "直營渠道高定價權與毛利", "零負債高現金流體質"],
        "catalysts": ["HOKA 國際市場（歐亞）與服飾品類高速擴張", "DTC 占比提升推動營業利益率擴張"],
        "risks": ["時尚與運動鞋潮流更迭風險", "同業（On / Nike）加大跑鞋競爭"],
    },
    "HUBB": {
        "business": "專注電網現代化與工業電氣基礎設施的關鍵零組件龍頭，提供高壓變電站連接器、智慧電表、配電自動化及工業安全電氣解決方案。",
        "moat_rating": "WIDE",
        "moat_sources": ["電力公用事業嚴苛安規認證壁壘", "高轉換成本與關鍵任務可靠性", "強大電網設備定價權"],
        "catalysts": ["AI 資料中心用電激增驅動北美老舊電網汰換長週期", "再生能源併網與儲能基礎設施投資"],
        "risks": ["公用事業專案核准與預算遞延", "銅鋼等原材料成本波動"],
    },
    "GOOGL": {
        "business": "全球數位搜尋與線上廣告霸主，擁有 Google Search、YouTube、Android、Chrome 與高速成長的 Google Cloud（含自研 TPU 與 Gemini AI）。",
        "moat_rating": "WIDE",
        "moat_sources": ["搜尋與 YouTube 雙邊網絡效應", "全球最大數據與廣告投放演算法優勢", "自研 TPU 全棧 AI 成本優勢"],
        "catalysts": ["Google Cloud 利潤率加速擴張與企業 AI 變現", "YouTube Shorts 與聯網電視廣告成長"],
        "risks": ["生成式 AI 搜尋工具改變用戶習慣", "美國司法部反壟斷訴訟與分拆風險"],
    },
    "META": {
        "business": "全球最大社交媒體生態集團，旗下 Facebook、Instagram、WhatsApp 與 Threads 觸及全球逾 32 億日活躍用戶，以 AI 精準廣告演算法實現極高現金流。",
        "moat_rating": "WIDE",
        "moat_sources": ["難以複製的全球 30 億+ 社交網絡效應", "AI 推薦引擎推升用戶時長與廣告轉換率", "極高邊際利潤率"],
        "catalysts": ["Advantage+ AI 廣告工具提升廣告主 ROI 與單價", "WhatsApp 商業訊息與 AI 助理變現"],
        "risks": ["Reality Labs 與 AI 算力龐大資本開支", "各國隱私法規與青少年監管"],
    },
    "AMZN": {
        "business": "全球電商與雲端運算雙巨頭，由高毛利 AWS 雲端服務、高速成長的站內廣告業務，以及全美無可匹敵的當日達 Prime 物流履約網絡構成。",
        "moat_rating": "WIDE",
        "moat_sources": ["Prime 會員與區域化物流極深規模護城河", "AWS 全球第一雲端生態高轉換成本", "零售數據驅動高毛利廣告飛輪"],
        "catalysts": ["AWS AI 基礎設施與 Bedrock 平台需求爆發", "區域倉儲自動化持續拉升北美零售營業利益率"],
        "risks": ["跨境低價電商競爭", "雲端資本開支折舊壓力"],
    },
    "COST": {
        "business": "全球會員制倉儲量販霸主，透過極致精簡 SKU、自有品牌 Kirkland 與低加價率策略換取超過 90% 會員續費率，絕大部分淨利源自穩定會員年費。",
        "moat_rating": "WIDE",
        "moat_sources": ["規模共享經濟與極致採購成本優勢", "90%+ 高黏性會員訂閱護城河", "Kirkland 自有品牌心智佔有"],
        "catalysts": ["全球穩健展店（亞歐與北美）與會員費調升週期", "電商與生鮮供應鏈持續提效"],
        "risks": ["長期本益比偏高帶來估值回調壓力", "通脹放緩影響同店名目銷售增速"],
    },
    "CAT": {
        "business": "全球工程機械、採礦設備與工業發電機組領導者，憑藉全球逾 160 家獨立經銷商網絡與高毛利售後零件服務建立深厚護城河。",
        "moat_rating": "WIDE",
        "moat_sources": ["無可替代的全球經銷商與維修服務網絡", "高毛利售後零件與數位監控黏性", "百年重工品牌與技術積累"],
        "catalysts": ["AI 資料中心備用發電機組訂單強勁", "全球基建與能源轉型採礦設備需求"],
        "risks": ["全球宏觀建築與商品資本開支週期下行", "經銷商庫存去化波動"],
    },
    "JPM": {
        "business": "全美資產規模最大、資本實力最雄厚的全能型金融巨頭，橫跨零售銀行（Chase）、投資銀行、資產管理與全球支付清算。",
        "moat_rating": "WIDE",
        "moat_sources": ["低成本核心存款規模優勢", "投行／商業銀行／支付生態協同", "危機中逆勢併購擴張的堡壘資產負債表"],
        "catalysts": ["資本市場 IPO 與併購投行費用回暖", "數位金融與 AI 風控持續壓低成本收入比"],
        "risks": ["聯準會降息壓縮淨利差（NII）", "經濟衰退推升信用卡與商業地產壞帳準備"],
    },
    "LLY": {
        "business": "全球領先創新藥廠，憑藉 GLP-1 減重與糖尿病重磅藥物（Mounjaro / Zepbound）及阿茲海默症新藥，成為全球市值最高製藥龍頭。",
        "moat_rating": "WIDE",
        "moat_sources": ["長年期新藥專利無形資產壁壘", "全球代謝疾病研發與產能先發優勢", "極高處方藥毛利率"],
        "catalysts": ["GLP-1 口服新藥與心血管／睡眠呼吸中止新適應症擴張", "新產能陸續投產釋放龐大積壓需求"],
        "risks": ["醫保定價談判壓力", "高估值對臨床試驗數據與競品消息高度敏感"],
    },
    "V": {
        "business": "全球最大電子支付清算網絡，連接數十億持卡人、逾億商戶與數萬家金融機構，不承擔信貸違約風險，純賺高利潤率支付過路費。",
        "moat_rating": "WIDE",
        "moat_sources": ["全球四方支付網絡效應護城河", "65%+ 超高營業利益率輕資產模型", "跨境支付與防詐增值服務壁壘"],
        "catalysts": ["全球現金持續轉向數位支付與跨境旅遊消費增長", "Visa Direct 與 B2B 企業支付滲透"],
        "risks": ["歐美支付手續費監管訴訟", "即時帳戶轉帳（A2A）長期替代挑戰"],
    },
    "MA": {
        "business": "全球第二大支付清算網絡，在跨境交易與防詐騙、數據分析等高毛利增值服務領域具備極強定價權與現金轉換能力。",
        "moat_rating": "WIDE",
        "moat_sources": ["全球支付雙邊網絡效應", "極高規模經濟與 55%+ 營業利益率", "網路安全與金融數據服務黏性"],
        "catalysts": ["新興市場數位金融普及與跨境商務擴張", "增值服務（網路安全與數據分析）雙位數成長"],
        "risks": ["監管機構限制刷卡交換費", "宏觀消費增速放緩"],
    },
    "CPRT": {
        "business": "全球線上事故車拍賣平台雙寡頭之首，擁有全美大量稀缺土地資源存放事故車，連接保險公司與全球二手車拆解商，具備強大雙邊網絡效應。",
        "moat_rating": "WIDE",
        "moat_sources": ["保險公司與全球買家雙邊拍賣網絡效應", "稀缺且難以複製的工業土地儲備", "淨現金與高 ROIC 複利機器"],
        "catalysts": ["現代汽車感測器維修昂貴推升報廢率（Total Loss Rate）", "國際市場與重型設備拍賣版圖擴張"],
        "risks": ["二手車拍賣均價回落", "先進駕駛輔助系統長線降低事故頻率"],
    },
    "FICO": {
        "business": "美國個人信用評分標準制定者，逾 90% 美國房貸、車貸與信用卡核貸機構強制採用 FICO Score，並透過企業決策軟件平台擴大經常性收入。",
        "moat_rating": "WIDE",
        "moat_sources": ["金融監管與房貸證券化鎖定的壟斷標準", "極致提價能力（近乎零邊際成本）", "銀行決策軟件高轉換成本"],
        "catalysts": ["房貸評分單價持續調升與再融資活動回溫", "FICO 雲端決策平台年度經常性收入（ARR）高成長"],
        "risks": ["監管推動替代信用評分模型（VantageScore）", "高估值倍數波動"],
    },
    "NUE": {
        "business": "北美最大電弧爐（EAF）再生鋼鐵生產商，靈活變動成本結構遠勝傳統高爐鋼廠，跨週期維持穩健自由現金流與連續逾 50 年股息成長。",
        "moat_rating": "NARROW",
        "moat_sources": ["低成本再生電弧爐彈性產能優勢", "垂直整合廢鋼回收與高附加值鋼品", "北美鋼鐵產業最佳資產負債表"],
        "catalysts": ["美國基建、潔淨能源與資料中心結構鋼材需求", "高附加值下游鋼鐵產品擴產"],
        "risks": ["鋼價受全球產能與工業週期波動", "進口鋼材關稅政策變化"],
    },
    "O": {
        "business": "北美單一租戶淨租賃（Triple-Net Lease）商業不動產信託（REIT）龍頭，擁有逾 15,000 處物業，租戶以抗衰退必需消費零售商為主並按月配發股息。",
        "moat_rating": "NARROW",
        "moat_sources": ["A- 級信用評等帶來低融資成本規模優勢", "高度分散萬處物業與長期淨租約", "月月配息現金流紀律"],
        "catalysts": ["利率環境趨穩擴大收購利差", "進軍歐洲與資料中心／博弈不動產新資產類別"],
        "risks": ["長天期美債殖利率居高不下壓抑 REIT 估值", "個別零售租戶信用風險"],
    },
    "NEE": {
        "business": "全美最大受監管電力公用事業（佛州 FPL）兼全球最大風電、太陽能與儲能開發商，兼具穩定監管報酬與綠電成長雙引擎。",
        "moat_rating": "NARROW",
        "moat_sources": ["佛州受監管電力區域有效規模壟斷", "全美最大再生能源開發規模與融資優勢", "長期購電協議鎖定現金流"],
        "catalysts": ["AI 資料中心帶動美國電力負載創二十年新高", "核電與大型電池儲能項目擴充"],
        "risks": ["高資本開支模式對融資利率高度敏感", "再生能源稅收補貼政策變動"],
    },
    "URI": {
        "business": "全球最大工程與特種設備租賃龍頭，市佔率北美第一，透過龐大車隊密度與高毛利特種設備（發電、溫控、溝渠安全）持續整合中小型同業。",
        "moat_rating": "NARROW",
        "moat_sources": ["北美最大車隊規模與設備採購議價力", "高毛利特種設備一站式解決方案", "數位化車隊調度提升利用率"],
        "catalysts": ["美國製造業回流、大型晶圓廠與資料中心建廠浪潮", "併購整合與強勁自由現金流回購"],
        "risks": ["美國非住宅營建景氣放緩", "大型專案開工節奏遞延"],
    },
    "VLO": {
        "business": "全球最大獨立石油煉油廠與再生柴油龍頭，煉廠集中於美國墨西哥灣沿岸，具備處理重質折價原油與靈活出口成品油的頂級成本優勢。",
        "moat_rating": "NARROW",
        "moat_sources": ["美灣沿岸高複雜度煉廠成本優勢", "重油加工與成品油海運出口靈活性", "高股東回報（回購＋股息）紀律"],
        "catalysts": ["全球新增煉油產能受限支撐長期裂解價差", "永續航空燃料（SAF）與再生柴油業務擴張"],
        "risks": ["成品油裂解價差具強週期性波動", "長期電動車普及壓抑汽油需求"],
    },
    "TSLA": {
        "business": "全球電動車、大型儲能系統（Megapack）與實體 AI（FSD 全自動駕駛與 Optimus 人形機器人）領軍企業，以垂直整合製造重塑汽車與能源業。",
        "moat_rating": "NARROW",
        "moat_sources": ["全球超級充電網絡與電池垂直整合", "龐大真實行車數據驅動 FSD 端到端神經網絡", "高成長 Megapack 儲能系統"],
        "catalysts": ["Robotaxi 自駕車隊商業化與 FSD 授權", "電網級儲能業務毛利率與裝機量飆升"],
        "risks": ["全球電動車價格戰壓縮整車毛利", "高本益比高度依賴 AI/自駕落地進度"],
    },
    "AMD": {
        "business": "高效能運算晶片領導者，主力涵蓋 EPYC 伺服器 CPU、Instinct MI 系列 AI GPU、Ryzen PC 處理器及賽靈思（Xilinx）自適應 FPGA 晶片。",
        "moat_rating": "NARROW",
        "moat_sources": ["先進小晶片（Chiplet）架構與台積電製程合作", "x86 雙寡頭授權壁壘", "EPYC 伺服器市佔持續侵蝕對手"],
        "catalysts": ["MI325X / MI350 AI 加速器切入雲端大廠推論供應鏈", "資料中心 CPU 市佔持續提升"],
        "risks": ["AI 軟件生態（ROCm）仍需追趕 NVIDIA CUDA", "PC 與嵌入式業務週期波動"],
    },
    "NFLX": {
        "business": "全球串流影音霸主，擁有逾 2.8 億付費訂戶，近年成功推出低價廣告方案、打擊帳號共享並跨足體育直播，轉化為高利潤自由現金流機器。",
        "moat_rating": "WIDE",
        "moat_sources": ["全球最大付費規模攤薄原創內容成本", "強大推薦演算法與多語系在地化製作壁壘", "廣告層級開啟第二成長曲線"],
        "catalysts": ["全球廣告技術自建與廣告庫存變現起飛", "體育與大型直播活動拉動會員留存與提價"],
        "risks": ["內容製作通脹", "YouTube 與傳統媒體串流持續爭奪用戶時長"],
    },
    "UNH": {
        "business": "全美最大健康保險與醫療服務集團，透過 UnitedHealthcare 保險業務與高毛利 Optum（數據分析、藥房福利管理、診所網絡）形成閉環醫療生態。",
        "moat_rating": "WIDE",
        "moat_sources": ["全美最大投保規模與議價能力", "Optum 垂直整合醫療數據與成本控管", "難以取代的全國醫療給付網絡"],
        "catalysts": ["美國高齡化帶動 Medicare Advantage 與居家照護需求", "價值導向醫療（Value-Based Care）提升利潤率"],
        "risks": ["醫療賠付率（MLR）上升", "聯邦政府對醫保報銷率與 PBM 監管趨嚴"],
    },
    "TRAP_M": {
        "business": "【法證警訊樣本】帳面營收快速膨脹但應收帳款與應計項目異常攀升的科技硬體企業，自由現金流長期大幅落後帳面淨利。",
        "moat_rating": "NONE",
        "moat_sources": ["無可驗證之經濟護城河（財務品質異常）"],
        "catalysts": ["無正向基本面催化劑"],
        "risks": ["Beneish M-Score 突破 -1.78 財務操縱紅線", "隨時面臨財報重編或流動性危機"],
    },
    "ZOMB_Z": {
        "business": "【債務危機樣本】高槓桿傳統零售連鎖企業，長期受電商衝擊導致同店銷售萎縮，營業利益難以覆蓋利息支出。",
        "moat_rating": "NONE",
        "moat_sources": ["無護城河（資本結構嚴重惡化）"],
        "catalysts": ["僅存債務重組或不確定資產變賣"],
        "risks": ["Altman Z-Score 跌破 1.81 破產紅線", "股權稀釋或清盤歸零風險"],
    },
    "ACCR_S": {
        "business": "【應計陷阱樣本】透過激進存貨資本化與延長帳期美化帳面獲利的工業製造商，營運現金流持續低於淨利。",
        "moat_rating": "NONE",
        "moat_sources": ["無護城河（盈利含金量極低）"],
        "catalysts": ["需待連續四季現金流轉正方具觀察價值"],
        "risks": ["Sloan Accruals > 12% 觸發法證排雷否決", "未來盈餘大幅下修風險"],
    },
}

SECTOR_DEFAULTS: dict[str, dict[str, Any]] = {
    "Information Technology": {
        "biz_tpl": "{name} 為美國資訊科技領域核心上市企業，主營軟硬體平台、企業數位轉型或半導體關鍵技術方案，具備高研發密度與可擴展商業模式。",
        "moat_sources": ["軟硬體生態轉換成本", "專有技術與研發無形資產"],
        "catalysts": ["企業 AI 與雲端數位化資本開支升級", "經常性軟件或先進製程毛利率提升"],
        "risks": ["技術世代更迭與同業競爭", "利率變動影響科技成長股估值倍數"],
    },
    "Communication Services": {
        "biz_tpl": "{name} 屬美國通訊服務與數位媒體核心企業，營運高觸及率平台、電信基礎設施或內容訂閱網絡，以廣告與訂閱費創造穩定現金流。",
        "moat_sources": ["用戶網絡效應與內容版權資產", "全國級通訊頻譜與網路規模"],
        "catalysts": ["數位廣告單價復甦與訂閱 ARPU 提升", "AI 推薦演算法拉升用戶變現效率"],
        "risks": ["用戶注意力競爭加劇", "內容與頻譜資本開支壓力"],
    },
    "Consumer Discretionary": {
        "biz_tpl": "{name} 為美國非必需消費品領導品牌，深耕零售、餐飲、旅遊或耐用品消費市場，核心競爭力取決於品牌溢價、單店經濟與供應鏈週轉。",
        "moat_sources": ["強勢消費品牌無形資產", "全美門店與電商規模採購優勢"],
        "catalysts": ["同店銷售增長與高毛利直營渠道滲透", "庫存優化與持續股票回購"],
        "risks": ["通脹與利率影響美國消費支出動能", "消費趨勢轉變與促銷競爭"],
    },
    "Consumer Staples": {
        "biz_tpl": "{name} 專注日常必需消費品與民生零售，產品具剛性復購特性，跨經濟週期展現極高現金流穩定度與強勁抗通脹定價權。",
        "moat_sources": ["百年民生品牌貨架壟斷力", "全球分銷與採購規模成本優勢"],
        "catalysts": ["產品組合升級與新興市場滲透", "原物料通脹趨緩推動毛利率修復"],
        "risks": ["通路自有品牌低價競爭", "成熟市場銷量自然增速有限"],
    },
    "Financials": {
        "biz_tpl": "{name} 為美國主流金融服務機構（已啟用 Financials 行業分流模型，採用 P/B 與 ROE 評估），業務涵蓋銀行存貸、支付清算、資本市場或資產管理。",
        "moat_sources": ["資金成本與牌照合規規模壁壘", "支付／資管生態高客戶轉換成本"],
        "catalysts": ["資本市場交易量回升與手續費增長", "資本充足率穩健支持分紅與回購"],
        "risks": ["利率曲線變動影響淨利差", "信用週期反轉推升壞帳撥備"],
    },
    "Health Care": {
        "biz_tpl": "{name} 為美國醫療保健核心企業，橫跨創新藥研發、高壁壘醫療器械、生命科學儀器或醫療保險網絡，受惠於人口高齡化長期剛性需求。",
        "moat_sources": ["專利與 FDA 嚴格審批無形資產壁壘", "醫院與臨床醫師極高轉換成本"],
        "catalysts": ["重磅新產品／適應症獲批放量", "高毛利耗材與手術量持續複利成長"],
        "risks": ["醫保定價與藥價監管政策", "臨床試驗或專利懸崖風險"],
    },
    "Industrials": {
        "biz_tpl": "{name} 為美國工業製造、航太國防、鐵路運輸或基建設備關鍵供應商，透過高可靠性工程產品與長期售後維運合約創造穩健現金流。",
        "moat_sources": ["關鍵任務設備高轉換成本與認證壁壘", "高毛利售後零件與服務網絡"],
        "catalysts": ["美國製造業回流、基建法案與電網升級週期", "自動化與併購整合推升營業利潤率"],
        "risks": ["全球 PMI 與工業資本開支週期下行", "供應鏈與熟練勞工成本上升"],
    },
    "Energy": {
        "biz_tpl": "{name} 為美國能源與油氣產業龍頭（週期型企業，估值採長期中樞與資本紀律檢驗），涵蓋上游勘探開採、中下游煉油及能源轉型布局。",
        "moat_sources": ["低開採損益平衡點優質油氣礦區", "一體化煉化與管線物流成本優勢"],
        "catalysts": ["嚴守資本開支紀律並透過高配息／回購回饋股東", "全球能源供需緊平衡支撐油氣價格"],
        "risks": ["國際原油與天然氣價格劇烈週期波動", "能源轉型與碳排監管成本"],
    },
    "Materials": {
        "biz_tpl": "{name} 屬美國基礎原物料、工業氣體或特種化學品核心企業，憑藉稀缺礦產、長約供氣管道或特種配方維持跨週期盈利能力。",
        "moat_sources": ["在地供應管道與有效規模壁壘", "稀缺資源與低成本生產工藝"],
        "catalysts": ["基建翻新與先進製造特種材料需求成長", "長期價格合約轉嫁通脹能力"],
        "risks": ["大宗商品價格與全球製造業需求波動", "環保合規與能源投入成本"],
    },
    "Real Estate": {
        "biz_tpl": "{name} 為美國上市不動產信託（REIT，已啟用 Real Estate 分流模型，採用 P/FFO 與股息殖利率評估），透過優質商業／物流／資料中心物業收取長期穩定租金。",
        "moat_sources": ["核心區位稀缺物業組合與長期租約", "投資級信用評等降低再融資成本"],
        "catalysts": ["租約到期續租租金上調與入住率維持高檔", "利率回穩帶動 NAV 估值修復"],
        "risks": ["利率走高增加再融資利息支出", "特定商業地產空置率上升"],
    },
    "Utilities": {
        "biz_tpl": "{name} 為美國受監管電力與公用事業龍頭（已啟用 Utilities 分流模型，著重股息覆蓋與監管資本報酬），提供區域壟斷性電力與能源配送。",
        "moat_sources": ["政府特許經營區域有效規模壟斷", "受監管費率機制保障穩定現金流"],
        "catalysts": ["AI 資料中心與電動化推升美國用電負載加速成長", "電網資本投資擴大合法監管資產基數（Rate Base）"],
        "risks": ["高負債資本結構對長債利率敏感", "州政府公用事業費率核准遞延"],
    },
}


def build_stock_research_dossier(
    security: dict[str, Any],
    valuation: dict[str, Any],
    mm_signal: dict[str, Any] | None,
    resonance: dict[str, Any],
    trade_plan: dict[str, Any],
    gatekeep: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Build a complete Traditional Chinese institutional Stock Dossier:
      - Business overview & Economic Moat analysis (backed by ROIC/WACC & F-Score)
      - Recommended Holding Horizon (建議持股時長)
      - Complete Execution Strategy Playbook (分批建倉 / 停損 / 保本 / 止盈 / 失效規則)
      - Recommended Position Allocation & Risk Management
    """
    ticker = str(security.get("ticker") or "").upper()
    name = str(security.get("company_name") or ticker)
    sector = str(security.get("gics_sector") or "Industrials")
    gate = str(valuation.get("gate_status") or "PASS")
    quad = str(resonance.get("quadrant") or "WAIT_OR_HOLD")
    action = str(valuation.get("action_signal") or "HOLD_MONITOR")
    f_score = int(valuation.get("piotroski_f_score") or 0)
    roic = valuation.get("roic_5y_median")
    wacc = valuation.get("wacc_est") or 0.09
    p_iv = float(valuation.get("price_to_iv_ratio") or 1.0)
    iv_base = float(valuation.get("iv_base") or 0.0)
    buy_ceil = float(valuation.get("buy_ceiling_price") or 0.0)
    strong_buy = float(valuation.get("strong_buy_price") or 0.0)

    mm = mm_signal or {}
    rs_rank = mm.get("rs_rank")
    st2 = bool(mm.get("trend_template_pass"))
    vcp_pass = bool(mm.get("vcp_pass"))
    vcp_score = float(mm.get("vcp_score_100") or 0.0)

    # 1. Business & Moat Profile
    base = STOCK_DOSSIERS.get(ticker)
    if base:
        business = base["business"]
        moat_rating = base["moat_rating"]
        moat_sources = list(base["moat_sources"])
        catalysts = list(base["catalysts"])
        risks = list(base["risks"])
    else:
        sd = SECTOR_DEFAULTS.get(sector, SECTOR_DEFAULTS["Industrials"])
        business = f"{name} 屬於 {sector}。公司產品、收入來源及客戶結構有待核實。"
        moat_sources = ["行業研究方向：" + source for source in sd["moat_sources"]]
        catalysts = ["行業假設：" + item for item in sd["catalysts"]]
        risks = list(sd["risks"])
        moat_rating = "UNVERIFIED"


    roic_spread_pct = round((float(roic) - float(wacc)) * 100.0, 1) if roic is not None else None
    moat_label_map = {
        "WIDE": "寬護城河 (WIDE MOAT)",
        "NARROW": "窄護城河 (NARROW MOAT)",
        "NONE": "財務風險警示",
        "UNVERIFIED": "待公司資料核實",
    }
    moat_quant_note = (
        f"可用財年中位 ROIC {float(roic)*100:.1f}% vs 資金成本 WACC {float(wacc)*100:.1f}%（超額資本回報 {roic_spread_pct:+.1f}%），Piotroski 財務健檢 {f_score}/9 分。"
        if roic is not None
        else f"已啟用 {sector} 行業專用評估模型，Piotroski 財務健檢 {f_score}/9 分。"
    )

    evidence = {
        "AAPL": ("0000320193", "追蹤服務收入及毛利率，並對照 iPhone 收入。若服務毛利率持續下滑，需重估生態系定價力。"),
        "NVDA": ("0001045810", "核對資料中心收入、毛利率及客戶集中度。大型客戶轉用自研晶片會削弱 CUDA 與互連平台的優勢。"),
        "KLAC": ("0000319201", "對照製程控制設備與服務收入。裝機後的維護需求有助驗證轉換成本，設備銷售則受晶圓廠資本開支影響。"),
    }.get(ticker)
    # 2. Recommended Holding Horizon & Strategy Playbook
    entry_px = float(trade_plan.get("entry_price") or trade_plan.get("pivot") or 0.0)
    bz_lo = float(trade_plan.get("buy_zone_low") or entry_px)
    bz_hi = float(trade_plan.get("buy_zone_high") or entry_px * 1.03)
    stop_px = float(trade_plan.get("stop_loss") or entry_px * 0.92)
    stop_pct = float(trade_plan.get("pivot_stop_pct") or 7.0)
    r1 = float(trade_plan.get("r1_breakeven") or entry_px * 1.07)
    r2 = float(trade_plan.get("r2_target") or entry_px * 1.14)
    r3 = float(trade_plan.get("r3_target") or entry_px * 1.21)
    trim_iv = round(iv_base * 1.20, 2) if iv_base > 0 else round(r2, 2)
    exit_iv = round(iv_base * 1.35, 2) if iv_base > 0 else round(r3, 2)

    if gate == "DATA_PENDING":
        horizon_short = "待核實"
        horizon_detail = "未取得可核實的財報及披露日期。"
        strategy_type = "只供研究"
        target_weight_rec = "暫停試算"
        steps = []
        invalidation = ""
    elif gate == "REJECTED_TRAP":
        horizon_short = "0 天（禁止建倉）"
        horizon_detail = "法證排雷閘門觸發硬性否決（M-Score / Z-Score / Sloan 異常），嚴禁任何抄底或趨勢追價。"
        strategy_type = "法證否決迴避 (FORENSIC VETO)"
        target_weight_rec = "0%"
        steps = [
            "【進場禁止】本標的未通過法證財務品質排雷，拒絕納入買入清單。",
            "【風險核對】法證指標觸發警示，須核對最新申報、報價及實際持倉。",
            "【核對範圍】警示只反映財報規則，未評估個人帳戶。",
        ]
        invalidation = "已處於失效狀態；必須連續 4 季自由現金流與應計比率全面修復才可重新審視。"
    elif quad == "PRIME_RESONANCE":
        horizon_short = "6–18 個月（核心主升浪）"
        horizon_detail = "同時符合「估值安全邊際」與「Stage 2 + VCP 突破」雙引擎共振。先以 4–12 週捕捉突破主升浪，只要守住 50SMA 且 Price/IV 未超 1.20x 可中長線複利抱牢。"
        strategy_type = "雙引擎共振突破策略 (PRIME RESONANCE)"
        target_weight_rec = "10% – 18%（最高優先核心倉）"
        steps = [
            f"【分批進場】突破買入區 ${bz_lo:.2f}–${bz_hi:.2f} 內分 2 批進場（放量破樞軸先建 50%，收盤站穩補齊 50%），切忌追高超過 +3%。",
            f"【硬性停損】初始停損嚴設於 ${stop_px:.2f}（距樞軸 -{stop_pct:.1f}%），盤中或收盤跌破無條件止損。",
            f"【保本與減碼】漲抵 1.5R（約 ${(entry_px + 1.5 * max(0.01, entry_px - stop_px)):.2f}）自動上移停損至保本線（Free-Roll）；漲抵 2.5R（約 ${(entry_px + 2.5 * max(0.01, entry_px - stop_px)):.2f}）逢強勢鎖利 50%。",
            f"【長線目標】剩餘 50% 倉位沿 21EMA / 50SMA 移動止盈，或待估值升抵 120% IV（${trim_iv:.2f}）減碼、135% IV（${exit_iv:.2f}）全清。",
        ]
        invalidation = f"跌破硬性停損 ${stop_px:.2f}、帶量跌破 50SMA，或 F-Score 跌破 4 分觸發基本面崩壞。"
    elif quad == "VALUE_BUY_ZONE" or action in ("STRONG_BUY", "ACTIONABLE_BUY"):
        horizon_short = "12–36 個月（價值均值回歸）"
        horizon_detail = f"現價對內在價值 IV_Base (${iv_base:.2f}) 具顯著安全邊際（P/IV = {p_iv:.2f}x），但短期技術面尚未完全完成 VCP 突破，適合以價值左側分批定投並給予 1–3 年修復期。"
        strategy_type = "實證價值折價布局 (VALUE ACCUMULATION)"
        target_weight_rec = "6% – 12%（左側價值核心倉）"
        steps = [
            f"【估值分批】於買入上限 ${buy_ceil:.2f} 以下分 3 批建倉（30% / 35% / 35%），若回測強力買入區 ${strong_buy:.2f} 可加重布局。",
            f"【風控底線】單股權重不超過 15%，每季檢視法證排雷（M-Score / Z-Score）與 F-Score ≥ 5 確保非價值陷阱。",
            f"【價值止盈】依 EXIT-02 紀律：股價修復至 120% IV（${trim_iv:.2f}）減碼 50%，達 135% IV（${exit_iv:.2f}）全數獲利了結。",
            "【時間停損】依 EXIT-03 紀律：若持有滿 36 個月仍未修復估值且基本面停滯，換倉至高期望值標的。",
        ]
        invalidation = "觸發 EXIT-01 法證紅燈、連續兩季自由現金流轉負，或護城河遭結構性破壞。"
    elif quad == "MOMENTUM_VCP_READY" or (st2 and vcp_pass):
        horizon_short = "3–12 週（動能波段突破）"
        horizon_detail = f"RS 強度 {rs_rank or '—'}、VCP 收縮評分 {vcp_score:.0f}/100，技術結構高度緊繃；惟估值折價幅度不如共振股，宜視為紀律波段交易，嚴守 7 階段移動止盈不戀戰。"
        strategy_type = "MM 超級績效動能波段 (VCP BREAKOUT)"
        target_weight_rec = "6% – 12%（波段進攻倉）"
        steps = [
            f"【突破買點】僅於放量突破樞軸 ${bz_lo:.2f}（買入上限 ${bz_hi:.2f}）時進場，量能需達 50 日均量 1.4 倍以上。",
            f"【緊湊停損】停損緊貼末段收縮低點下方 ${stop_px:.2f}（-{stop_pct:.1f}%），若開盤跳空跌破即時市價離場。",
            f"【波段兌現】+1.5R 移至保本，+2R（${r2:.2f}）至 +3R（${r3:.2f}）分批落袋，財報前 2 日若獲利緩衝 < 12% 主動降倉避開跳空。",
        ]
        invalidation = f"突破後 3 日內爆量下蹲（Squat）、跌破停損 ${stop_px:.2f}，或放量失守 21EMA / 50SMA。"
    else:
        horizon_short = "觀察等待（2–8 週追蹤）"
        horizon_detail = "目前價格尚未同時滿足估值安全邊際或 Stage 2 + VCP 緊湊突破條件，建議放入追蹤雷達等待回調至買入上限或築底收縮完成。"
        strategy_type = "追蹤觀察 · 等待買點觸發 (WATCHLIST)"
        target_weight_rec = "0% – 3%（試探觀察倉）"
        steps = [
            f"【價值觸發線】等待股價回調至買入上限 ${buy_ceil:.2f}（對應安全邊際折價）再啟動左側價值分批。",
            f"【動能觸發線】或等待均線多頭排列完成（Stage 2 全過）且出現 75D VCP 波動收縮後突破樞軸 ${bz_lo:.2f}。",
            "【風控提醒】在買點未成形前保留現金與 Portfolio Heat 風險額度，切勿提前消耗彈藥。",
        ]
        invalidation = "若基本面分數（F-Score）跌破 4 分或轉為法證否決，直接移出追蹤清單。"

    gk = gatekeep or {}
    approved_shares = int(gk.get("approved_shares", trade_plan.get("shares", 0)))
    raw_shares = int(gk.get("raw_shares", trade_plan.get("shares", 0)))
    blocked = gate in {"REJECTED_TRAP", "DATA_PENDING"}
    if blocked:
        approved_shares = 0
    alloc_usd = round(approved_shares * entry_px, 2)
    risk_usd = round(approved_shares * max(0.01, entry_px - stop_px), 2)

    return {
        "ticker": ticker,
        "business_overview": business,
        "moat": {
            "rating": moat_rating,
            "filings_url": f"https://www.sec.gov/edgar/browse/?CIK={evidence[0]}&owner=exclude" if evidence else None,
            "verification_question": evidence[1] if evidence else None,
            "label": moat_label_map[moat_rating],
            "sources": moat_sources,
            "roic_spread_pct": roic_spread_pct,
            "quant_verification": moat_quant_note,
        },
        "catalysts": catalysts,
        "risks": risks,
        "playbook": {
            "strategy_type": strategy_type,
            "holding_horizon": horizon_short,
            "holding_horizon_detail": horizon_detail,
            "recommended_weight_band": target_weight_rec,
            "entry_zone": None if blocked else f"${bz_lo:.2f} – ${bz_hi:.2f}",
            "stop_loss": None if blocked else stop_px,
            "stop_loss_pct": None if blocked else stop_pct,
            "targets": {} if blocked else {
                "r1_breakeven": r1,
                "r2_target": r2,
                "r3_target": r3,
                "valuation_trim_120": trim_iv,
                "valuation_exit_135": exit_iv,
            },
            "steps": steps,
            "invalidation": invalidation,
            "allocation": {
                "raw_shares": raw_shares,
                "approved_shares": approved_shares,
                "allocation_usd": alloc_usd,
                "risk_usd": risk_usd,
                "clamped_reasons": gk.get("clamp_reasons", []),
            },
        },
    }


def gate_public_reports(meta, stocks):
    """Apply final checks after archiving the model and replaying paper trades.

    Keep original model classifications for research screens. Suppress execution
    prose in the serialized report itself, including when read by an older UI.
    """
    audit = meta["full_market_audit"]
    day = meta["as_of_date"]
    regime = meta.get("risk_dashboard", {}).get("regime", {})
    signal = audit.get("market_signal") or {}
    side = signal.get("side")
    ready = (
        signal.get("day") == day and signal.get("rule") == "E"
        and (signal.get("close") or 0) > 0 and (signal.get("sma200") or 0) > 0
        and side in {"BULL", "BEAR"} and side == audit.get("market_side")
        and regime.get("signal") == signal and regime.get("market_side") == side
        and regime.get("natural_regime") == ("BULL_CONFIRMED" if side == "BULL" else "BEAR_DEFENSIVE")
        and audit.get("ranking_ready") is True and audit.get("entry_ready") is True
        and audit.get("session_confirmed") is True and audit.get("quote_reference_session") == day
        and not audit.get("intraday") and not audit.get("quote_recovery")
        and regime.get("new_entries_allowed") is True and regime.get("regime_verified") is True
        and (meta.get("scan_health") or {}).get("ready", True) is True
    )
    eligible_reports = 0
    for ticker, item in stocks.items():
        row = item["row"]
        action = row.get("research_action") or row.get("action") or ""
        if (ready and row.get("quote_date") == day and row.get("ticker") == ticker
                and (row.get("price") or 0) > (row.get("stop") or 0) > 0
                and (side != "BEAR" or row.get("defensive_ok") is True)
                and not row.get("execution_hold")
                and row.get("gate") in {"PASS", "SECTOR_ROUTED"}
                and all(row.get(k) is False for k in ("quote_hold", "financial_hold", "regime_hold", "trade_hold"))
                and not row.get("supplement") and ticker not in audit.get("fund_scores", {})
                and row.get("spread_verified") is True and row.get("cost_source") == "TIMED"
                and not action.startswith(("EXIT_", "TRIM_"))
                and not str(row.get("action")).startswith(("EXIT_", "TRIM_"))
                and (action in {"ACTIONABLE_BUY", "STRONG_BUY"}
                     or row.get("quad") in {"PRIME_RESONANCE", "MOMENTUM_VCP_READY", "VALUE_BUY_ZONE"})):
            eligible_reports += 1
            continue
        row["execution_hold"] = True
        row["research_action"] = action
        row["action"] = "HOLD_MONITOR"
        if row.get("quad") in {"PRIME_RESONANCE", "MOMENTUM_VCP_READY", "VALUE_BUY_ZONE"}:
            row.setdefault("research_quad", row["quad"])
            row["quad"] = "RESEARCH_ONLY"
        item["res"].update(st="只供研究", hh="暫停試算", hhd="未確認交易條件，請核對風險。",
                           wb="暫停試算", steps=[], inv="")
    return eligible_reports
