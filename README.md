# CourierFuel.nz

Static site that compares NZ courier fuel surcharges (VFF/VFR + RUC + temporary charge).

- `index.html` – the whole website. Loads `rates.json` when opened.
- `rates.json` – current rates and history. **Rewritten automatically** twice a day.
- `scripts/update_rates.py` – reads the carrier pages and updates `rates.json`.
- `.github/workflows/update-rates.yml` – the schedule (GitHub Actions).
- `tests/test_parsers.py` – checks the parsers against sample pages: `python tests/test_parsers.py`

## If a carrier page changes and a run fails
GitHub emails you. The site keeps showing the last confirmed rate (marked "Cached") for that carrier.
Open the failed run in the **Actions** tab to see which carrier, then fix its parser in
`scripts/update_rates.py` (or ask Claude to, pasting the error).

## Sources
- NZ Post: https://www.nzpost.co.nz/about-us/who-we-are/terms-of-business/variable-fuel-rates
- NZ Couriers: https://nzcouriers.co.nz/tools/surcharges/
- PostHaste / Castle Parcels: https://help.posthaste.co.nz/surcharges/#fuel-faq
- Aramex NZ: https://www.aramex.co.nz/tools/additional-fees-and-charges
