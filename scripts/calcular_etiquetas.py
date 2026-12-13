"""Calcula las etiquetas de bloqueo (la regla) sobre el Z500 de ERA5 y la climatología que usa la app.

Uso:
    python scripts/calcular_etiquetas.py --datos ~/era5_lagblock --version v1

Lee ``era5_500hPa_AAAA.nc`` (z a 500 hPa, cada 6 h, a 1°, 15–80°N × 100°O–60°E) de cada año y escribe en
``app/datos/``:

* ``etiquetas_<versión>.nc``: por instante y punto de la malla de 2,5° del TFG (30–65°N × 30°O–30°E), la
  máscara de bloqueo y los campos intermedios (inversión, gran escala, anomalía en m, duración en instantes);
* ``climatologia_z500_<versión>.nc``: climatología diaria de Z500 a 1° (para dibujar la anomalía en el mapa).

La regla está en ``app/bloqueo_z500.py``: inversión del gradiente (Davini et al. 2012, en 2D), al menos 15° de
longitud, anomalía positiva respecto a la climatología diaria (media móvil de 31 días) y persistencia de 5 días.
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "app"))
import bloqueo_z500 as bz  # noqa: E402

G = 9.80665
LAT25 = np.arange(15.0, 80.0 + 1e-9, 2.5)        # franja donde se evalúan los gradientes (φ0 ± 15°)
LON25 = np.arange(-100.0, 60.0 + 1e-9, 2.5)      # margen en longitud para la extensión y la caja
LAT0 = np.arange(30.0, 65.0 + 1e-9, 2.5)         # malla del TFG
LON0 = np.arange(-30.0, 30.0 + 1e-9, 2.5)


def leer_anio(f: Path):
    with xr.open_dataset(f) as ds:
        z = ds["z"]
        if "pressure_level" in z.dims:
            z = z.isel(pressure_level=0)
        return z.values.astype(np.float64) / G, ds.valid_time.values, ds.latitude.values, ds.longitude.values


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--datos", type=Path, default=Path.home() / "era5_lagblock", help="carpeta con era5_500hPa_AAAA.nc")
    ap.add_argument("--anios", default="1986-2025", help="años, p. ej. 1986-2025")
    ap.add_argument("--climatologia", default="1991-2020", help="periodo de referencia de la anomalía")
    ap.add_argument("--version", default="v1")
    ap.add_argument("--salida", type=Path, default=RAIZ / "app" / "datos")
    ap.add_argument("--lat-min", type=float, default=None, help="v2: latitud mínima de un punto bloqueado (p. ej. 40)")
    ap.add_argument("--banda-lat", type=float, default=0.0, help="v2: medir los 15° de extensión en la banda de ±N grados de latitud (p. ej. 5)")
    a = ap.parse_args()
    a0, a1 = (int(x) for x in a.anios.split("-"))
    c0, c1 = (int(x) for x in a.climatologia.split("-"))
    t0 = time.time()

    # 1. Z500 a 2,5° para la regla y sumas por día del año a 1° para la climatología de la app
    trozos, tiempos = [], []
    suma = cuenta = lat1 = lon1 = None
    for y in range(a0, a1 + 1):
        f = a.datos.expanduser() / f"era5_500hPa_{y}.nc"
        if not f.exists():
            raise SystemExit(f"falta {f}")
        z, tt, lat, lon = leer_anio(f)
        trozos.append(bz.a_malla(z, lat, lon, LAT25, LON25))
        tiempos.append(tt)
        if c0 <= y <= c1:
            if suma is None:
                lat1, lon1 = lat, lon
                suma = np.zeros((366,) + z.shape[1:]); cuenta = np.zeros(366)
            doy = pd.DatetimeIndex(tt).dayofyear.values - 1
            np.add.at(suma, doy, z)
            np.add.at(cuenta, doy, 1)
        print(f"  {y}: {len(tt)} instantes", flush=True)
    z25 = np.concatenate(trozos); tiempos = np.concatenate(tiempos); del trozos

    # 2. Climatología diaria a 2,5° (para la regla) y a 1° (para la app), mismas reglas que bz.climatologia_diaria
    clim25 = bz.climatologia_diaria(z25, tiempos, desde=f"{c0}-01-01", hasta=f"{c1}-12-31")
    clim1 = suavizar(suma / np.maximum(cuenta, 1)[:, None, None], cuenta)

    # 3. La regla
    r = bz.mascara(z25, tiempos, LAT25, LON25, LAT0, LON0, clim=clim25, lat_min=a.lat_min, banda_lat=a.banda_lat)
    m = r["bloqueo"]
    print(f"regla: {len(tiempos)} instantes, con algún punto bloqueado {100 * m.any((1, 2)).mean():.1f} % "
          f"({time.time() - t0:.0f} s)", flush=True)

    # 4. Ficheros
    a.salida.mkdir(parents=True, exist_ok=True)
    coords = {"valid_time": tiempos, "lat": LAT0, "lon": LON0}
    dims = ("valid_time", "lat", "lon")
    ds = xr.Dataset({
        "bloqueo": (dims, m.astype(np.uint8)),
        "inversion": (dims, r["inversion"].astype(np.uint8)),
        "gran_escala": (dims, r["gran_escala"].astype(np.uint8)),
        "anomalia": (dims, np.round(r["anomalia"]).astype(np.int16), {"units": "m"}),
        "duracion": (dims, r["duracion_instantes"].astype(np.int16), {"units": "instantes de 6 h"}),
    }, coords=coords, attrs={
        "version": a.version,
        "definicion": "TM 2D Davini 2012 + anomalía>0 + 15° lon + 20 instantes en caja 5x10, huecos<=3"
                      + (f"; latitud mínima {a.lat_min}°N" if a.lat_min is not None else "")
                      + (f"; extensión en banda de ±{a.banda_lat}° de latitud" if a.banda_lat else ""),
        "anios": f"{a0}-{a1}", "climatologia": f"{c0}-{c1}, media diaria + media móvil 31 d",
        "calculado": datetime.now().strftime("%Y-%m-%d %H:%M"),
    })
    if a.lat_min is not None:
        ds.attrs["lat_min"] = a.lat_min
    if a.banda_lat:
        ds.attrs["banda_lat"] = a.banda_lat
    enc = {v: {"zlib": True, "complevel": 9, "shuffle": True, "chunksizes": (min(1460, len(tiempos)), len(LAT0), len(LON0))}
           for v in ds.data_vars}
    fe = a.salida / f"etiquetas_{a.version}.nc"
    ds.to_netcdf(fe, encoding=enc)
    dc = xr.Dataset({"z_clim": (("doy", "latitude", "longitude"), clim1.astype(np.float32))},
                    coords={"doy": np.arange(1, 367), "latitude": lat1, "longitude": lon1},
                    attrs={"periodo": f"{c0}-{c1}", "unidades": "m (altura geopotencial)"})
    fc = a.salida / f"climatologia_z500_{a.version}.nc"
    dc.to_netcdf(fc, encoding={"z_clim": {"zlib": True, "complevel": 4}})
    print(f"escrito {fe.name} ({fe.stat().st_size / 1e6:.1f} MB) y {fc.name} ({fc.stat().st_size / 1e6:.1f} MB) "
          f"en {time.time() - t0:.0f} s")


def suavizar(clim, cuenta, ventana: int = 31):
    """Rellena días sin datos con sus vecinos y aplica la media móvil circular, como bz.climatologia_diaria."""
    clim = clim.copy()
    for d in range(366):
        if cuenta[d] == 0:
            clim[d] = clim[[(d - 1) % 366, (d + 1) % 366]].mean(axis=0)
    h = ventana // 2
    ext = np.concatenate([clim[-h:], clim, clim[:h]], axis=0)
    cs = np.concatenate([np.zeros((1,) + clim.shape[1:]), np.cumsum(ext, axis=0)], axis=0)
    return (cs[ventana:] - cs[:-ventana]) / ventana


if __name__ == "__main__":
    main()
