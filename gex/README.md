# Shivshakti Trader — GEX / Delta Flip (isolated module)

This directory is an isolated development module. It does not replace or modify the existing equity screener, its CSV pipeline, scanners, or current public page.

## Integration rule
- Develop and validate this module independently on branch `gex-module-dev`.
- Only after data validation and browser testing, expose it as a separate **GEX / Delta Flip** tab in the main dashboard.
- Keep all existing dashboard tabs and data paths unchanged.

## Data policy
- Use date-matched NSE F&O option bhavcopy and contract metadata; preserve source date and file provenance.
- Do not treat Yahoo Finance equity candles as an options-chain/OI source.
- Do not publish a computed result unless underlying price, expiry, strike, option type, OI units, lot size, option price, and time-to-expiry inputs pass validation.
- Store raw inputs separately from calculated output. Keep failed IV inversions visible in a quality report; never silently replace them with guessed IV.
- A result built from OI alone is a positioning scenario, not verified dealer positioning. NSE open interest does not identify which side dealers hold.

## Metric definitions and units
- Option delta and gamma are Black–Scholes Greeks computed per underlying unit.
- In the NSE UDiFF Bhavcopy used here, `OpnIntrst` is underlying shares/index units. Use it directly as quantity; do not multiply by lot size. For display only, estimated contract-equivalent OI is `OpnIntrst ÷ lot_size` (it can be fractional in some rows).
- DEX convention in the engine: `position_sign × delta × underlying_quantity × spot`; this is INR delta notional, not the P&L for a one-point move.
- GEX convention in the engine: `position_sign × gamma × underlying_quantity × spot² × 0.01`; this is currency gamma exposure for a 1% underlying move.
- `position_sign` must be explicitly +1 or -1 for every row/scenario. It is a modelling assumption, not a fact inferred from NSE OI.
- Delta Flip and Gamma Flip are separate zero-crossing levels on repriced aggregate exposure curves. Reprice each option across the spot grid; do not reuse the current-spot Greek at every grid point.
- Display positioning assumptions explicitly (e.g. call-positive/put-negative); do not label any assumption as confirmed dealer inventory.
- IV method, risk-free rate, dividend yield, expiry timestamp, and close-versus-settlement price choice must be recorded with each run.

## Automated checks
Run `node gex/test-engine.js` to check reference Black–Scholes values, DEX/GEX scaling, OI-unit equivalence, sign handling, and invalid-input rejection.

## Initial data validation sequence
1. Import a single dated NSE options bhavcopy and matching contract master.
2. Validate symbols, expiries, strikes, option types, OI units, and lot sizes.
3. Compute IV and Greeks with rejected rows reported.
4. Build price-grid DEX/GEX curves and detect all zero crossings.
5. Cross-check a small hand-calculated sample and test close/settlement sensitivity.
6. Only then connect the module to the main dashboard as a separate tab.

## Status
Isolated module implementation with automated CI, strict NSE EOD normalization, scenario exposure calculations, a separate dashboard page, and a descriptive 60-session historical level-touch study. The public screener has not been modified, and this module is not deployed or integrated into its navigation.


## Strict source normalizer (new)
- `parse_nse_eod.py` joins Bhavcopy to the same-day contract master by `FinInstrmId`.
- It joins the same-day NSE Clearing `Contract_Delta` file by symbol, expiry, strike and option type. Active-OI rows without a matching clearing delta are rejected.
- UDiFF `OpnIntrst` is treated as underlying quantity (shares/index units), not lots/contracts. Lot size is not multiplied into the exposure a second time. The 28-Dec-2026 sample has 11,986,763,158 total underlying OI units across active option contracts; estimated lot-equivalent OI is about 18.27 million.
- Bhavcopy's dated `XpryDt` is the calculation expiry authority and is independently checked against the NCL Contract Delta expiry. In the 28-Dec-2026 sample all 29,432 active-OI option contracts matched the NCL file.
- The sample Contract Master `XpryDt` decodes to a date exactly 10 years earlier than Bhavcopy for all 42,855 option rows. That field is therefore retained as an audit warning only, not used as the expiry authority. Symbol, instrument ID, option type, strike and lot size remain cross-checked.
- NCL `Delta Factor` is a clearing-corporation futures-equivalent/composite delta used in the FutEq OI framework. It is stored separately and used for gross delta-equivalent quantity (`OI × lot × abs(delta factor))); it does not reveal dealer long/short positioning, is not a net market DEX, and is not substituted for the Black–Scholes spot delta/gamma used in scenario curves.
- IV is inverted from settlement price (fallback to close only when settlement is unavailable), using a 6.0% RBI policy-repo proxy (effective 4-Dec-2026); this is a rate proxy, not a full term structure, and must be refreshed after RBI policy changes. Dividend yield uses a liquid same-symbol, same-expiry NSE futures-implied continuous net-carry proxy where quality gates pass: `q = r - ln(F/S)/T`. Futures must be at least 14 calendar days from expiry, have daily volume of at least 10 and OI above zero, imply q within -5% to +20%, and have an underlying spot match within 0.5%. If no reliable futures row exists, q falls back to zero. This is a net-carry proxy affected by funding and futures basis; it is not a declared cash dividend yield. Proxy/fallback counts and rejection reasons are reported. Expiry is valued at 15:30 IST; same-day expiry at EOD is excluded from IV inversion.
- The normalizer writes a dated JSON report with accepted rows and rejection reasons. An empty accepted set is a hard block on downstream GEX/DEX calculations.
- CI runs parser unit tests and preserves the normalization report beside raw NSE files. A diagnostic normalization failure is visible in the run/artifact and does not silently publish exposure values.

## Compact daily exposure output
- `calculate_exposure.py` reads only the validated normalized JSON and writes `latest-gex-summary.json`; the large raw/normalized rows stay in a short-retention Actions artifact.
- It aggregates all expiries by underlying and computes DEX/GEX over an 80%-120% spot grid, recalculating Black-Scholes Greeks at every grid point.
- Four explicit sign scenarios are emitted: long/long, long-call/short-put, short-call/long-put, and short/short. No scenario is labelled as actual dealer positioning.
- Delta Flip and Gamma Flip are reported as all interpolated zero crossings. A missing crossing is shown as no crossing in the tested grid, not as zero.
- Symbols with inconsistent underlying prices (>0.5% spread) or fewer than five accepted option rows are blocked from scenario output.
- The daily workflow commits only compact status and summary JSON to the selected branch. Raw Bhavcopy, Contract Master, Contract Delta and normalized option rows remain in the Actions artifact.


## Historical flip-level study and dashboard statistics
- `backtest_eod.py --sessions 60` builds a descriptive study from up to 60 NSE EOD sessions and measures whether a signal-day flip level is touched by the next session's high-low range, plus whether the next close is above or below the level.
- Symbol rankings retain one crossing per symbol/session/scenario/metric: the crossing nearest the signal-day spot is selected to prevent multiple zero-crossings from inflating observations. Samples below 30 observations are labelled low sample.
- The study is not a trading-strategy or options P&L backtest. It does not define entries/exits, select option contracts, model premiums, slippage, brokerage, taxes, or position sizing. Results are descriptive and do not establish predictive edge.
- The separate `gex/index.html` dashboard reads compact summary JSON and hides historical rankings when their final session does not match the latest EOD source date. It remains a standalone page until a separately reviewed navigation change adds a GEX tab to the existing screener.
