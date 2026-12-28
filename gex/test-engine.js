const assert = require("node:assert/strict");
const GEX = require("./gex-engine.js").ShivshaktiGex;

const call = GEX.greeks({spot:100,strike:100,rate:0.05,volatility:0.2,timeYears:1,type:"CE"});
const put = GEX.greeks({spot:100,strike:100,rate:0.05,volatility:0.2,timeYears:1,type:"PE"});
assert.ok(Math.abs(call.delta - 0.6368) < 0.001, "ATM call delta");
assert.ok(Math.abs(put.delta - (-0.3632)) < 0.001, "ATM put delta");
assert.ok(Math.abs(call.gamma - 0.01876) < 0.0001, "ATM gamma");
assert.ok(Math.abs(call.gamma - put.gamma) < 1e-12, "call and put gamma symmetry");

const dex = GEX.dexExposure({delta:0.5,oi:10,lotSize:50,spot:100,oiUnit:"contracts",positionSign:1});
assert.equal(dex,25000, "DEX contracts convention");
const gex = GEX.gexExposure({gamma:0.02,oi:10,lotSize:50,spot:100,oiUnit:"contracts",positionSign:1});
assert.equal(gex,1000, "GEX per 1% move convention");
const dexUnderlying = GEX.dexExposure({delta:0.5,oi:500,lotSize:1,spot:100,oiUnit:"underlying_quantity",positionSign:1});
assert.equal(dexUnderlying,dex, "equivalent underlying-quantity convention");
assert.equal(GEX.dexExposure({delta:0.5,oi:10,lotSize:50,spot:100,oiUnit:"contracts",positionSign:-1}),-dex);
assert.throws(()=>GEX.dexExposure({delta:0.5,oi:10,lotSize:50,spot:100,oiUnit:"contracts"}),/positionSign/);
assert.throws(()=>GEX.greeks({spot:100,strike:100,rate:0.05,volatility:0.2,timeYears:1,type:"XX"}),/type/);
const curve = GEX.scenarioCurves({
  spot:100,lowerPct:0.8,upperPct:1.2,steps:401,rate:0.05,dividendYield:0,
  positionSigns:{CE:1,PE:1},
  options:[
    {type:"CE",strike:100,volatility:0.2,timeYears:1,oi:10,lotSize:50,oiUnit:"contracts"},
    {type:"PE",strike:100,volatility:0.2,timeYears:1,oi:10,lotSize:50,oiUnit:"contracts"}
  ]
});
assert.equal(curve.points.length,401,"scenario grid points");
assert.equal(curve.deltaFlipLevels.length,1,"one DEX zero crossing");
assert.ok(Math.abs(curve.deltaFlipLevels[0]-100*Math.exp(-0.07))<0.1,"Delta Flip interpolates around theoretical zero");
assert.equal(curve.gammaFlipLevels.length,0,"long call+put gamma remains positive");
assert.throws(()=>GEX.scenarioCurves({options:[],spot:100,positionSigns:{CE:1,PE:-1}}),/non-empty/);
assert.throws(()=>GEX.scenarioCurves({options:[],spot:100}),/non-empty/);
console.log("GEX engine tests passed.");
