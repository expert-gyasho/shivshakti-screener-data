(() => {
  const METALS={XAUUSD:'Gold',XAGUSD:'Silver'};
  let metalSnapshot=null,metalPromise=null,metalLoadedAt=0;
  async function getMetals(){
    if(metalSnapshot&&Date.now()-metalLoadedAt<60000)return metalSnapshot;
    if(!metalPromise)metalPromise=fetch('./metals.json?ts='+Date.now(),{cache:'no-store'}).then(r=>{if(!r.ok)throw new Error('Metal data unavailable ('+r.status+').');return r.json()}).then(d=>{metalSnapshot=d;metalLoadedAt=Date.now();return d}).finally(()=>{metalPromise=null});
    return metalPromise;
  }
  const API_BASES=['https://data-api.binance.vision','https://api.binance.com'];
  const coinInput=document.querySelector('#coin'),interval=document.querySelector('#interval'),refresh=document.querySelector('#refresh');
  const notice=document.querySelector('#notice'),pairCount=document.querySelector('#pairCount'),datalist=document.querySelector('#coinOptions');
  const pairRows=document.querySelector('#pairRows'),pairSearch=document.querySelector('#pairSearch'),scoreFilter=document.querySelector('#scoreFilter'),sideFilter=document.querySelector('#sideFilter');
  const scanButton=document.querySelector('#scanAll'),scanStatus=document.querySelector('#scanStatus');
  const DEFAULT_SYMBOLS=['BTCUSDT','ETHUSDT','BNBUSDT','SOLUSDT','XRPUSDT','DOGEUSDT','ADAUSDT','TRXUSDT','LINKUSDT','AVAXUSDT','LTCUSDT','DOTUSDT','BCHUSDT','UNIUSDT','ATOMUSDT'];
  const baseNames=new Map(),pairs=new Map(),scanResults=new Map();
  let activeSymbols=new Set(DEFAULT_SYMBOLS),scanRunning=false,busy=false,lastChart=null;
  const dollar=value=>{const n=Number(value);if(!Number.isFinite(n))return'—';const digits=n<.01?6:n<1?4:2;return'$'+n.toLocaleString('en-US',{minimumFractionDigits:digits,maximumFractionDigits:digits})};
  const compact=value=>{const n=Number(value);return Number.isFinite(n)?n.toLocaleString('en-US',{notation:'compact',maximumFractionDigits:2}):'—'};
  const safe=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const nameFor=symbol=>METALS[symbol]||baseNames.get(symbol)||symbol.replace(/USDT$/,'');
  const setNotice=(text,error=false)=>{notice.textContent=text;notice.className=error?'notice error':'notice'};
  let retryAfter = 0;
  async function request(path){
    if(Date.now()<retryAfter)throw new Error('Market data is busy. Please retry shortly.');
    let lastError;
    for(const base of API_BASES){
      const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),8000);
      try{
        const response=await fetch(base+path,{cache:'no-store',signal:controller.signal});
        if(response.status===429||response.status===418){
          const seconds=Number(response.headers.get('Retry-After'))||30;
          retryAfter=Date.now()+Math.max(5,seconds)*1000;
          throw new Error('Market data is busy. Please retry in '+Math.max(5,seconds)+' seconds.');
        }
        if(!response.ok)throw new Error('HTTP '+response.status);
        return{data:await response.json(),base};
      }catch(error){lastError=error;if(Date.now()<retryAfter)break}
      finally{clearTimeout(timer)}
    }
    throw new Error(lastError?.name==='AbortError'?'Market data timed out. Try refresh.':lastError?.message||'Market data unavailable.');
  }
  function renderCoinOptions(symbols){
    datalist.innerHTML=symbols.map(symbol=>'<option value="'+safe(symbol)+'" label="'+safe(nameFor(symbol))+' / USDT"></option>').join('');
    pairCount.textContent=symbols.length.toLocaleString('en-IN')+' active USDT pairs';
  }
  const PAGE_SIZE=40;
  let pageIndex=0;
  function renderPairTable(){
    const query=pairSearch.value.trim().toUpperCase(),minimum=scoreFilter.value===''?null:Number(scoreFilter.value),side=sideFilter.value;
    let rows=[...pairs.values()].filter(pair=>!query||pair.symbol.includes(query)||nameFor(pair.symbol).toUpperCase().includes(query));
    rows=rows.filter(pair=>{
      const pdf=scanResults.get(pair.symbol)?.analysis?.pdfTrade;
      if(minimum!==null&&(!pdf||pdf.score<minimum))return false;
      if(side==='demand'&&!pdf?.demand)return false;
      if(side==='supply'&&!pdf?.supply)return false;
      if(side==='both'&&(!pdf?.demand||!pdf?.supply))return false;
      return true;
    });
    rows.sort((a,b)=>{
      const ar=scanResults.get(a.symbol)?.analysis?.pdfTrade,br=scanResults.get(b.symbol)?.analysis?.pdfTrade;
      return (br?.score??-1)-(ar?.score??-1)||Number(b.ticker?.quoteVolume||0)-Number(a.ticker?.quoteVolume||0)||a.symbol.localeCompare(b.symbol);
    });
    const pageCount=Math.max(1,Math.ceil(rows.length/PAGE_SIZE));
    pageIndex=Math.min(pageIndex,pageCount-1);
    const start=pageIndex*PAGE_SIZE,visible=rows.slice(start,start+PAGE_SIZE);
    pairRows.innerHTML=visible.map(pair=>{
      const pdf=scanResults.get(pair.symbol)?.analysis?.pdfTrade,demand=pdf?.demand,supply=pdf?.supply;
      const change=pair.ticker?.priceChangePercent==null?NaN:Number(pair.ticker.priceChangePercent);
      const zoneLabel=zone=>zone?zone.state+' · '+zone.score+'/7':pdf?'No fresh zone':'Scan to calculate';
      return '<tr><td><strong>'+safe(nameFor(pair.symbol))+'</strong><br><span class="muted">'+safe(pair.symbol)+'</span></td><td>'+dollar(pair.ticker?.lastPrice??NaN)+'</td><td class="'+(change>=0?'bull':'bear')+'">'+(Number.isFinite(change)?(change>=0?'+':'')+change.toFixed(2)+'%':'—')+'</td><td>'+compact(pair.ticker?.quoteVolume??NaN)+'</td><td>'+(pdf?pdf.score+'/7':'—')+'</td><td>'+safe(zoneLabel(demand))+'</td><td>'+safe(zoneLabel(supply))+'</td><td><button class="row-action" type="button" data-analyze="'+safe(pair.symbol)+'">Analyze</button></td></tr>';
    }).join('')||'<tr><td colspan="8">No pairs match these filters.</td></tr>';
    const count=document.querySelector('#pairVisible'),number=document.querySelector('#pageNumber'),prev=document.querySelector('#prevPage'),next=document.querySelector('#nextPage');
    if(count)count.textContent=(rows.length?start+1:0)+'–'+(start+visible.length)+' of '+rows.length+' pairs';
    if(number)number.textContent='Page '+(pageIndex+1)+' / '+pageCount;
    if(prev)prev.disabled=pageIndex===0;
    if(next)next.disabled=pageIndex>=pageCount-1;
  }
  async function loadUniverse(){
    for(const symbol of activeSymbols)if(!pairs.has(symbol))pairs.set(symbol,{symbol,ticker:null});
    renderCoinOptions([...activeSymbols]);renderPairTable();
    const tickerTask=request('/api/v3/ticker/24hr').then(result=>Array.isArray(result.data)?result.data:[]).catch(()=>[]);
    try{
      const exchange=await request('/api/v3/exchangeInfo');
      const markets=(exchange.data.symbols||[]).filter(item=>item.quoteAsset==='USDT'&&item.status==='TRADING'&&item.isSpotTradingAllowed!==false&&/^[A-Z0-9]+USDT$/.test(item.symbol));
      markets.sort((a,b)=>a.baseAsset.localeCompare(b.baseAsset));
      if(!markets.length)throw new Error('No active pairs returned.');
      activeSymbols=new Set(markets.map(item=>item.symbol));
      markets.forEach(item=>baseNames.set(item.symbol,item.baseAsset));
      for(const symbol of activeSymbols)if(!pairs.has(symbol))pairs.set(symbol,{symbol,ticker:null});
      for(const symbol of pairs.keys())if(!activeSymbols.has(symbol))pairs.delete(symbol);
      renderCoinOptions([...activeSymbols]);renderPairTable();
    }catch(error){pairCount.textContent='Major pairs · full list unavailable';return false}
    tickerTask.then(tickers=>{
      for(const ticker of tickers)if(pairs.has(ticker.symbol))pairs.get(ticker.symbol).ticker=ticker;
      renderPairTable();
    });
    return true;
  }
  const emaSeries=(values,period)=>{if(!values.length)return[];const k=2/(period+1);let value=values[0];return values.map((item,index)=>{if(index)value=item*k+value*(1-k);return value})};
  function rsi(values,period=14){
    if(values.length<period+1)return null;let gain=0,loss=0;
    for(let i=values.length-period;i<values.length;i++){const change=values[i]-values[i-1];if(change>0)gain+=change;else loss-=change}
    if(loss===0)return 100;const relative=(gain/period)/(loss/period);return 100-100/(1+relative);
  }
  const candleType=candle=>{const range=candle.high-candle.low;if(range<=0)return'Invalid';const body=Math.abs(candle.close-candle.open)/range*100;return body<10?'Doji':candle.close>candle.open?'Bullish':candle.close<candle.open?'Bearish':'Doji'};
  function findZones(candles,side){
    const zones=[];
    for(let start=1;start<candles.length-1;start++){
      const previous=candles[start-1];if(previous.bodyPct<=50)continue;
      let end=start;while(end<candles.length&&candles[end].bodyPct<50)end++;
      const baseCount=end-start;if(baseCount<1||end>=candles.length)continue;
      const departure=candles[end];if(departure.bodyPct<=50){start=end;continue}
      const isDemand=departure.close>departure.open;
      if((side==='demand')!==isDemand)continue;
      if(isDemand?departure.close<=previous.close:departure.close>=previous.close)continue;
      const base=candles.slice(start,end),bodies=base.map(item=>[Math.min(item.open,item.close),Math.max(item.open,item.close)]);
      const proximal=side==='demand'?Math.max(...bodies.map(body=>body[1])):Math.min(...bodies.map(body=>body[0]));
      const distal=side==='demand'?Math.min(...base.map(item=>item.low)):Math.max(...base.map(item=>item.high));
      const low=Math.min(proximal,distal),high=Math.max(proximal,distal);let revisits=0,wasInside=false;
      for(let j=end+1;j<candles.length;j++){const candle=candles[j],inside=candle.low<=high&&candle.high>=low;if(inside&&!wasInside&&++revisits>=2)break;wasInside=inside}
      const next=candles[end+1],gap=side==='demand'?departure.low>base.at(-1).high:departure.high<base.at(-1).low;
      const secondExciting=Boolean(next&&next.bodyPct>50&&(side==='demand'?next.close>next.open:next.close<next.open));
      const strengthReason=gap?'gap':secondExciting?'twoCandles':'singleNoGap',strengthScore=gap||secondExciting?2:1;
      const freshnessScore=revisits===0?3:revisits===1?1.5:0,baseScore=baseCount<=3?2:baseCount<=5?1:0;
      const pattern=side==='demand'?(previous.close<previous.open?'DBR':'RBR'):(previous.close>previous.open?'RBD':'DBD');
      const overlappingPrior=zones.find(zone=>zone.high>=low&&zone.low<=high),current=candles[candles.length-1].close;
      const edgeDistance=current>high?(current-high)/current*100:current<low?(low-current)/current*100:0;
      let state=current>=low&&current<=high?'In zone':current>high?'Above zone':'Below zone';if(state!=='In zone'&&edgeDistance<=2)state='Near zone';
      zones.push({side,low,high,proximal,distal,startDate:base[0].date,departureDate:departure.date,departureIndex:end,baseCount,revisits,freshnessScore,freshness:revisits===0?'Fresh':revisits===1?'Tested once':'Tested 2+ times',strengthReason,strengthScore,baseScore,score:freshnessScore+strengthScore+baseScore,pattern,authentic:!overlappingPrior,authenticityReason:overlappingPrior?'Overlaps earlier '+side+' zone from '+overlappingPrior.startDate:'No overlap with earlier same-side zone found',state});
      start=end;
    }
    return zones;
  }
  function candleInZone(candle,zone,field){return candle[field]>=zone.low&&candle[field]<=zone.high}
  function latestConfirmation(candles,zone){
    if(!zone||candles.length<2)return null;const first=candles.at(-2),second=candles.at(-1);
    if(first.close<zone.low||first.close>zone.high)return null;
    const exitCorrectly=zone.side==='demand'?second.close>zone.high:second.close<zone.low;
    if(exitCorrectly)return{type:'type3',date:second.date};
    if(candleInZone(second,zone,'open'))return{type:'type2',date:second.date};
    return null;
  }
  function trendFromPdf(candles){
    if(candles.length<57)return{label:'Insufficient 57 candles',slopePercent:null};
    const averageAt=end=>candles.slice(end-49,end+1).reduce((sum,candle)=>sum+candle.close,0)/50;
    const now=averageAt(candles.length-1),then=averageAt(candles.length-8),slopePercent=(now-then)/candles.at(-1).close*100;
    return{label:slopePercent>.1?'Uptrend':slopePercent<-.1?'Downtrend':'Sideways',slopePercent};
  }
  function closestZone(zones,price){
    return zones.filter(zone=>zone.revisits===0).sort((a,b)=>{
      const distance=zone=>price<zone.low?zone.low-price:price>zone.high?price-zone.high:0;
      return distance(a)-distance(b);
    })[0]||null;
  }
  function curveLocation(price,demand,supply){
    if(!demand||!supply)return{label:demand||supply?'Equilibrium (one fresh zone)':'Equilibrium (no fresh zones)'};
    if(supply.proximal<=demand.proximal)return{label:'Equilibrium (zone order unclear)'};
    const ratio=(price-demand.proximal)/(supply.proximal-demand.proximal);
    if(ratio<=1/3)return{label:'Low / very low'};if(ratio>=2/3)return{label:'High / very high'};return{label:'Equilibrium'};
  }
  function pdfTradeData(analysis,candles){
    const price=analysis.latest.close,demand=closestZone(analysis.demandZones,price),supply=closestZone(analysis.supplyZones,price);
    const trend=trendFromPdf(candles),location=curveLocation(price,demand,supply);
    let side=location.label.startsWith('Low')?'demand':location.label.startsWith('High')?'supply':trend.label==='Uptrend'?'demand':trend.label==='Downtrend'?'supply':null;
    if(!demand&&!supply)side=null;
    const zone=side==='demand'?demand:side==='supply'?supply:[analysis.demand,analysis.supply].filter(Boolean).sort((a,b)=>b.score-a.score)[0]||null;
    const confirmation=latestConfirmation(candles,zone);let entryType='No trade · trend/location not confirmed';
    if(zone){
      if(!zone.authentic)entryType='No trade · non-authentic zone';
      else if(zone.score<5)entryType='No trade · score below 5';
      else if(!side||!['Uptrend','Downtrend'].includes(trend.label))entryType='Ignore · trend sideways/insufficient';
      else if((side==='demand'&&trend.label!=='Uptrend')||(side==='supply'&&trend.label!=='Downtrend'))entryType='Ignore · trend conflicts';
      else if(zone.score===7)entryType='Type 1 · Set & Forget';
      else if(zone.score>=5&&confirmation?.type==='type2')entryType='Type 2 · close/open confirmed';
      else if(zone.score>=5&&confirmation?.type==='type3')entryType='Type 3 · exit confirmed';
      else entryType='Wait · Type 2/3 confirmation';
    }
    const entryLine=zone?.proximal??0,stopLine=zone?.distal??0,tradeSide=side||zone?.side;
    const risk=tradeSide==='supply'?stopLine-entryLine:entryLine-stopLine;
    const targetLine=risk>0?entryLine+(tradeSide==='supply'?-2:2)*risk:0;
    return{side,zone,demand,supply,location,trend,confirmation,entryType,entryLine,stopLine,targetLine,score:zone?.score??0};
  }
  function analyzeCandles(input){
    const candles=input.map(candle=>({...candle})).sort((a,b)=>a.time-b.time);
    candles.forEach(candle=>{candle.bodyPct=Math.abs(candle.close-candle.open)/(candle.high-candle.low||1)*100;candle.type=candleType(candle);candle.date=new Date(candle.time).toISOString().slice(0,19)});
    const latest=candles.at(-1),previous=candles.at(-2),demandZones=findZones(candles,'demand'),supplyZones=findZones(candles,'supply');
    const analysis={candles,latest,change:previous?(latest.close-previous.close)/previous.close*100:null,demandZones,supplyZones,demand:demandZones.at(-1)||null,supply:supplyZones.at(-1)||null};
    analysis.pdfTrade=pdfTradeData(analysis,candles);return analysis;
  }
  const timeframeLabels={'15m':'15 minute','30m':'30 minute','1h':'1 hour','2h':'2 hour','4h':'4 hour','1d':'Daily','1w':'Weekly','1M':'Monthly','Quarterly':'Quarterly','Half-Yearly':'Half-yearly','Yearly':'Yearly'};
  function periodKey(timeframe,time){
    const date=new Date(time),year=date.getUTCFullYear(),month=date.getUTCMonth();
    if(timeframe==='Quarterly')return year+'-Q'+(Math.floor(month/3)+1);
    if(timeframe==='Half-Yearly')return year+'-H'+(month<6?1:2);
    return String(year);
  }
  function resampleMonthly(rows,timeframe){
    const groups=new Map();
    for(const row of rows){
      const key=periodKey(timeframe,row.time);
      if(!groups.has(key))groups.set(key,{time:row.time,open:row.open,high:row.high,low:row.low,close:row.close,volume:row.volume,date:key});
      else{const group=groups.get(key);group.high=Math.max(group.high,row.high);group.low=Math.min(group.low,row.low);group.close=row.close;group.volume+=row.volume}
    }
    return[...groups.values()].sort((a,b)=>a.time-b.time);
  }
  const klinePath=(symbol,int,limit=1000)=>'/api/v3/klines?symbol='+encodeURIComponent(symbol)+'&interval='+encodeURIComponent(int)+'&limit='+limit;
  async function loadBars(symbol,timeframe){
    if(METALS[symbol]){
      const snapshot=await getMetals(),asset=snapshot.assets?.[symbol],bars=asset?.frames?.[timeframe];
      if(!bars?.length)throw new Error('No saved '+timeframe+' candles for '+METALS[symbol]+'.');
      const rows=bars.map(([time,open,high,low,close,volume])=>({time,open,high,low,close,volume}));
      const hourly=asset.frames['1h']||[],latest=hourly.at(-1)||asset.frames['1d']?.at(-1),prior=hourly.length>24?hourly.at(-25):null;
      const ticker={lastPrice:latest?.[4]??rows.at(-1).close,priceChangePercent:prior&&latest&&latest[0]-prior[0]===86400000?(latest[4]-prior[4])/prior[4]*100:null};
      return {rows,base:snapshot.source+' · snapshot '+snapshot.updatedAt,ticker};
    }
    const sourceInterval=['Quarterly','Half-Yearly','Yearly'].includes(timeframe)?'1M':timeframe;
    const result=await request(klinePath(symbol,sourceInterval,1000));
    let rows=(result.data||[]).map(row=>({time:Number(row[0]),open:Number(row[1]),high:Number(row[2]),low:Number(row[3]),close:Number(row[4]),volume:Number(row[5])})).filter(candle=>[candle.time,candle.open,candle.high,candle.low,candle.close,candle.volume].every(Number.isFinite));
    rows=rows.slice(0,-1);
    if(sourceInterval==='1M'&&sourceInterval!==timeframe){
      const currentPeriod=periodKey(timeframe,Date.now());
      rows=resampleMonthly(rows,timeframe).filter(candle=>periodKey(timeframe,candle.time)!==currentPeriod);
    }
    return{rows,base:result.base};
  }
  function setZone(side,zone){
    const label=side==='demand'?'Demand':'Supply',state=document.querySelector('#'+side+'State'),range=document.querySelector('#'+side+'Range'),score=document.querySelector('#'+side+'Score');
    if(!zone){state.textContent='No fresh zone';state.className='amber';range.textContent='No untested '+label.toLowerCase()+' zone found on this timeframe.';score.textContent='Score 0/7 · no qualifying fresh zone';return}
    state.textContent=zone.state;state.className=zone.state==='In zone'?'green':zone.state==='Near zone'?(side==='demand'?'green':'red'):'amber';
    range.textContent=dollar(zone.low)+' – '+dollar(zone.high)+' · '+zone.pattern+' · '+zone.freshness;
    score.textContent='Score '+zone.score+'/7 · Freshness '+zone.freshnessScore+' · Strength '+zone.strengthScore+' · Base '+zone.baseScore+(zone.authentic?' · Authentic':' · Overlaps prior zone');
  }
  function drawChart(candles,ema20,demand,supply){
    const canvas=document.querySelector('#chart'),box=canvas.getBoundingClientRect(),dpr=window.devicePixelRatio||1;if(!box.width)return;
    canvas.width=Math.floor(box.width*dpr);canvas.height=Math.floor(box.height*dpr);
    const ctx=canvas.getContext('2d');ctx.setTransform(dpr,0,0,dpr,0,0);
    const width=box.width,height=box.height,pad={l:10,r:64,t:10,b:14},rows=candles.slice(-100),offset=candles.length-rows.length,ema=ema20.slice(offset);
    const values=rows.map(candle=>candle.close).concat(ema);for(const zone of[demand,supply])if(zone)values.push(zone.low,zone.high);
    let min=Math.min(...values),max=Math.max(...values);if(min===max){min*=.99;max*=1.01}
    const y=value=>pad.t+(max-value)/(max-min)*(height-pad.t-pad.b),x=index=>pad.l+index*((width-pad.l-pad.r)/Math.max(1,rows.length-1));
    ctx.clearRect(0,0,width,height);ctx.font='10px Segoe UI,Arial';ctx.strokeStyle='#25364c';ctx.fillStyle='#9aa9bb';
    for(let index=0;index<4;index++){const yy=pad.t+index*(height-pad.t-pad.b)/3;ctx.beginPath();ctx.moveTo(pad.l,yy);ctx.lineTo(width-pad.r,yy);ctx.stroke();ctx.fillText(dollar(max-(max-min)*index/3),width-pad.r+5,yy+3)}
    const band=(zone,color)=>{if(!zone)return;const top=y(zone.high),bottom=y(zone.low);ctx.fillStyle=color;ctx.fillRect(pad.l,top,width-pad.l-pad.r,Math.max(2,bottom-top));ctx.setLineDash([5,4]);ctx.strokeStyle=color;ctx.beginPath();ctx.moveTo(pad.l,y((zone.low+zone.high)/2));ctx.lineTo(width-pad.r,y((zone.low+zone.high)/2));ctx.stroke();ctx.setLineDash([])};
    band(demand,'rgba(54,215,162,.16)');band(supply,'rgba(255,125,136,.16)');
    const line=(values,color,weight)=>{ctx.beginPath();ctx.lineWidth=weight;ctx.strokeStyle=color;values.forEach((value,index)=>index?ctx.lineTo(x(index),y(value)):ctx.moveTo(x(index),y(value)));ctx.stroke()};
    line(rows.map(candle=>candle.close),'#78aefc',1.8);line(ema,'#f6c66f',1.5);
    canvas.dataset.ready='true';
  }
  function render(data){
    const{symbol,ticker,analysis,source}=data,candles=analysis.candles,prices=candles.map(candle=>candle.close),ema20=emaSeries(prices,20),ema50=emaSeries(prices,50),last=analysis.latest,spot=Number(ticker.lastPrice),pdf=analysis.pdfTrade;
    const rsiValue=rsi(prices),demand=pdf.demand,supply=pdf.supply,trend=pdf.trend.label;
    document.querySelector('#price').textContent=dollar(spot);
    const changeValue=ticker.priceChangePercent==null?NaN:Number(ticker.priceChangePercent),change=document.querySelector('#change');change.textContent=Number.isFinite(changeValue)?(changeValue>=0?'+':'')+changeValue.toFixed(2)+'%':'—';change.className=Number.isFinite(changeValue)?(changeValue>=0?'green':'red'):'';
    const trendEl=document.querySelector('#trend');trendEl.textContent=trend;trendEl.className=trend==='Uptrend'?'green':trend==='Downtrend'?'red':'amber';
    const rsiEl=document.querySelector('#rsi');rsiEl.textContent=rsiValue===null?'Need more candles':rsiValue.toFixed(1);rsiEl.className=rsiValue===null?'amber':rsiValue>=70?'red':rsiValue<=30?'green':'';
    const ema20Value=ema20.at(-1),ema50Value=ema50.at(-1);
    document.querySelector('#ema20').textContent=dollar(ema20Value);document.querySelector('#ema50').textContent=dollar(ema50Value);
    const position=document.querySelector('#emaPosition');position.textContent=spot>=ema20Value?'Price above EMA 20':'Price below EMA 20';position.className=spot>=ema20Value?'green':'red';
    document.querySelector('#lastCandle').textContent=last.type+' · '+new Date(last.time).toLocaleString('en-IN',{dateStyle:'medium',timeStyle:'short'});
    document.querySelector('#body').textContent=last.bodyPct.toFixed(1)+'% of range';
    const avgVolume=candles.slice(-20).reduce((sum,candle)=>sum+candle.volume,0)/Math.max(1,Math.min(20,candles.length)),vol=document.querySelector('#volume');
    vol.textContent=last.volume>=avgVolume?'Above 20 bar average':'Below 20 bar average';vol.className=last.volume>=avgVolume?'green':'amber';
    const tradeScore=document.querySelector('#tradeScore');tradeScore.textContent=pdf.score+'/7';tradeScore.className=pdf.score>=5?'green':pdf.score>0?'amber':'';
    document.querySelector('#tradeRule').textContent=(pdf.side?pdf.side.toUpperCase()+' · ':'')+pdf.entryType;
    setZone('demand',demand);setZone('supply',supply);
    document.querySelector('#chartTitle').textContent=nameFor(symbol)+' · '+symbol+' · Close / EMA 20';
    document.querySelector('#chartSubtitle').textContent=timeframeLabels[interval.value]+' · '+candles.length+' closed bars · '+(METALS[symbol]?'USD/oz futures · last candle '+new Date(last.time).toLocaleString('en-IN'):'same Gyan zone rules');
    document.querySelector('#barCount').textContent=candles.length.toLocaleString('en-IN')+' candles';
    document.querySelector('#updated').textContent='Updated '+new Date().toLocaleTimeString('en-IN')+' · '+source.replace('https://','');
    const history=candles.slice(-12).reverse().map(candle=>'<tr><td>'+safe(new Date(candle.time).toLocaleString('en-IN',{dateStyle:'short',timeStyle:'short'}))+'</td><td>'+dollar(candle.open)+'</td><td>'+dollar(candle.high)+'</td><td>'+dollar(candle.low)+'</td><td>'+dollar(candle.close)+'</td><td class="'+(candle.close>=candle.open?'bull':'bear')+'">'+candle.type+'</td><td>'+candle.bodyPct.toFixed(1)+'%</td><td>'+compact(candle.volume)+'</td></tr>').join('');
    document.querySelector('#candleRows').innerHTML=history||'<tr><td colspan="8">No candles for this pair.</td></tr>';
    lastChart={candles,ema20,demand,supply};drawChart(candles,ema20,demand,supply);
  }
  let marketRequest=0;
  async function loadMarket(){
    let symbol=normalizeInstrument(coinInput.value);
    if(!METALS[symbol]&&(!/^[A-Z0-9]+USDT$/.test(symbol)||!activeSymbols.has(symbol))){setNotice('Choose a USDT pair, Gold or Silver.',true);return}
    const id=++marketRequest,timeframe=interval.value;
    coinInput.value=symbol;busy=true;refresh.disabled=true;refresh.textContent='Loading…';setNotice('Loading '+symbol+' · '+timeframeLabels[timeframe]+' candles…');
    try{
      const result=await loadBars(symbol,timeframe);
      if(id!==marketRequest)return;
      const analysis=analyzeCandles(result.rows);
      if(analysis.candles.length<2)throw new Error('Not enough candle history for this pair.');
      const cachedTicker=result.ticker||pairs.get(symbol)?.ticker;
      const ticker=cachedTicker||{lastPrice:analysis.latest.close,priceChangePercent:null};
      render({symbol,ticker,analysis,source:result.base});
      if(!METALS[symbol])scanResults.set(symbol,{symbol,ticker,analysis,timeframe,base:result.base});
      renderPairTable();
      setNotice(analysis.candles.length+' closed candles loaded · '+timeframeLabels[timeframe]+(METALS[symbol]?' · USD per troy ounce · delayed futures snapshot.':'.'));
      if(!METALS[symbol])request('/api/v3/ticker/24hr?symbol='+encodeURIComponent(symbol)).then(response=>{
        if(pairs.has(symbol))pairs.get(symbol).ticker=response.data;
        if(id===marketRequest){render({symbol,ticker:response.data,analysis,source:result.base});renderPairTable()}
      }).catch(()=>{});
    }catch(error){if(id===marketRequest)setNotice('Could not load market data: '+(error.message||'Try refresh.'),true)}
    finally{if(id===marketRequest){busy=false;refresh.disabled=false;refresh.textContent='Refresh analysis'}}
  }
  async function scanAll(){
    if(scanRunning||busy||!activeSymbols.size)return;
    scanRunning=true;scanButton.disabled=true;interval.disabled=true;scoreFilter.value='';sideFilter.value='';
    scanResults.clear();renderPairTable();
    const symbols=[...activeSymbols],timeframe=interval.value,limit=symbols.length,workers=3;
    let nextIndex=0,done=0,failed=0;
    scanStatus.textContent='Scanning 0 / '+limit.toLocaleString('en-IN')+' pairs…';
    scanButton.textContent='Scanning 0 / '+limit.toLocaleString('en-IN')+'…';
    async function worker(){
      while(true){
        const index=nextIndex++;if(index>=limit)return;
        const symbol=symbols[index];
        try{
          const result=await loadBars(symbol,timeframe),analysis=analyzeCandles(result.rows),ticker=pairs.get(symbol)?.ticker;
          if(analysis.candles.length>1)scanResults.set(symbol,{symbol,ticker,analysis:{pdfTrade:analysis.pdfTrade},timeframe,base:result.base});
          else failed++;
        }catch{failed++}
        done++;
        if(done%20===0||done===limit){
          scanStatus.textContent='Scanning '+done.toLocaleString('en-IN')+' / '+limit.toLocaleString('en-IN')+' · '+scanResults.size.toLocaleString('en-IN')+' analysed';
          scanButton.textContent='Scanning '+done.toLocaleString('en-IN')+' / '+limit.toLocaleString('en-IN')+'…';
          renderPairTable();
          await new Promise(resolve=>setTimeout(resolve,0));
        }
      }
    }
    try{
      await Promise.all(Array.from({length:Math.min(workers,limit)},()=>worker()));
      renderPairTable();
      scanStatus.textContent='Scan complete · '+scanResults.size.toLocaleString('en-IN')+' analysed · '+failed.toLocaleString('en-IN')+' unavailable · '+timeframeLabels[timeframe];
      scanButton.textContent='Scan All Coins Again';
    }finally{scanRunning=false;scanButton.disabled=false;interval.disabled=false}
  }
  async function start(){
    loadUniverse().then(loaded=>{if(!loaded)pairCount.textContent='Major pairs · full list unavailable'});
    await loadMarket();
  }
  function normalizeInstrument(value){
    const raw=String(value||'').trim().toUpperCase().replace(/[\s/]/g,'');
    if(['GOLD','XAU','XAUUSD'].includes(raw))return 'XAUUSD';
    if(['SILVER','XAG','XAGUSD'].includes(raw))return 'XAGUSD';
    return raw&&!raw.endsWith('USDT')?raw+'USDT':raw;
  }
  document.querySelectorAll('[data-metal]').forEach(button=>button.addEventListener('click',()=>{coinInput.value=button.dataset.metal;loadMarket()}));
  coinInput.addEventListener('change',()=>{coinInput.value=normalizeInstrument(coinInput.value);loadMarket()});
  coinInput.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();coinInput.dispatchEvent(new Event('change'))}});
  interval.addEventListener('change',()=>{scanResults.clear();renderPairTable();scanStatus.textContent='Timeframe changed · scan again for all pairs';loadMarket()});
  refresh.addEventListener('click',loadMarket);scanButton.addEventListener('click',scanAll);
  pairSearch.addEventListener('input',()=>{pageIndex=0;renderPairTable()});scoreFilter.addEventListener('change',()=>{pageIndex=0;renderPairTable()});sideFilter.addEventListener('change',()=>{pageIndex=0;renderPairTable()});
  document.querySelector('#prevPage')?.addEventListener('click',()=>{pageIndex=Math.max(0,pageIndex-1);renderPairTable()});
  document.querySelector('#nextPage')?.addEventListener('click',()=>{pageIndex++;renderPairTable()});
  pairRows.addEventListener('click',event=>{const button=event.target.closest('[data-analyze]');if(!button)return;coinInput.value=button.dataset.analyze;loadMarket();window.scrollTo({top:0,behavior:'smooth'})});
  let resizeTimer;window.addEventListener('resize',()=>{clearTimeout(resizeTimer);resizeTimer=setTimeout(()=>{if(lastChart)drawChart(lastChart.candles,lastChart.ema20,lastChart.demand,lastChart.supply)},250)});
  start();
  setInterval(()=>{if(document.visibilityState==='visible'&&!busy&&!scanRunning)loadMarket()},90000);
})();