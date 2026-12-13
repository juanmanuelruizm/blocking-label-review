# blocking-label-review

**English** · [Español](README.es.md)

A small tool for checking, one 6-hour instant at a time, whether an objective rule for **atmospheric blocking** gets it right over the Euro-Atlantic sector. It shows ERA5 500 hPa geopotential height, the parts of the rule each grid point passes or fails, three external catalogues and 48-hour back-trajectories. You answer with one key per map, and a stratified random sample turns your answers into estimates of the rule's precision and recall.

**[Try the demo →](https://juanmanuelruizm.github.io/blocking-label-review/)** (the August 2003 heatwave, real ERA5 data and 3D back-trajectories, no install needed; your verdicts stay in your browser)

![The review app on 8 August 2003, 12 UTC](docs/img/demo_en.png)

*8 Aug 2003, 12 UTC. The rule flags a patch of the subtropical ridge near 30°N (magenta) and misses the block over the British Isles and France: the yellow dots there have a gradient reversal narrower than 15° of longitude. This is exactly the kind of case the tool is for.*

## Why

This is part of a follow-up to my physics thesis (TFG), which identified blocking from HYSPLIT back-trajectories by eye. The next step is to train a model on objective labels for 1986–2025. Before training on those labels, they need checking: an index that looks reasonable in a climatology can still mark the wrong thing in individual maps. The tool makes that check fast and leaves a record of every decision.

## The rule being reviewed

A point (λ₀, φ₀) of the thesis grid (2.5°, 30°W–30°E × 30–65°N) is blocked at time *t* if:

1. **Gradient reversal** (two-dimensional Tibaldi–Molteni index after Davini et al., 2012): GHGS > 0 and GHGN < −10 m per degree of latitude, with φ₀ ± 15°.
2. **Large scale**: the reversal spans at least 15° of longitude, including λ₀.
3. **Positive anomaly** of Z500 at the point, against a 1991–2020 daily climatology smoothed with a 31-day running mean.
4. **Persistence**: a large-scale reversal with positive anomaly stays within a 5° × 10° box around the point for at least 5 days (20 instants), filling gaps of up to 3 instants.

The code is in [`app/bloqueo_z500.py`](app/bloqueo_z500.py) and [`scripts/calcular_etiquetas.py`](scripts/calcular_etiquetas.py).

Labels v1 cover 1986–2025 every 6 hours: 58,440 instants. `calcular_etiquetas.py` reproduces them bit for bit from the ERA5 files.

## What you see

- **Map**: Z500 anomaly (colour), Z500 contours every 80 m, the area the rule flags (magenta) and the thesis domain (dashed box). Optional layers: **criteria** (where a reversal fails: too narrow, negative anomaly, or shorter than 5 days) and **trajectories** (48-hour 3D back-trajectories from 5500 m; dark magenta for those starting in the flagged area).
- **Timeline** (±10 days): blocked fraction of the domain, doubtful instants, your verdicts, and the episodes in the Missouri archive, the Grams et al. weather regimes and the literature. Click to jump.
- **Side panel**: what the rule says and why, your verdict, the catalogues on that date and your progress.

### Queues

| Queue | Contents |
|---|---|
| Blocked | instants where the rule flags blocking somewhere in the domain |
| Doubtful | the rule says no, but there are hints: a large-scale reversal shorter than 5 days, a reversal with negative anomaly, or a catalogue reports blocking |
| Catalogue ≠ rule | the rule and the catalogues (Missouri or Grams) disagree |
| Sample | 300 random instants, stratified (150 flagged, 90 doubtful, 60 others), fixed so you can resume it |
| Reviewed / All | what you have reviewed, and every instant |

### Verdicts and keys

`1` correct · `2` no blocking · `3` missed blocking · `4` wrong area · `5` unsure · `⇧1` accept a whole run of instants with the same label · `0` clear · `Z` undo · `N` note.
`→`/`←` next/previous in the queue · `⇧→`/`⇧←` ±1 day · `Enter` next unreviewed · `PgDn`/`PgUp` next/previous episode · `Space` play · `A I C T` layers · `B D K M R X` queues · `F` go to date · `L` language · `?` help.

In the Sample queue the panel shows precision (Wilson 95 % interval) and recall (stratum-weighted, bootstrap 95 % interval) of the rule, from your verdicts.

## Running it on your own machine

It needs Python 3.9 or later and a [Copernicus CDS](https://cds.climate.copernicus.eu) account with the ERA5 licence accepted.

```bash
pip install -r requirements.txt

# 1. ERA5 at 500 hPa, 1986–2025, about 4 GB in ~/era5_lagblock (one request at a time, as ECMWF asks;
#    with the CDS queue this takes days). Your CDS key goes in ~/.cdsapirc.
python scripts/descargar_era5_500hpa.py
# optional, for trajectories: ERA5 on 9 levels with vertical velocity, in ~/era5_lagblock/3d
python scripts/descargar_era5_3d.py

# 2. The labels (about 2 minutes): app/datos/etiquetas_v1.nc and the climatology for the map
python scripts/calcular_etiquetas.py --version v1

# 3. The app, at http://localhost:8765
python app/servidor.py
```

Verdicts are written as they happen to `~/era5_lagblock/revisiones/revisiones_<version>.csv` (one row per change; the last row for an instant wins). Each label version has its own file, so reviews of different rules never mix.

The demo in `docs/` is built from the same app with `python scripts/exportar_demo.py --desde 2003-07-20 --hasta 2003-08-25`, which stores the period's fields and labels as static files.

## Layout

```
app/          local server (standard library + numpy, pandas, xarray), web page, rule and trajectory code
scripts/      ERA5 download, label computation, demo export
docs/         the demo published with GitHub Pages
```

## Data and credits

- **ERA5**: Hersbach, H., et al. (2020). The ERA5 global reanalysis. *Q. J. R. Meteorol. Soc.* [doi:10.1002/qj.3803](https://doi.org/10.1002/qj.3803). The demo contains modified Copernicus Climate Change Service information (2026); neither the European Commission nor ECMWF is responsible for any use of it.
- **Blocking index**: Tibaldi, S. & Molteni, F. (1990), [doi:10.3402/tellusa.v42i3.11882](https://doi.org/10.3402/tellusa.v42i3.11882); Davini, P., et al. (2012), [doi:10.1175/JCLI-D-12-00032.1](https://doi.org/10.1175/JCLI-D-12-00032.1).
- **Missouri blocking archive** (University of Missouri, A. R. Lupo): events starting in the domain, with the block intensity of Wiedenmann et al. (2002), [doi:10.1175/1520-0442(2002)015<3459:TCOBAF>2.0.CO;2](https://doi.org/10.1175/1520-0442(2002)015%3C3459:TCOBAF%3E2.0.CO;2).
- **Weather regimes**: Grams, C. M., et al. (2017), [doi:10.1038/nclimate3338](https://doi.org/10.1038/nclimate3338); life cycles of the blocked regimes from the ERA5 dataset, version 1.1.
- **Coastlines**: [Natural Earth](https://www.naturalearthdata.com) 1:50m (public domain). **Plots**: [Plotly.js](https://github.com/plotly/plotly.js) (MIT).

## Licence

The code is under the [MIT licence](LICENSE). The data keep their own terms.
