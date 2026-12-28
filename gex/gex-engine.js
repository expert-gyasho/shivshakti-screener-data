/* Shivshakti Trader GEX engine — isolated development module.
 * Exposure outputs are model estimates, never confirmed dealer inventory.
 * OI unit and position-side assumptions are mandatory and explicit.
 */
(function(root){
  "use strict";
  function normalPdf(x){return Math.exp(-0.5*x*x)/Math.sqrt(2*Math.PI);}
  function normalCdf(x){
    const sign=x<0?-1:1, z=Math.abs(x)/Math.sqrt(2);
    const t=1/(1+0.3275911*z);
    const erf=1-(((((1.061405429*t-1.453152027)*t)+1.421413741)*t-0.284496736)*t+0.254829592)*t*Math.exp(-z*z);
    return 0.5*(1+sign*erf);
  }
  function greeks({spot,strike,rate,volatility,timeYears,type,dividendYield=0}){
    for(const [k,v] of Object.entries({spot,strike,rate,volatility,timeYears,dividendYield}))
      if(!Number.isFinite(v)) throw new Error('Invalid '+k);
    if(spot<=0||strike<=0||volatility<=0||timeYears<=0) throw new Error('spot, strike, volatility and timeYears must be positive');
    const optionType=String(type).toUpperCase();
    if(optionType!=='CE'&&optionType!=='PE') throw new Error('type must be CE or PE');
    const rootT=Math.sqrt(timeYears);
    const d1=(Math.log(spot/strike)+(rate-dividendYield+0.5*volatility*volatility)*timeYears)/(volatility*rootT);
    const d2=d1-volatility*rootT;
    const discount=Math.exp(-dividendYield*timeYears);
    const callDelta=discount*normalCdf(d1);
    const delta=optionType==='CE'?callDelta:discount*(normalCdf(d1)-1);
    const gamma=discount*normalPdf(d1)/(spot*volatility*rootT);
    return {delta,gamma,d1,d2};
  }
  function underlyingQuantity({oi,lotSize,oiUnit}){
    if(!Number.isFinite(oi)||!Number.isFinite(lotSize)) throw new Error('Non-numeric OI or lot size');
    if(oi<0||lotSize<=0) throw new Error('Invalid OI or lot size');
    if(oiUnit==='contracts') return oi*lotSize;
    if(oiUnit==='underlying_quantity') return oi;
    throw new Error('oiUnit must be contracts or underlying_quantity');
  }
  function signedPosition(positionSign){
    if(positionSign!==1&&positionSign!==-1) throw new Error('positionSign must be +1 or -1; state the positioning scenario');
    return positionSign;
  }
  // DEX convention: currency delta notional (spot × delta × underlying quantity).
  function dexExposure({delta,oi,lotSize,spot,oiUnit,positionSign}){
    if(!Number.isFinite(delta)||!Number.isFinite(spot)||spot<=0) throw new Error('Invalid delta or spot');
    return signedPosition(positionSign)*delta*underlyingQuantity({oi,lotSize,oiUnit})*spot;
  }
  // GEX convention: currency gamma exposure for a 1% underlying move.
  function gexExposure({gamma,oi,lotSize,spot,oiUnit,positionSign}){
    if(!Number.isFinite(gamma)||!Number.isFinite(spot)||spot<=0) throw new Error('Invalid gamma or spot');
    return signedPosition(positionSign)*gamma*underlyingQuantity({oi,lotSize,oiUnit})*spot*spot*0.01;
  }
  function zeroCrossings(points,key){
    const levels=[];
    for(let i=1;i<points.length;i++){
      const a=points[i-1], b=points[i], ya=a[key], yb=b[key];
      if(ya===0) levels.push(a.price);
      else if(ya*yb<0) levels.push(a.price+(0-ya)*(b.price-a.price)/(yb-ya));
    }
    if(points.length&&points[points.length-1][key]===0) levels.push(points[points.length-1].price);
    return levels.filter((x,i)=>i===0||Math.abs(x-levels[i-1])>1e-8);
  }
  // Reprice each option over a hypothetical spot grid; IV and time-to-expiry are held constant.
  // positionSigns must be explicitly supplied for CE and PE; they are scenario assumptions.
  function scenarioCurves({options,spot,lowerPct=0.8,upperPct=1.2,steps=81,rate,dividendYield=0,positionSigns}){
    if(!Array.isArray(options)||options.length===0) throw new Error('options must be a non-empty array');
    if(!Number.isFinite(spot)||spot<=0) throw new Error('spot must be positive');
    if(!Number.isFinite(lowerPct)||!Number.isFinite(upperPct)||lowerPct<=0||upperPct<=lowerPct) throw new Error('invalid spot grid bounds');
    if(!Number.isInteger(steps)||steps<3||steps>2001) throw new Error('steps must be an integer from 3 to 2001');
    if(!positionSigns||typeof positionSigns!=='object') throw new Error('positionSigns scenario is required');
    signedPosition(positionSigns.CE); signedPosition(positionSigns.PE);
    const prepared=options.map(o=>{
      const type=String(o.type||o.option_type||'').toUpperCase();
      if(type!=='CE'&&type!=='PE') throw new Error('option type must be CE or PE');
      const sign=signedPosition(positionSigns[type]);
      if(!Number.isFinite(o.strike)||o.strike<=0||!Number.isFinite(o.volatility)||o.volatility<=0||
         !Number.isFinite(o.timeYears)||o.timeYears<=0) throw new Error('invalid option strike, volatility or timeYears');
      const quantity=underlyingQuantity({oi:o.oi,lotSize:o.lotSize,oiUnit:o.oiUnit});
      return {type,sign,strike:o.strike,volatility:o.volatility,timeYears:o.timeYears,quantity};
    });
    const points=[];
    for(let i=0;i<steps;i++){
      const hypotheticalSpot=spot*(lowerPct+(upperPct-lowerPct)*i/(steps-1));
      let dex=0,gex=0;
      for(const o of prepared){
        const g=greeks({spot:hypotheticalSpot,strike:o.strike,rate,volatility:o.volatility,timeYears:o.timeYears,type:o.type,dividendYield});
        dex+=o.sign*g.delta*o.quantity*hypotheticalSpot;
        gex+=o.sign*g.gamma*o.quantity*hypotheticalSpot*hypotheticalSpot*0.01;
      }
      points.push({price:hypotheticalSpot,dex,gex});
    }
    return {points,deltaFlipLevels:zeroCrossings(points,'dex'),gammaFlipLevels:zeroCrossings(points,'gex'),
      assumptions:{positionSigns:{CE:positionSigns.CE,PE:positionSigns.PE},volatility:'held constant across spot grid',
        timeToExpiry:'held constant across spot grid',oiUnit:'explicit per option row',
        dexUnit:'currency exposure per 1-unit underlying move',gexUnit:'currency gamma exposure per 1% underlying move'}};
  }
  root.ShivshaktiGex={greeks,dexExposure,gexExposure,scenarioCurves,normalCdf,normalPdf,underlyingQuantity};
})(typeof window!=='undefined'?window:this);
