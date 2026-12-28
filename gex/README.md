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

## Metric definitions
- Option delta and gamma are Black–Scholes Greeks computed per underlying unit.
- DEX/GEX aggregate values must state their unit and OI convention. If OI is contracts, multiply by lot size once; if OI is already underlying quantity, do not multiply again.
- Delta Flip and Gamma Flip are separate zero-crossing levels on repriced aggregate exposure curves.
- Display positioning assumptions explicitly (e.g. call-positive/put-negative); do not label any assumption as confirmed dealer inventory.
- IV method, risk-free rate, dividend yield, expiry timestamp, and close-versus-settlement price choice must be recorded with each run.

## Initial validation sequence
1. Import a single dated NSE options bhavcopy and matching contract master.
2. Validate symbols, expiries, strikes, option types, OI units, and lot sizes.
3. Compute IV and Greeks with rejected rows reported.
4. Build price-grid DEX/GEX curves and detect all zero crossings.
5. Cross-check a small hand-calculated sample and test close/settlement sensitivity.
6. Only then connect the module to the main dashboard as a separate tab.

## Status
Scaffold only. No live or historical market result is claimed until validated source files are loaded.
