"""Descarga ERA5 a 500 hPa (geopotencial, u, v) para las etiquetas de bloqueo y el integrador de trayectorias.

Qué baja: ERA5 hourly data on pressure levels, solo 500 hPa, a las 00, 06, 12 y 18 UTC, rejilla de 1°,
área 15–80°N × 100°O–60°E. Deja un fichero NetCDF por año: era5_500hPa_AAAA.nc (unos 110 MB por año;
en total, unos 4.5 GB para 1986–2025).

Cómo pide (ver _cds_bloques.py): de una en una, como pide ECMWF, pero cada petición con tantos años como
admita el CDS (lo comprueba antes de enviar; en dic. 2026, 6 años), en GRIB, que admite unas 6 veces más datos por petición
que NetCDF. Al llegar, convierte el bloque a NetCDF y lo trocea en años.
Si se corta, al relanzar retoma la petición que estaba en la cola.

Requisitos (en el Mac, en el entorno ~/venvs/era5):
  1. Cuenta ECMWF/CDS: https://cds.climate.copernicus.eu  (aceptar la licencia de ERA5 en la página del
     conjunto "ERA5 hourly data on pressure levels from 1940 to present").
  2. Tu clave en ~/.cdsapirc, tal como la da https://cds.climate.copernicus.eu/how-to-api
  3. pip install 'cdsapi>=0.7.7' xarray netCDF4 cfgrib eccodes

Uso:
  python scripts/descargar_era5_500hpa.py                       # 1986–2025, en ~/era5_lagblock
  python scripts/descargar_era5_500hpa.py --desde 2003 --hasta 2003
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _cds_bloques as cb  # noqa: E402

DATASET = "reanalysis-era5-pressure-levels"
AREA = [80, -100, 15, 60]          # N, O, S, E
REJILLA = ["1.0", "1.0"]
HORAS = ["00:00", "06:00", "12:00", "18:00"]
MIN_BYTES = 10_000_000             # un año completo ocupa bastante más; menos = descarga rota
MAX_ANYOS = 40                     # el CDS decide cuántos caben (en GRIB, unos 13 con límite 60 000)
ANYOS_SEGURO = 1                   # si no se puede consultar el coste: un año por petición (ya probado)


def peticion(anyos: list) -> dict:
    return {
        "product_type": ["reanalysis"],
        "variable": ["geopotential", "u_component_of_wind", "v_component_of_wind"],
        "pressure_level": ["500"],
        "year": [str(y) for y in anyos],
        "month": [f"{m:02d}" for m in range(1, 13)],
        "day": [f"{d:02d}" for d in range(1, 32)],
        "time": HORAS,
        "area": AREA,
        "grid": REJILLA,
        "data_format": "grib",            # en GRIB caben unas 6 veces más datos por petición
        "download_format": "unarchived",
    }


def fichero_anyo(destino: Path, anyo: int) -> Path:
    return destino / f"era5_500hPa_{anyo}.nc"


def texto(anyos: list) -> str:
    seguidos = anyos == list(range(anyos[0], anyos[-1] + 1))
    return f"{anyos[0]}-{anyos[-1]}" if seguidos else "_".join(str(y) for y in anyos)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--destino", type=Path, default=Path.home() / "era5_lagblock")
    ap.add_argument("--desde", type=int, default=1986)
    ap.add_argument("--hasta", type=int, default=2025)
    a = ap.parse_args()
    destino = a.destino.expanduser()
    destino.mkdir(parents=True, exist_ok=True)
    log = lambda s: print(s, flush=True)
    trocear = lambda f: cb.trocear(f, lambda y, m: fichero_anyo(destino, y), por="Y")
    patron = "era5_500hPa_bloque_*"

    log("500 hPa: retomando lo que quedara a medias…")
    cb.terminar_pendientes(DATASET, destino, patron, trocear, log)

    faltan = [y for y in range(a.desde, a.hasta + 1)
              if not (fichero_anyo(destino, y).exists() and fichero_anyo(destino, y).stat().st_size > MIN_BYTES)]
    if not faltan:
        log("500 hPa: ya están todos los años.")
        return
    log(f"500 hPa: faltan {len(faltan)} años; calculo con el CDS cuántos caben en cada petición…")
    bloques = cb.planificar(DATASET, faltan, peticion, MAX_ANYOS, ANYOS_SEGURO, log)
    log(f"500 hPa: {len(bloques)} peticiones: " + ", ".join(texto(b) for b in bloques))
    for i, b in enumerate(bloques, 1):
        f = destino / f"era5_500hPa_bloque_{texto(b)}.grib"
        try:
            log(f"[{i}/{len(bloques)}] años {texto(b)}: pidiendo al CDS…")
            cb.descargar(DATASET, peticion(b), f, log)
            log(f"[{i}/{len(bloques)}] años {texto(b)}: descargado ({f.stat().st_size / 1e6:.0f} MB); troceando…")
            hechos = trocear(f)
            f.unlink()
            log(f"[{i}/{len(bloques)}] años {texto(b)}: hecho ({len(hechos)} ficheros)")
        except Exception as e:  # un bloque fallido no para los demás; se repite al relanzar
            log(f"[{i}/{len(bloques)}] años {texto(b)}: ERROR ({type(e).__name__}: {e}). Se reintentará al relanzar.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:       # Ctrl+C
        print("\nParado. Al relanzar, retoma la petición que estaba en la cola del CDS.", flush=True)
        import os
        import signal
        signal.signal(signal.SIGINT, signal.SIG_DFL)     # salir "por Ctrl+C", para que la shell no siga
        os.kill(os.getpid(), signal.SIGINT)
