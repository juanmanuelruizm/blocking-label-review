"""Retrotrayectorias 3D de 48 h en la malla del TFG y sus métricas lagrangianas, mes a mes.

Uso:
    python scripts/calcular_trayectorias.py --datos ~/era5_lagblock --anios 2003,2019
    python scripts/calcular_trayectorias.py --datos ~/era5_lagblock --anios 1986-2025   # lo que haya en 3d/

Para cada mes con ``3d/era5_3d_AAAA_MM.nc`` escribe ``lagrangiano/metricas_AAAA_MM.nc``: por instante (cada 6 h)
y punto de la malla (2,5°, 30°O–30°E, 30–65°N), las métricas de la retrotrayectoria que sale de 5500 m:
proyección zonal (km y grados), proyección meridional, distancia entre extremos y longitud (km). Un mes ya
hecho se salta, así que se puede relanzar a medida que llegan datos. Las primeras 48 h de un mes necesitan
el mes anterior; si no está, esos instantes quedan sin valor (NaN) y el mes se marca como incompleto, para
rehacerlo cuando llegue.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "app"))
import lagrangiano as lg  # noqa: E402
import trayectorias as tr  # noqa: E402

G = 9.80665
LAT0 = np.arange(30.0, 65.0 + 1e-9, 2.5)
LON0 = np.arange(-30.0, 30.0 + 1e-9, 2.5)
HORAS = 48
LOTE = 40                      # instantes por lote (40 × 375 = 15 000 trayectorias)


def anios(txt):
    out = []
    for parte in txt.split(","):
        a, _, b = parte.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return out


def _limpia(ds):
    """Solo las variables y coordenadas que hacen falta (los meses descargados en NetCDF traen además «expver»)."""
    ds = ds[["u", "v", "w", "z"]]
    return ds.drop_vars([c for c in ds.coords if c not in ("valid_time", "pressure_level", "latitude", "longitude")])


def vientos(d3, y, m, margen_h=54):
    f = d3 / f"era5_3d_{y}_{m:02d}.nc"
    ds = _limpia(xr.open_dataset(f))
    previo = (pd.Timestamp(y, m, 1) - pd.Timedelta(days=1))
    fp = d3 / f"era5_3d_{previo.year}_{previo.month:02d}.nc"
    completo = fp.exists()
    if completo:
        dp = _limpia(xr.open_dataset(fp))
        dp = dp.sel(valid_time=slice(ds.valid_time.values[0] - np.timedelta64(margen_h, "h"), None))
        ds = xr.concat([dp, ds], "valid_time")
    ds = ds.load()
    v = tr.Vientos3D(ds.u.values, ds.v.values, ds.w.values, ds.z.values / G, ds.valid_time.values,
                     ds.pressure_level.values, ds.latitude.values, ds.longitude.values, w_hpa_s=0.01)
    return v, completo


def un_mes(d3, out, y, m):
    v, completo = vientos(d3, y, m)
    with xr.open_dataset(d3 / f"era5_3d_{y}_{m:02d}.nc") as d0:
        t0 = d0.valid_time.values
    LA, LO = np.meshgrid(LAT0, LON0, indexing="ij")
    npt = LA.size
    res = {k: np.full((len(t0), len(LAT0), len(LON0)), np.nan, np.float32)
           for k in ("zonal_km", "zonal_grados", "meridional_km", "end_to_end_km", "longitud_km")}
    for a in range(0, len(t0), LOTE):
        tt = t0[a:a + LOTE]
        o = tr.retrotrayectorias_3d(v, np.repeat(tt.astype("datetime64[s]"), npt), np.tile(LA.ravel(), len(tt)),
                                    np.tile(LO.ravel(), len(tt)), z0_msl=5500.0, horas=HORAS, paso_min=10)
        mt = lg.metricas(o["lat"], o["lon"])
        for k in res:
            res[k][a:a + len(tt)] = mt[k].reshape(len(tt), len(LAT0), len(LON0))
    dims = ("valid_time", "lat", "lon")
    ds = xr.Dataset({k: (dims, x, {"units": "grados" if "grados" in k else "km"}) for k, x in res.items()},
                    coords={"valid_time": t0, "lat": LAT0, "lon": LON0},
                    attrs={"trayectorias": "retrotrayectorias 3D de 48 h desde 5500 m s.n.m., ERA5 a 1° en 9 niveles, "
                                           "predictor-corrector con paso de 10 min",
                           "completo": int(completo)})
    enc = {k: {"zlib": True, "complevel": 4} for k in res}
    ds.to_netcdf(out, encoding=enc)
    return completo, int(np.isnan(res["zonal_km"]).sum())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--datos", type=Path, default=Path.home() / "era5_lagblock")
    ap.add_argument("--anios", default="1986-2025")
    ap.add_argument("--salida", type=Path, default=None, help="por defecto, <datos>/lagrangiano")
    a = ap.parse_args()
    d3 = a.datos.expanduser() / "3d"
    sal = (a.salida or a.datos.expanduser() / "lagrangiano"); sal.mkdir(parents=True, exist_ok=True)
    for y in anios(a.anios):
        for m in range(1, 13):
            if not (d3 / f"era5_3d_{y}_{m:02d}.nc").exists():
                continue
            out = sal / f"metricas_{y}_{m:02d}.nc"
            if out.exists():
                with xr.open_dataset(out) as e:
                    if int(e.attrs.get("completo", 1)):
                        continue
                previo = pd.Timestamp(y, m, 1) - pd.Timedelta(days=1)
                if not (d3 / f"era5_3d_{previo.year}_{previo.month:02d}.nc").exists():
                    continue                         # sigue faltando el mes anterior
            t = time.time()
            completo, nan = un_mes(d3, out, y, m)
            print(f"{y}-{m:02d}: {time.time() - t:.0f} s, {nan} valores sin dato" + ("" if completo else " (sin el mes anterior)"),
                  flush=True)


if __name__ == "__main__":
    main()
