# Monthly solar-panel astronomy

This is an exploratory measurement of whether rooftop photovoltaic power readings contain a moonlight signal, and an updated *Paint the Sky* visualization. The public website is https://solar-panel-astronomy.symmachus.org/.

The pipeline keeps individual generation/weather readings on the owner's private machines. The site publishes angle-bin aggregates (minimum sample sizes), counts, confidence intervals, and figures. It never includes consumption, raw timeseries or precise location. The pre-existing historical snapshot and notebook are preserved unmodified. The old Merah weather job and public fine/coarse PNGs are not replaced or retired.

## Monthly generation

On Raksasa use the canonical clean main checkout, install dependencies once:

```sh
uv venv .venv
uv pip install --python .venv/bin/python -r requirements-monthly-tested.txt
./monthly.sh
```

Uses pre-existing SSH access to Merah, its local database connection config from the weather checkout, and the existing scoped monthly Cloudflare publisher token on Raksasa (Workers Scripts Write for the existing account; Zone Read limited to Symmachus; no global key required for updates). Initial domain attach uses the existing administrator credential. Never copy these credentials into the repository. Data cache defaults to the user's private local data directory (permissions 0700; files 0600). An initial full export of the **materialized** 5-minute view plus weather is required; subsequent runs fetch overlapping tails only, including live raw production after the last materialized refresh. Export uses read-only transactions, UTC timestamps, bounded parameterized queries, gzip transfer, atomic file replacement, timeouts and private caches. It does not refresh views, alter the database, rerun the meteorological ingest, or contact a weather API. Data is not invented where samples are missing. The scheduled task uses the same workflow that builds the initial site. It preserves a private time-stamped aggregate JSON after every verified release (no duplicate raw history or R2 storage).

The site is a static-only Cloudflare Worker on its own custom domain. No origin/database runtime, R2 storage, Workers KV/D1 or paid service is needed; there is a strict allowlist of six files and the bundle has a conservative size limit. The first attach requires explicit `--attach-domain` and refuses an existing DNS record or a different worker. Later deploys refuse an unexpected domain. After upload the script checks byte identity of every public asset using public Cloudflare DoH (via curl with normal TLS validation) plus denial of private-looking paths and non-GET/HEAD methods. Worker versions remain available for rollback; the previous original Paint the Sky origin is untouched.

An initial deployment can be made with:

```sh
.venv/bin/python refresh_data.py --cache "$HOME/.local/share/solar-panel-astronomy"
.venv/bin/python monthly_analysis.py --cache "$HOME/.local/share/solar-panel-astronomy" --output site-output
.venv/bin/python publish_monthly.py --output site-output --attach-domain
```

## Methodology

- The materialized view averages generation in nearest 5-minute intervals; raw recent observations use the same rounding. For the live tail, the first/last partially sampled boundary bins are excluded. Duplicate timestamps in the overlap are resolved in favor of complete raw bins; incomplete coverage is reported, not interpolated.
- Weather is averaged per UTC hour and nearest-hour-midpoint matched within an hour. Missing weather is retained for model variants without weather covariates.
- Historical tables for astronomical positions are stale (moon through January 2024, sun through November 2026 at revival); sun and moon angles are recomputed from UTC timestamps with PyEphem, pressure zero and the pre-existing approximate suburb reference. No exact installation coordinates are used. Night IDs use Sydney civil time grouped noon-to-noon.
- Daytime maps use median and p90 in angle bins (5° bearing × 2° elevation, min 10 observations). The median/p90 map compares typical to upper-envelope generation, not measured shading or clear-sky irradiance.
- Moon maps use only above-horizon moon observations and compare sun below 0° versus below −18°, with 10° × 5° bins, min 20 observations. Each plot's color scale clips at its own 5th–95th median-bin percentiles, to make patterns visible; the scales are not directly interchangeable.
- Full/new Moon comparisons group individual night means by mean illuminated fraction ≥90% or ≤10%. Each night contributes once; six readings required. The bootstrap independently resamples each phase group of nights. A second contrast pairs full/new group means within each calendar month, weights months equally and uses a t interval across matched months. This descriptive comparison cannot isolate moonlight against weather, twilight, thermal drift, season or changing equipment.
- Primary dark-midnight check uses sun below −18° and within two civil hours of midnight; paired differences require at least 3 readings above and below moon horizon within a night. Report equal-weight night differences and t interval. OLS within-night fixed effects use linear/quadratic time from civil midnight and sun altitude; additional models include matched cloud and temperature. The moon proxy is illuminated fraction × positive sine lunar altitude. Sandwich uncertainty is clustered by night. The model controls for night-specific additive baseline, not time-varying offsets or long-range dependence across nights.
- A nonzero exploratory estimate is not a detection; calibration, independent sensor and replication would be necessary.
