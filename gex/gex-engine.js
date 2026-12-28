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
  // DEX convention: currency exposure for a 1-unit underlying move.
  function dexExposure({delta,oi,lotSize,spot,oiUnit,positionSign}){
    if(!Number.isFinite(delta)||!Number.isFinite(spot)||spot<=0) throw new Error('Invalid delta or spot');
    return signedPosition(positionSign)*delta*underlyingQuantity({oi,lotSize,oiUnit})*spot;
  }
  // GEX convention: currency gamma exposure for a 1% underlying move.
  function gexExposure({gamma,oi,lotSize,spot,oiUnit,positionSign}){
    if(!Number.isFinite(gamma)||!Number.isFinite(spot)||spot<=0) throw new Error('Invalid gamma or spot');
    return signedPosition(positionSign)*gamma*underlyingQuantity({oi,lotSize,oiUnit})*spot*spot*0.01;
  }
  root.ShivshaktiGex={greeks,dexExposure,gexExposure,normalCdf,normalPdf,underlyingQuantity};
})(typeof window!=='undefined'?window:this);
