"""Descarga ERA5 en varios niveles de presión (u, v, ω y geopotencial) para el integrador 3D de trayectorias.

Qué baja: ERA5 hourly data on pressure levels, a las 00, 06, 12 y 18 UTC, rejilla de 1°, niveles
850, 700, 600, 550, 500, 450, 400, 300 y 250 hPa, variables u, v, velocidad vertical (ω, en Pa/s) y
geopotencial (m²/s²; altura = Φ / 9.80665). Deja un fichero NetCDF por mes: era5_3d_AAAA_MM.nc.
Tamaño estimado: unos 160 MB por mes, unos 2 GB por año, unos 80 GB para 1986–2025.

Cómo pide (ver _cds_bloques.py): de una en una, como pide ECMWF, pero cada petición tan grande como admita
el CDS (lo comprueba antes de enviar, año a año). Pide en GRIB, que admite unas 6 veces más datos por
petición que NetCDF, y lo convierte aquí a NetCDF. Con el límite de diciembre de 2026 (coste 60 000; en GRIB
cada campo cuesta unos 2) caben 6 meses de los 9 niveles por petición: dos peticiones por año.
Primero 2003 y 2019 (los episodios del TFG), luego el resto. Al llegar, trocea el bloque en meses.
Si se corta, al relanzar retoma la petición que estaba en la cola.

Por qué estos niveles: el integrador 3D (src/lagblock/trayectorias.py, retrotrayectorias_3d) arranca a
5500 m (≈ 500 hPa) y en 48 h las parcelas se mueven entre ≈ 850 y 250 hPa. En la validación de 2003 con
ERA-Interim, 9 niveles a 1° dieron el mismo error frente a HYSPLIT que 21 niveles (35 km frente a 34 km a 48 h).

Por qué este dominio (15–90°N, 140°O–60°E) y no el de 500 hPa (15–80°N, 100°O–60°E): con ERA5 2003 y
el dominio pequeño, entre el 2 y el 3 % de las retrotrayectorias de 48 h que salen de la malla del TFG en
invierno y otoño se escapaban por el oeste o por el norte (en julio, el 0.05 %). Esas son justo las
parcelas más rápidas, las del flujo zonal, y perderlas sesgaría las métricas de bloqueo frente a no bloqueo.

Requisitos (en el Mac, en el entorno ~/venvs/era5): cuenta CDS con la licencia de ERA5 aceptada,
~/.cdsapirc, y pip install 'cdsapi>=0.7.7' xarray netCDF4 cfgrib eccodes

Uso:
  python scripts/descargar_era5_3d.py                          # 1986–2025, primero 2003 y 2019
  python scripts/descargar_era5_3d.py --desde 2003 --hasta 2003
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _cds_bloques as cb  # noqa: E402

DATASET = "reanalysis-era5-pressure-levels"
AREA = [90, -140, 15, 60]          # N, O, S, E. Más grande que el de 500 hPa (ver arriba)
REJILLA = ["1.0", "1.0"]
HORAS = ["00:00", "06:00", "12:00", "18:00"]
NIVELES = ["250", "300", "400", "450", "500", "550", "600", "700", "850"]
VARIABLES = ["geopotential", "u_component_of_wind", "v_component_of_wind", "vertical_velocity"]
PRIMERO = (2003, 2019)              # años de validación con el TFG: se piden antes que el resto
MIN_BYTES = 20_000_000              # un mes completo ocupa bastante más; menos = descarga rota
MESES_SEGURO = 1                    # si no se puede consultar el coste: un mes por petición (ya probado)


def peticion(anyos: list, meses: list) -> dict:
    return {
        "product_type": ["reanalysis"],
        "variable": VARIABLES,
        "pressure_level": NIVELES,
        "year": [str(y) for y in anyos],
        "month": [f"{m:02d}" for m in meses],
        "day": [f"{d:02d}" for d in range(1, 32)],
        "time": HORAS,
        "area": AREA,
        "grid": REJILLA,
        "data_format": "grib",            # en GRIB caben unas 6 veces más datos por petición
        "download_format": "unarchived",
    }


def fichero_mes(destino: Path, anyo: int, mes: int) -> Path:
    return destino / f"era5_3d_{anyo}_{mes:02d}.nc"


def texto_meses(meses: list) -> str:
    seguidos = meses == list(range(meses[0], meses[-1] + 1))
    return f"{meses[0]:02d}-{meses[-1]:02d}" if seguidos else "_".join(f"{m:02d}" for m in meses)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--destino", type=Path, default=Path.home() / "era5_lagblock" / "3d")
    ap.add_argument("--desde", type=int, default=1986)
    ap.add_argument("--hasta", type=int, default=2025)
    a = ap.parse_args()
    destino = a.destino.expanduser()
    destino.mkdir(parents=True, exist_ok=True)
    log = lambda s: print(s, flush=True)
    trocear = lambda f: cb.trocear(f, lambda y, m: fichero_mes(destino, y, m), por="M")
    patron = "era5_3d_bloque_*"

    log("3D: retomando lo que quedara a medias…")
    cb.terminar_pendientes(DATASET, destino, patron, trocear, log)

    anyos = list(range(a.desde, a.hasta + 1))
    anyos = [y for y in PRIMERO if y in anyos] + [y for y in anyos if y not in PRIMERO]

    def falta(y, m):
        f = fichero_mes(destino, y, m)
        return not (f.exists() and f.stat().st_size > MIN_BYTES)

    pendientes = [y for y in anyos if any(falta(y, m) for m in range(1, 13))]
    if not pendientes:
        log("3D: ya están todos los meses.")
        return
    log(f"3D: faltan {len(pendientes)} años; los pido de uno en uno, cada año en tan pocas peticiones como admita el CDS")
    n_prev = 12                                  # meses por petición: se aprende del CDS con el primer año
    for k, y in enumerate(pendientes, 1):
        meses = [m for m in range(1, 13) if falta(y, m)]
        try:                                     # se planifica cada año justo antes de pedirlo (pocas consultas de coste)
            bloques = cb.planificar(DATASET, meses, lambda ms: peticion([y], ms), 12, MESES_SEGURO, log,
                                    n_inicial=n_prev)
        except Exception as e:
            log(f"[año {k}/{len(pendientes)}] {y}: ERROR al calcular el coste ({type(e).__name__}: {e}). Se reintentará al relanzar.")
            continue
        n_prev = max(len(b) for b in bloques)
        for ms in bloques:
            etq = f"[año {k}/{len(pendientes)}] {y} meses {texto_meses(ms)}"
            f = destino / f"era5_3d_bloque_{y}_m{texto_meses(ms)}.grib"
            try:
                log(f"{etq}: pidiendo al CDS…")
                cb.descargar(DATASET, peticion([y], ms), f, log)
                log(f"{etq}: descargado ({f.stat().st_size / 1e6:.0f} MB); troceando…")
                hechos = trocear(f)
                f.unlink()
                log(f"{etq}: hecho ({len(hechos)} meses)")
            except Exception as e:  # un bloque fallido no para los demás; se repite al relanzar
                log(f"{etq}: ERROR ({type(e).__name__}: {e}). Se reintentará al relanzar.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:       # Ctrl+C
        print("\nParado. Al relanzar, retoma la petición que estaba en la cola del CDS.", flush=True)
        import os
        import signal
        signal.signal(signal.SIGINT, signal.SIG_DFL)     # salir "por Ctrl+C", para que la shell no siga
        os.kill(os.getpid(), signal.SIGINT)
