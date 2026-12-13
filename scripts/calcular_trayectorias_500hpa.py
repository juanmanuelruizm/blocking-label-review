"""Prototipo: retrotrayectorias 2D a 500 hPa y sus métricas, para los años que aún no tienen ERA5 3D.

Uso:
    python scripts/calcular_trayectorias_500hpa.py --datos ~/era5_lagblock --anios 1986-2025

Las métricas definitivas salen de las trayectorias 3D (``calcular_trayectorias.py``). Estas, sobre u y v de
500 hPa (RK4, 48 h), sirven para preparar el método y la revisión mientras se descarga el 3D: con la misma
meteorología dan una serie regional casi igual (r = 0,99 en 2003) pero no los mismos valores.
Escribe ``lagrangiano_500hpa/metricas_AAAA.nc`` con las mismas variables que la versión 3D.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np
import xarray as xr

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import lagrangiano as lg  # noqa: E402
import trayectorias as tr  # noqa: E402
from calcular_trayectorias import LAT0, LON0, anios  # noqa: E402

LOTE = 124


def _abre(f):
    ds = xr.open_dataset(f)[["u", "v"]].squeeze(drop=True)
    return ds.drop_vars([c for c in ds.coords if c not in ("valid_time", "latitude", "longitude")])


def viento(datos, y):
    ds = _abre(datos / f"era5_500hPa_{y}.nc")
    fp = datos / f"era5_500hPa_{y - 1}.nc"
    if fp.exists():
        dp = _abre(fp).sel(valid_time=slice(ds.valid_time.values[0] - np.timedelta64(54, "h"), None))
        ds = xr.concat([dp, ds], "valid_time")
    ds = ds.load()
    return tr.Vientos(ds.u.values, ds.v.values, ds.valid_time.values, ds.latitude.values, ds.longitude.values), fp.exists()


def un_anio(datos, out, y):
    v, completo = viento(datos, y)
    with xr.open_dataset(datos / f"era5_500hPa_{y}.nc") as d0:
        t0 = d0.valid_time.values
    LA, LO = np.meshgrid(LAT0, LON0, indexing="ij")
    npt = LA.size
    res = {k: np.full((len(t0), len(LAT0), len(LON0)), np.nan, np.float32)
           for k in ("zonal_km", "zonal_grados", "meridional_km", "end_to_end_km", "longitud_km")}
    for a in range(0, len(t0), LOTE):
        tt = t0[a:a + LOTE]
        la, lo = tr.retrotrayectorias(v, np.repeat(tt.astype("datetime64[s]"), npt), np.tile(LA.ravel(), len(tt)),
                                      np.tile(LO.ravel(), len(tt)), horas=48, subpasos=4)
        mt = lg.metricas(la, lo)
        for k in res:
            res[k][a:a + len(tt)] = mt[k].reshape(len(tt), len(LAT0), len(LON0))
    dims = ("valid_time", "lat", "lon")
    xr.Dataset({k: (dims, x) for k, x in res.items()}, coords={"valid_time": t0, "lat": LAT0, "lon": LON0},
               attrs={"trayectorias": "prototipo 2D: RK4 sobre u, v de ERA5 a 500 hPa (1°), 48 h", "completo": int(completo)}
               ).to_netcdf(out, encoding={k: {"zlib": True, "complevel": 4} for k in res})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--datos", type=Path, default=Path.home() / "era5_lagblock")
    ap.add_argument("--anios", default="1986-2025")
    ap.add_argument("--salida", type=Path, default=None, help="por defecto, <datos>/lagrangiano_500hpa")
    a = ap.parse_args()
    datos = a.datos.expanduser()
    sal = a.salida or datos / "lagrangiano_500hpa"; sal.mkdir(parents=True, exist_ok=True)
    for y in anios(a.anios):
        out = sal / f"metricas_{y}.nc"
        if out.exists() or not (datos / f"era5_500hPa_{y}.nc").exists():
            continue
        t = time.time(); un_anio(datos, out, y)
        print(f"{y}: {time.time() - t:.0f} s", flush=True)


if __name__ == "__main__":
    main()
