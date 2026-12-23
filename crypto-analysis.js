(() => {
  const API_BASES = ['https://data-api.binance.vision', 'https://api.binance.com'];
  const coinInput = document.querySelector('#coin');
  const interval = document.querySelector('#interval');
  const refresh = document.querySelector('#refresh');
  const notice = document.querySelector('#notice');
  const pairCount = document.querySelector('#pairCount');
  const datalist = document.querySelector('#coinOptions');
  const DEFAULT_SYMBOLS = ['BTCUSDT','ETHUSDT','BNBUSDT','SOLUSDT','XRPUSDT','DOGEUSDT','ADAUSDT','TRXUSDT','LINKUSDT','AVAXUSDT','LTCUSDT','DOTUSDT','BCHUSDT','UNIUSDT','ATOMUSDT'];
  const baseNames = new Map();
  let activeSymbols = new Set(DEFAULT_SYMBOLS);
  let busy = false;
  const dollar = value => { const n=Number(value); if(!Number.isFinite(n)) return '—'; const digits=n<0.01?6:n<1?4:2; return '$'+n.toLocaleString('en-US',{minimumFractionDigits:digits,maximumFractionDigits:digits}); };
  const compact = value => Number(value).toLocaleString('en-US',{notation:'compact',maximumFractionDigits:2});
  const safe = value => String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const nameFor = symbol => baseNames.get(symbol)||symbol.replace(/USDT$/,'');
  const setNotice = (text,error=false) => { notice.textContent=text; notice.className=error?'notice error':'notice'; };
  async function request(path) {
    let lastError;
    for (const base of API_BASES) {
      try {
        const response=await fetch(base+path,{cache:'no-store',headers:{Accept:'application/json'}});
        const data=await response.json();
        if(!response.ok)throw new Error(data.msg||('HTTP '+response.status));
        return {data,base};
      } catch(error) { lastError=error; }
    }
    throw new Error(lastError?.message||'Public crypto data could not be reached.');
  }
  function renderCoinOptions(symbols){
    datalist.innerHTML=symbols.map(symbol=>'<option value="'+safe(symbol)+'" label="'+safe(nameFor(symbol))+' / USDT"></option>').join('');
    pairCount.textContent=symbols.length.toLocaleString('en-IN')+' active USDT pairs';
  }
  async function loadUniverse(){
    try{
      const response=await request('/api/v3/exchangeInfo');
      const markets=(response.data.symbols||[]).filter(item=>item.quoteAsset==='USDT'&&item.status==='TRADING'&&item.isSpotTradingAllowed!==false&&/^[A-Z0-9]+USDT$/.test(item.symbol));
      markets.sort((a,b)=>a.baseAsset.localeCompare(b.baseAsset));
      activeSymbols=new Set(markets.map(item=>item.symbol));
      markets.forEach(item=>baseNames.set(item.symbol,item.baseAsset));
      renderCoinOptions([...activeSymbols]);
      return true;
    }catch(error){
      renderCoinOptions(DEFAULT_SYMBOLS);
      pairCount.textContent='Major pairs · full list unavailable';
      return false;
    }
  }
  const emaSeries=(values,period)=>{if(!values.length)return[];const k=2/(period+1);let e=values[0];return values.map((v,i)=>{if(i)e=v*k+e*(1-k);return e})};
  function rsi(values,period=14){
    if(values.length<period+1)return null;
    let gain=0,loss=0;
    for(let i=values.length-period;i<values.length;i++){const d=values[i]-values[i-1];if(d>0)gain+=d;else loss-=d}
    if(loss===0)return 100;
    const rs=(gain/period)/(loss/period);
    return 100-100/(1+rs);
  }
  const candleType=c=>{const range=c.high-c.low;if(range<=0)return'Invalid';const pct=Math.abs(c.close-c.open)/range*100;return pct<10?'Doji':c.close>c.open?'Bullish':c.close<c.open?'Bearish':'Doji'};
  function findZones(candles,side){
    const zones=[];
    for(let start=1;start<candles.length-1;start++){
      const previous=candles[start-1];
      if(previous.bodyPct<=50)continue;
      let end=start;
      while(end<candles.length&&candles[end].bodyPct<50)end++;
      const baseCount=end-start;
      if(baseCount<1||end>=candles.length)continue;
      const departure=candles[end];
      if(departure.bodyPct<=50){start=end;continue}
      const demand=departure.close>departure.open;
      if((side==='demand')!==demand)continue;
      if(demand?departure.close<=previous.close:departure.close>=previous.close)continue;
      const base=candles.slice(start,end),bodies=base.map(c=>[Math.min(c.open,c.close),Math.max(c.open,c.close)]);
      const proximal=side==='demand'?Math.max(...bodies.map(b=>b[1])):Math.min(...bodies.map(b=>b[0]));
      const distal=side==='demand'?Math.min(...base.map(c=>c.low)):Math.max(...base.map(c=>c.high));
      const low=Math.min(proximal,distal),high=Math.max(proximal,distal);
      let revisits=0,wasInside=false;
      for(const candle of candles.slice(end+1)){const inside=candle.low<=high&&candle.high>=low;if(inside&&!wasInside)revisits++;wasInside=inside}
      const next=candles[end+1],gap=side==='demand'?departure.low>base.at(-1).high:departure.high<base.at(-1).low;
      const secondExciting=Boolean(next&&next.bodyPct>50&&(side==='demand'?next.close>next.open:next.close<next.open));
      const strengthReason=gap?'gap':secondExciting?'twoCandles':'singleNoGap';
      const strengthScore=gap||secondExciting?2:1;
      const freshnessScore=revisits===0?3:revisits===1?1.5:0;
      const baseScore=baseCount<=3?2:baseCount<=5?1:0;
      const pattern=side==='demand'?(previous.close<previous.open?'DBR':'RBR'):(previous.close>previous.open?'RBD':'DBD');
      const overlappingPrior=zones.find(zone=>zone.high>=low&&zone.low<=high);
      const current=candles[candles.length-1].close;
      const edgeDistance=current>high?(current-high)/current*100:current<low?(low-current)/current*100:0;
      let state=current>=low&&current<=high?'In zone':current>high?'Above zone':'Below zone';
      if(state!=='In zone'&&edgeDistance<=2)state='Near zone';
      zones.push({side,low,high,proximal,distal,startDate:base[0].date,departureDate:departure.date,departureIndex:end,baseCount,revisits,freshnessScore,freshness:revisits===0?'Fresh':revisits===1?'Tested once':'Tested 2+ times',strengthReason,strengthScore,baseScore,score:freshnessScore+strengthScore+baseScore,pattern,authentic:!overlappingPrior,authenticityReason:overlappingPrior?'Overlaps earlier '+side+' zone from '+overlappingPrior.startDate:'No overlap with earlier same-side zone found',state});
      start=end;
    }
    return zones;
  }
  function candleInZone(candle,zone,field){return candle[field]>=zone.low&&candle[field]<=zone.high}
  function latestConfirmation(candles,zone){
    if(!zone||candles.length<2)return null;
    const first=candles.at(-2),second=candles.at(-1);
    if(first.close<zone.low||first.close>zone.high)return null;
    const exitsCorrectly=zone.side==='demand'?second.close>zone.high:second.close<zone.low;
    if(exitsCorrectly)return{type:'type3',date:second.date};
    if(candleInZone(second,zone,'open'))return{type:'type2',date:second.date};
    return null;
  }
  function trendFromPdf(candles){
    if(candles.length<57)return{label:'Insufficient 57 candles',slopePercent:null};
    const averageAt=end=>candles.slice(end-49,end+1).reduce((sum,c)=>sum+c.close,0)/50;
    const now=averageAt(candles.length-1),then=averageAt(candles.length-8);
    const slopePercent=(now-then)/candles.at(-1).close*100;
    const label=slopePercent>0.1?'Uptrend':slopePercent<-.1?'Downtrend':'Sideways';
    return{label,slopePercent};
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
    if(ratio<=1/3)return{label:'Low / very low'};
    if(ratio>=2/3)return{label:'High / very high'};
    return{label:'Equilibrium'};
  }
  function pdfTradeData(analysis,candles){
    const price=analysis.latest.close,demand=closestZone(analysis.demandZones,price),supply=closestZone(analysis.supplyZones,price);
    const trend=trendFromPdf(candles),location=curveLocation(price,demand,supply);
    let side=location.label.startsWith('Low')?'demand':location.label.startsWith('High')?'supply':trend.label==='Uptrend'?'demand':trend.label==='Downtrend'?'supply':null;
    if(!demand&&!supply)side=null;
    const zone=side==='demand'?demand:side==='supply'?supply:[analysis.demand,analysis.supply].filter(Boolean).sort((a,b)=>b.score-a.score)[0]||null;
    const confirmation=latestConfirmation(candles,zone);
    let entryType='No trade · trend/location not confirmed';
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
    const candles=input.map(c=>({...c})).sort((a,b)=>a.time-b.time);
    candles.forEach(c=>{c.bodyPct=(Math.abs(c.close-c.open)/(c.high-c.low||1))*100;c.type=candleType(c);c.date=new Date(c.time).toISOString().slice(0,19)});
    const latest=candles.at(-1),previous=candles.at(-2);
    const demandZones=findZones(candles,'demand'),supplyZones=findZones(candles,'supply');
    const analysis={candles,latest,change:previous?(latest.close-previous.close)/previous.close*100:null,demandZones,supplyZones,demand:demandZones.at(-1)||null,supply:supplyZones.at(-1)||null};
    analysis.pdfTrade=pdfTradeData(analysis,candles);
    return analysis;
  }
  function intervalLabel(value){
    const labels={'15m':'15 minute','30m':'30 minute','1h':'1 hour','2h':'2 hour','4h':'4 hour','1d':'Daily','1w':'Weekly','1M':'Monthly','Quarterly':'Quarterly','Half-Yearly':'Half-yearly','Yearly':'Yearly'};
    return labels[value]||value;
  }
  function periodKey(timeframe,time){
    const d=new Date(time),year=d.getUTCFullYear(),month=d.getUTCMonth();
    if(timeframe==='Quarterly')return year+'-Q'+(Math.floor(month/3)+1);
    if(timeframe==='Half-Yearly')return year+'-H'+(month<6?1:2);
    return String(year);
  }
  function resampleDaily(rows,timeframe){
    const groups=new Map();
    for(const row of rows){
      const key=periodKey(timeframe,row.time);
      if(!groups.has(key))groups.set(key,{time:row.time,open:row.open,high:row.high,low:row.low,close:row.close,volume:row.volume,date:key});
      else{const g=groups.get(key);g.high=Math.max(g.high,row.high);g.low=Math.min(g.low,row.low);g.close=row.close;g.volume+=row.volume}
    }
    return [...groups.values()].sort((a,b)=>a.time-b.time);
  }
  const klinePath=(symbol,int,limit=1000,endTime=null)=>'/api/v3/klines?symbol='+encodeURIComponent(symbol)+'&interval='+encodeURIComponent(int)+'&limit='+limit+(endTime===null?'':'&endTime='+endTime);
  async function dailyHistory(symbol){
    const pages=[];let endTime=null,base='https://data-api.binance.vision';
    for(let page=0;page<6;page++){
      setNotice('Loading daily history for '+symbol+' · page '+(page+1)+' of 6…');
      const result=await request(klinePath(symbol,'1d',1000,endTime));
      base=result.base;
      const rows=result.data;
      if(!Array.isArray(rows)||!rows.length)break;
      pages.unshift(rows);
      const firstTime=Number(rows[0][0]);
      if(rows.length<1000)break;
      endTime=firstTime-1;
    }
    const unique=new Map();
    for(const page of pages)for(const row of page)unique.set(Number(row[0]),row);
    return{rows:[...unique.values()].sort((a,b)=>Number(a[0])-Number(b[0])),base};
  }
  async function loadBars(symbol,timeframe){
    let result,rows;
    if(['Quarterly','Half-Yearly','Yearly'].includes(timeframe)){
      const history=await dailyHistory(symbol);
      rows=history.rows.map(r=>({time:Number(r[0]),open:Number(r[1]),high:Number(r[2]),low:Number(r[3]),close:Number(r[4]),volume:Number(r[5])})).filter(c=>[c.time,c.open,c.high,c.low,c.close,c.volume].every(Number.isFinite));
      return{rows:resampleDaily(rows,timeframe),base:history.base};
    }
    result=await request(klinePath(symbol,timeframe,1000));
    rows=(result.data||[]).map(r=>({time:Number(r[0]),open:Number(r[1]),high:Number(r[2]),low:Number(r[3]),close:Number(r[4]),volume:Number(r[5])})).filter(c=>[c.time,c.open,c.high,c.low,c.close,c.volume].every(Number.isFinite));
    return{rows,base:result.base};
  }
  function setZone(side,zone){
    const label=side==='demand'?'Demand':'Supply',state=document.querySelector('#'+side+'State'),range=document.querySelector('#'+side+'Range'),score=document.querySelector('#'+side+'Score');
    if(!zone){state.textContent='No fresh zone';state.className='amber';range.textContent='No untested '+label.toLowerCase()+' zone found on this timeframe.';score.textContent='Score 0/7 · no qualifying fresh zone';return}
    state.textContent=zone.state;
    state.className=zone.state==='In zone'?'green':zone.state==='Near zone'?(side==='demand'?'green':'red'):'amber';
    range.textContent=dollar(zone.low)+' – '+dollar(zone.high)+' · '+zone.pattern+' · '+zone.freshness;
    score.textContent='Score '+zone.score+'/7 · Freshness '+zone.freshnessScore+' · Strength '+zone.strengthScore+' · Base '+zone.baseScore+(zone.authentic?' · Authentic':' · Overlaps prior zone');
  }
  function drawChart(candles,ema20,demand,supply){
    const canvas=document.querySelector('#chart'),box=canvas.getBoundingClientRect(),dpr=window.devicePixelRatio||1;
    if(!box.width)return;
    canvas.width=Math.floor(box.width*dpr);canvas.height=Math.floor(box.height*dpr);
    const ctx=canvas.getContext('2d');ctx.setTransform(dpr,0,0,dpr,0,0);
    const width=box.width,height=box.height,pad={l:10,r:64,t:10,b:14},rows=candles.slice(-100),offset=candles.length-rows.length,ema=ema20.slice(offset);
    const values=rows.map(x=>x.close).concat(ema);
    for(const zone of [demand,supply])if(zone)values.push(zone.low,zone.high);
    let min=Math.min(...values),max=Math.max(...values);if(min===max){min*=.99;max*=1.01}
    const y=v=>pad.t+(max-v)/(max-min)*(height-pad.t-pad.b),x=i=>pad.l+i*((width-pad.l-pad.r)/Math.max(1,rows.length-1));
    ctx.clearRect(0,0,width,height);ctx.font='10px Segoe UI,Arial';ctx.strokeStyle='#25364c';ctx.fillStyle='#9aa9bb';
    for(let k=0;k<4;k++){const yy=pad.t+k*(height-pad.t-pad.b)/3;ctx.beginPath();ctx.moveTo(pad.l,yy);ctx.lineTo(width-pad.r,yy);ctx.stroke();ctx.fillText(dollar(max-(max-min)*k/3),width-pad.r+5,yy+3)}
    const zoneBand=(zone,color)=>{if(!zone)return;const y1=y(zone.high),y2=y(zone.low);ctx.fillStyle=color;ctx.fillRect(pad.l,y1,width-pad.l-pad.r,Math.max(2,y2-y1));ctx.setLineDash([5,4]);ctx.strokeStyle=color;ctx.beginPath();ctx.moveTo(pad.l,y((zone.low+zone.high)/2));ctx.lineTo(width-pad.r,y((zone.low+zone.high)/2));ctx.stroke();ctx.setLineDash([])};
    zoneBand(demand,'rgba(54,215,162,.16)');zoneBand(supply,'rgba(255,125,136,.16)');
    const line=(arr,color,w)=>{ctx.beginPath();ctx.lineWidth=w;ctx.strokeStyle=color;arr.forEach((v,i)=>{if(i===0)ctx.moveTo(x(i),y(v));else ctx.lineTo(x(i),y(v))});ctx.stroke()};
    line(rows.map(c=>c.close),'#78aefc',1.8);line(ema,'#f6c66f',1.5);
  }
  function render(data){
    const {symbol,ticker,analysis,source}=data,candles=analysis.candles,closed=candles,prices=closed.map(c=>c.close),ema20=emaSeries(prices,20),ema50=emaSeries(prices,50),last=analysis.latest,spot=Number(ticker.lastPrice),pdf=analysis.pdfTrade;
    const rsiValue=rsi(prices),lastBody=last.bodyPct,demand=pdf.demand,supply=pdf.supply,trend=pdf.trend.label;
    document.querySelector('#price').textContent=dollar(spot);
    const ch=Number(ticker.priceChangePercent),change=document.querySelector('#change');change.textContent=(ch>=0?'+':'')+ch.toFixed(2)+'%';change.className=ch>=0?'green':'red';
    const trendEl=document.querySelector('#trend');trendEl.textContent=trend;trendEl.className=trend==='Uptrend'?'green':trend==='Downtrend'?'red':'amber';
    const rsiEl=document.querySelector('#rsi');rsiEl.textContent=rsiValue===null?'Need more candles':rsiValue.toFixed(1);rsiEl.className=rsiValue===null?'amber':rsiValue>=70?'red':rsiValue<=30?'green':'';
    const ema20Value=ema20.at(-1),ema50Value=ema50.at(-1);
    document.querySelector('#ema20').textContent=dollar(ema20Value);
    document.querySelector('#ema50').textContent=dollar(ema50Value);
    const pos=document.querySelector('#emaPosition');pos.textContent=spot>=ema20Value?'Price above EMA 20':'Price below EMA 20';pos.className=spot>=ema20Value?'green':'red';
    document.querySelector('#lastCandle').textContent=last.type+' · '+new Date(last.time).toLocaleString('en-IN',{dateStyle:'medium',timeStyle:'short'});
    document.querySelector('#body').textContent=lastBody.toFixed(1)+'% of range';
    const avgVolume=closed.slice(-20).reduce((a,c)=>a+c.volume,0)/Math.max(1,Math.min(20,closed.length));
    const vol=document.querySelector('#volume');vol.textContent=last.volume>=avgVolume?'Above 20 bar average':'Below 20 bar average';vol.className=last.volume>=avgVolume?'green':'amber';
    const tradeScore=document.querySelector('#tradeScore');tradeScore.textContent=pdf.score+'/7';tradeScore.className=pdf.score>=5?'green':pdf.score>0?'amber':'';
    document.querySelector('#tradeRule').textContent=(pdf.side?pdf.side.toUpperCase()+' · ':'')+pdf.entryType;
    setZone('demand',demand);setZone('supply',supply);
    document.querySelector('#chartTitle').textContent=nameFor(symbol)+' · '+symbol+' · Close / EMA 20';
    document.querySelector('#chartSubtitle').textContent=intervalLabel(interval.value)+' · '+closed.length+' closed bars · same PDF zone rules';
    document.querySelector('#barCount').textContent=closed.length.toLocaleString('en-IN')+' candles';
    document.querySelector('#updated').textContent='Updated '+new Date().toLocaleTimeString('en-IN')+' · '+source.replace('https://','');
    const rows=closed.slice(-12).reverse().map(c=>'<tr><td>'+safe(new Date(c.time).toLocaleString('en-IN',{dateStyle:'short',timeStyle:'short'}))+'</td><td>'+dollar(c.open)+'</td><td>'+dollar(c.high)+'</td><td>'+dollar(c.low)+'</td><td>'+dollar(c.close)+'</td><td class="'+(c.close>=c.open?'bull':'bear')+'">'+c.type+'</td><td>'+c.bodyPct.toFixed(1)+'%</td><td>'+compact(c.volume)+'</td></tr>').join('');
    document.querySelector('#candleRows').innerHTML=rows||'<tr><td colspan="8">No candles for this pair.</td></tr>';
    drawChart(closed,ema20,demand,supply);
  }
  async function loadMarket(){
    if(busy)return;
    let symbol=coinInput.value.trim().toUpperCase().replace(/[\s/]/g,'');
    if(!symbol.endsWith('USDT'))symbol+='USDT';
    if(!/^[A-Z0-9]+USDT$/.test(symbol)||!activeSymbols.has(symbol)){setNotice('Coin is not in the active Binance USDT spot list. Pick a pair from the list.',true);return}
    coinInput.value=symbol;
    busy=true;refresh.disabled=true;refresh.textContent='Loading…';setNotice('Loading '+symbol+' · '+intervalLabel(interval.value)+' candles…');
    try{
      const [tickerResult,barsResult]=await Promise.all([request('/api/v3/ticker/24hr?symbol='+encodeURIComponent(symbol)),loadBars(symbol,interval.value)]);
      const candles=barsResult.rows.map(row=>({...row,date:new Date(row.time).toISOString().slice(0,19)})).filter(c=>[c.time,c.open,c.high,c.low,c.close,c.volume].every(Number.isFinite));
      if(candles.length<2)throw new Error('Not enough candle history for this pair and timeframe.');
      const analysis=analyzeCandles(candles);
      render({symbol,ticker:tickerResult.data,analysis,source:barsResult.base});
      setNotice('Loaded '+candles.length.toLocaleString('en-IN')+' candles. Same demand/supply and PDF trade-score rules as the equity screener; crypto has no sector bonus.');
    }catch(error){setNotice('Could not load crypto analysis: '+(error.message||'check connection and try again.'),true)}
    finally{busy=false;refresh.disabled=false;refresh.textContent='Refresh analysis'}
  }
  function normalizePair(){
    let symbol=coinInput.value.trim().toUpperCase().replace(/[\s/]/g,'');
    if(symbol&&!symbol.endsWith('USDT'))symbol+='USDT';
    coinInput.value=symbol;
  }
  async function start(){
    const available=await loadUniverse();
    if(!available)setNotice('Full coin list could not load; major pairs are available. '+(notice.textContent||''));
    await loadMarket();
  }
  coinInput.addEventListener('change',()=>{normalizePair();loadMarket()});
  coinInput.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();normalizePair();loadMarket()}});
  interval.addEventListener('change',loadMarket);
  refresh.addEventListener('click',loadMarket);
  let resizeTimer;window.addEventListener('resize',()=>{clearTimeout(resizeTimer);resizeTimer=setTimeout(()=>{const c=document.querySelector('#chart');if(c&&c.dataset.ready==='true')window.dispatchEvent(new Event('crypto-chart-resize'))},300)});
  window.addEventListener('crypto-chart-resize',()=>{});
  start();
})();