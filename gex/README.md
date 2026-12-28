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
- Contract OI is converted to underlying quantity exactly once: `OI_contracts × lot_size`. If the source OI is already underlying quantity, do not multiply by lot size.
- DEX convention in the engine: `position_sign × delta × underlying_quantity × spot`; this is currency exposure for a 1-unit underlying move.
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
Scaffold plus unit-tested Greek/exposure functions. No live or historical market result is claimed until dated NSE source files are successfully downloaded, parsed, and validated.


## Strict source normalizer (new)
- `parse_nse_eod.py` joins Bhavcopy to the same-day contract master by `FinInstrmId`.
- It independently checks expiry, strike (master strike scale /100), option type, symbol and lot size before accepting any row.
- Bhavcopy's dated `XpryDt` is the calculation expiry authority. Contract-master `XpryDt` is interpreted as Unix seconds in IST and any discrepancy is attached as a visible row-level warning; it is never silently substituted. The current downloaded sample shows a 10-year timestamp discrepancy, so this is explicitly tracked while strike, lot, symbol, option type and instrument ID are cross-checked.
- IV is inverted from settlement price (fallback to close only when settlement is unavailable), with 6.5% risk-free rate and zero dividend yield explicitly recorded as provisional assumptions. Expiry is valued at 15:30 IST; same-day expiry at EOD is excluded from IV inversion.
- The normalizer writes a dated JSON report with accepted rows and rejection reasons. An empty accepted set is a hard block on downstream GEX/DEX calculations.
- CI runs parser unit tests and preserves the normalization report beside raw NSE files. A diagnostic normalization failure is visible in the run/artifact and does not silently publish exposure values.
