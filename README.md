# Better Energy Meter

[![CI](https://github.com/CSchlipp/ha-better-energy-meter/actions/workflows/ci.yml/badge.svg)](https://github.com/CSchlipp/ha-better-energy-meter/actions/workflows/ci.yml)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories)

One continuous energy and cost series for the Home Assistant Energy dashboard,
built from meter sensors and prices that change over time.

- The sensor that reads a meter can change any number of times (new reader,
  new meter, new integration). Old sensors can already be deleted, as long as
  their statistics are still in the database.
- The price can change independently: fixed value or price sensor, each from a
  point in time. Price changes in the past rebuild the cost history.
- Input statistics are **never modified**. The integration only reads them and
  writes its own external statistics (`better_energy_meter:<id>_energy`, `better_energy_meter:<id>_cost`).

## How it works

The configuration is a timeline:

| Sources (meter statistics)           | Prices                               |
|--------------------------------------|--------------------------------------|
| from start → `sensor.meter_old`      | from start → fixed 0.30              |
| 2026-12-04 00:00 → `sensor.ir_reader`| 2026-12-05 00:00 → `sensor.price` × 0.01 |
| 2026-12-06 00:00 → `sensor.meter_new`| 2026-12-06 12:00 → fixed 0.25        |

For every hour, the energy is the hourly change of the source that is active
at the start of that hour (from its long-term statistics). Only changes within
the hour are used, never absolute meter readings, so no offsets or start values
are needed and parallel sensors are never double counted. Units are converted
to kWh (for example Wh sources).

Cost per hour = energy of the hour × price of the hour:

- fixed price: the value
- price sensor: hourly mean of its statistics × factor; if missing, the mean of
  its 5-minute statistics, then the last known value of the same period, then
  the first later value, then the current state

The running hour is written from 5-minute statistics and updated every 5
minutes (1 minute after Home Assistant compiles them). The last 2 hours are
recalculated on every update. Any change of the timeline triggers a full
rebuild.

## Installation

1. HACS → ⋮ → *Custom repositories* → add
   `https://github.com/CSchlipp/ha-better-energy-meter`, type *Integration*.
2. Install *Better Energy Meter* and restart Home Assistant.
3. *Settings → Devices & services → Add integration → Better Energy Meter*.

Manual installation: copy `custom_components/better_energy_meter` into your
`config/custom_components` folder and restart Home Assistant.

## Setup

1. Add the integration: name, first meter statistic, first price.
   The integration checks your choice:
   - **Meter statistic:** must have a total (`state_class: total_increasing`,
     or `total` with `last_reset`) and an energy unit (Wh, kWh, MWh, …).
     Statistics of Better Energy Meter itself are refused. Home Assistant
     cannot filter this list, so the check happens when you save.
   - **Price sensor:** the list shows only sensors with a price per energy
     in your Home Assistant currency (for example `EUR/kWh`, `€/kWh`,
     `ct/kWh`, `EUR/MWh`). The sensor needs statistics
     (`state_class: measurement`). The factor to `<currency>/kWh` comes from
     the unit (`ct/kWh` → 0.01, `EUR/MWh` → 0.001). Set the factor yourself
     only for other units.
2. *Configure* the entry to add or remove meter sources and price periods.
   A switch takes effect at the start of the selected hour. The new sensor
   should already report values at that time.
3. Energy dashboard → Electricity grid → grid consumption:
   - consumption: statistic **`<name> energy`** (`better_energy_meter:…_energy`)
   - cost: *use an entity tracking the total costs* → **`<name> cost`**
     (`better_energy_meter:…_cost`)
4. Remove the old sensors from the Energy dashboard to avoid double counting.

## Entities

| Entity | Purpose |
|---|---|
| `sensor.<name>_energy_total` | Live total (last calculated total + growth of the active source). No `state_class`, for display and automations only. Attributes `active_source`, `hours_from_history`, `negative_hours`, `keep_history`. |
| `sensor.<name>_cost_total` | Total cost as of the last calculation. Attribute `hours_without_price`. |
| `sensor.<name>_price` | Price that applies right now. |
| `button.<name>_recalculate` | Full rebuild. |

Entity IDs follow the language of Home Assistant when the entry is created
(German: for example `sensor.<name>_energie_gesamt`).

Action `better_energy_meter.recalculate` (optional `config_entry_id`) does the same.
Its optional field `keep_history` overrides the setting below for one rebuild.

## Deleted input statistics (keep history)

Setting *Keep history when input statistics are missing* (Configure →
Settings), **on by default**:

- **On:** if a source or price sensor has no statistic for an hour (for
  example because you deleted the statistics of an old sensor), the value from
  the last calculation stays: the energy of that hour, and the price of that
  hour (cost ÷ energy). Statistics that exist always win.
- **Off:** a full rebuild uses only the statistics that exist now. Hours of
  deleted statistics are dropped.

The setting applies at the next full rebuild (*Recalculate*, or a change of
sources or prices). The kept values are the integration's own statistics, so
deleting the integration entry also deletes them. The attribute
`hours_from_history` of the energy sensor shows how many hours with
consumption came from kept values in the last full rebuild.

## Requirements and limits

- Source sensors need long-term statistics: `state_class: total_increasing`,
  or `total` with a `last_reset` that changes at each reset. Then meters with
  daily resets and new meters that start at 0 work, also mixed in one chain.
  With `total` without `last_reset`, Home Assistant counts a reset as negative
  consumption. The integration then logs a warning and counts these hours in
  the attribute `negative_hours`. Correct the statistic under *Developer tools
  → Statistics* and press *Recalculate*. Price sensors need `state_class: measurement` for past
  hours.
- Resolution is one hour. A switch in the middle of an hour belongs to the new
  source from the start of that hour.
- With 15-minute dynamic prices, the hourly mean price is used, not a
  consumption-weighted price.
- Deleting the integration entry deletes its own statistics (and only those).
- Minimum Home Assistant version: 2026.12.

## Development

```shell
uv venv --python 3.14 && source .venv/bin/activate
uv pip install -r requirements_test.txt -r requirements_lint.txt
ruff check . && ruff format --check .
pytest --cov
```

The tests run against the real Home Assistant recorder (SQLite). They seed
statistics for old and new meter sensors and price sensors, check energy and
cost totals, incremental updates, rebuilds after timeline changes, the options
flow, and that **all input statistics stay unchanged** (snapshot of every row
before and after).

### CI

Every push and pull request runs (`.github/workflows/ci.yml`):

| Job | What |
|---|---|
| Lint | `ruff check`, `ruff format --check` |
| Tests | pytest with coverage (minimum 85 %) on Home Assistant 2026.12.1, 2026.12.0 (minimum) and the latest release (official `pytest-homeassistant`) |
| Hassfest | Home Assistant integration validation |
| HACS | HACS repository validation |

CI also runs weekly, so a new Home Assistant release that breaks the
integration shows up in the *latest* test job.

### Release

Push an annotated tag. The tag message becomes the release notes:

```shell
git tag -a v0.2.0 -F release_notes.md
git push origin v0.2.0
```

The release workflow writes the version into `manifest.json`, builds
`better_energy_meter.zip`, creates the GitHub release and attaches the zip.
HACS installs this zip. A tag with `-` (for example `v0.2.0-beta.1`) gives a
prerelease; HACS shows it only with *Show beta versions*. A release created in
the GitHub UI also gets the zip attached.
