"""Utilidades compartidas por los scripts de descarga del CDS (descargar_era5_500hpa.py y descargar_era5_3d.py).

Por qué existe. En diciembre de 2026, en "ERA5 hourly data on pressure levels":
  * cada petición pasaba horas en la cola del CDS (de 4 a 14 h), casi sin depender de su tamaño;
  * el CDS ejecuta una sola petición por usuario a la vez ("maximum number of per-user requests that
    access the CDS-MARS data is 1");
  * ECMWF pide enviar las peticiones de una en una, no en paralelo ni en tandas grandes, y avisa de que
    las peticiones inválidas repetidas pueden llevar a desactivar la cuenta (anuncio del 22 de octubre de 2026,
    https://forum.ecmwf.int/t/data-stores-service-protection-measures-affecting-data-downloads-and-account-access-cds-ads-ewds-ecds/15481).
Además, el CDS cobra unas 6 veces más por una petición en NetCDF que en GRIB (en NetCDF, coste 683 856 para 57 000 campos,
con límite de 60 000; en GRIB, unos 2 por campo): en NetCDF solo cabe un año de 500 hPa o un mes de 3D por petición. Por eso se pide en
GRIB y se convierte aquí a NetCDF con cfgrib, que es la misma conversión que hace el CDS.
Así que estos scripts:
  1. piden de una en una, pero cada petición lo más grande que el CDS admite: antes de enviar, preguntan
     al CDS cuánto "cuesta" la petición (el mismo cálculo que hace el formulario web) y ajustan el bloque
     para no pasarse del límite; así no se envía ninguna petición que el CDS vaya a rechazar;
  2. guardan el identificador de cada petición en un fichero .id nada más enviarla; si el proceso se corta
     (Mac en reposo, Ctrl+C, apagado), al relanzar retoman esa misma petición y no pierden la cola;
  3. al llegar cada bloque, lo trocean en ficheros por año o por mes (los que usa el resto del proyecto, y
     de menos de 400 MB) y borran el bloque.

Necesita, además de cdsapi>=0.7: pip install xarray netCDF4 cfgrib eccodes
"""
from __future__ import annotations

import calendar
import shutil
import tempfile
import zipfile
from pathlib import Path

_cliente = None
_coste_mostrado = False


def cliente():
    global _cliente
    if _cliente is None:
        import cdsapi
        _cliente = cdsapi.Client(quiet=True)
    return _cliente


def cliente_datastores():
    """El cliente de ecmwf-datastores que va dentro de cdsapi>=0.7 (consulta costes y retoma peticiones)."""
    dc = getattr(cliente(), "client", None)
    ok = dc is not None and all(hasattr(dc, k) for k in ("submit", "get_remote", "estimate_costs"))
    return dc if ok else None


def _ya_no_existe(e: Exception) -> bool:
    m = str(e).lower()
    return any(k in m for k in ("404", "not found", "deleted", "dismissed", "expired"))


# ---------------------------------------------------------------------------------------------- coste
class SinCoste(Exception):
    """No se puede consultar el coste y no hay tamaño seguro al que recurrir."""


class NoCabe(RuntimeError):
    """Ni una sola unidad cabe en una petición."""


def cabe(dataset: str, peticion: dict, log=print):
    """¿Admite el CDS esta petición por tamaño? True / False, o None si no se puede saber.

    No envía la petición: usa el cálculo de coste del CDS (el mismo que muestra el formulario web).
    """
    dc = cliente_datastores()
    if dc is None:
        return None
    try:
        r = dc.estimate_costs(dataset, peticion)
    except Exception as e:  # sin red, o una versión del CDS que no lo admite
        log(f"(no pude consultar el coste de la petición: {type(e).__name__}: {e})")
        return None
    if isinstance(r, list):
        r = r[0] if r else {}
    ok = None
    if "cost" in r and "limit" in r and r["cost"] is not None and r["limit"] is not None:
        ok = float(r["cost"]) <= float(r["limit"])
    elif isinstance(r.get("costs"), dict) and isinstance(r.get("limits"), dict):
        ok = all(float(v) <= float(r["limits"].get(k, float("inf"))) for k, v in r["costs"].items())
    if r.get("request_is_valid") is False:
        ok = False
    global _coste_mostrado
    if not _coste_mostrado and "cost" in r and "limit" in r:
        log(f"(el CDS calcula un coste de {r['cost']} para la primera petición, con un límite de {r['limit']})")
        _coste_mostrado = True
    if ok is None:
        log(f"(respuesta de coste que no entiendo: {r})")
    return ok


def planificar(dataset: str, unidades: list, peticion_de, n_max: int, n_seguro: int, log=print,
               n_inicial: int | None = None) -> list:
    """Parte `unidades` (en orden) en bloques consecutivos, cada uno lo más grande que el CDS admita (≤ n_max).

    Si no se puede consultar el coste, usa bloques de n_seguro unidades (un tamaño que ya se sabe que pasa).
    Prueba primero el tamaño del bloque anterior, para no hacer más consultas de las necesarias.
    """
    bloques, i, n_prev = [], 0, (n_inicial or n_max)
    while i < len(unidades):
        resto = unidades[i:]
        hi = min(n_prev, len(resto))
        ok = cabe(dataset, peticion_de(resto[:hi]), log)
        if ok is None:
            if n_seguro < 1:
                raise SinCoste()
            n = min(n_seguro, len(resto))
        elif ok:
            n = hi
        else:                                    # búsqueda binaria del mayor tamaño que cabe
            a, b, n = 1, hi - 1, 0
            while a <= b:
                m = (a + b) // 2
                if cabe(dataset, peticion_de(resto[:m]), log) is True:
                    n, a = m, m + 1
                else:
                    b = m - 1
            if n == 0:
                raise NoCabe(f"ni siquiera {resto[:1]} cabe en una petición del CDS")
        bloques.append(resto[:n])
        i += n
        n_prev = n
    return bloques


# ---------------------------------------------------------------------------------------------- descarga
def descargar(dataset: str, peticion: dict | None, destino: Path, log=print) -> Path:
    """Descarga `peticion` en `destino`, retomando la petición guardada en `destino`.id si la hay.

    Con peticion=None solo retoma (si no hay .id válido, lanza FileNotFoundError).
    """
    tmp = destino.with_name(destino.name + ".parcial")
    fid = destino.with_name(destino.name + ".id")
    dc = cliente_datastores()
    if dc is None:                               # cliente antiguo: sin poder retomar
        if peticion is None:
            raise FileNotFoundError(fid)
        cliente().retrieve(dataset, peticion, str(tmp))
        tmp.rename(destino)
        return destino
    remoto = None
    if fid.exists():
        rid = fid.read_text().strip()
        try:
            remoto = dc.get_remote(rid)
            estado = remoto.status
            if estado in ("accepted", "running", "successful"):
                log(f"{destino.name}: retomo la petición {rid[:8]}… que ya estaba en el CDS (estado: {estado})")
            else:
                log(f"{destino.name}: la petición {rid[:8]}… acabó como '{estado}'")
                remoto = None
        except Exception as e:
            if not _ya_no_existe(e):
                raise                            # p. ej., sin red: mejor fallar y relanzar luego
            log(f"{destino.name}: la petición {rid[:8]}… ya no está en el CDS")
            remoto = None
        if remoto is None:
            fid.unlink()
    if remoto is None:
        if peticion is None:
            raise FileNotFoundError(fid)
        remoto = dc.submit(dataset, peticion)
        fid.write_text(remoto.request_id)
        log(f"{destino.name}: enviada (petición {remoto.request_id[:8]}…); esperando turno en la cola")
    try:
        remoto.download(str(tmp))
    except Exception as e:
        if _ya_no_existe(e):                     # resultados caducados o petición borrada en la web
            fid.unlink(missing_ok=True)
        raise
    tmp.rename(destino)
    fid.unlink(missing_ok=True)
    return destino


# ---------------------------------------------------------------------------------------------- troceado
def _es_grib(fichero: Path) -> bool:
    with open(fichero, "rb") as fh:
        return fh.read(4) == b"GRIB"


def _abrir_grib(fichero: Path):
    """Abre un GRIB con cfgrib y lo deja con la misma forma que el NetCDF del CDS:
    dimensiones (valid_time, pressure_level, latitude, longitude), niveles de mayor a menor presión."""
    import xarray as xr
    kw = {"indexpath": ""}                       # sin ficheros .idx al lado
    try:
        ds = xr.open_dataset(fichero, engine="cfgrib", backend_kwargs=kw)
    except Exception:                            # varios "hipercubos": abrirlos por separado y unirlos
        import cfgrib
        ds = xr.merge(cfgrib.open_datasets(str(fichero), backend_kwargs=kw), compat="override")
    if "time" in ds.dims:
        ds = ds.drop_vars([c for c in ("valid_time", "step") if c in ds.coords]).rename({"time": "valid_time"})
    if "isobaricInhPa" in ds.coords:
        if "isobaricInhPa" not in ds.dims:
            ds = ds.expand_dims("isobaricInhPa", axis=1)
        ds = ds.rename({"isobaricInhPa": "pressure_level"})
        ds = ds.sortby("pressure_level", ascending=False)
    orden = [d for d in ("valid_time", "pressure_level", "latitude", "longitude") if d in ds.dims]
    return ds.transpose(*orden, ...)


def _abrir(fichero: Path):
    import xarray as xr
    if _es_grib(fichero):
        ds = _abrir_grib(fichero)
        return ds, [ds], None
    if zipfile.is_zipfile(fichero):              # por si el CDS entrega varios .nc en un zip
        d = Path(tempfile.mkdtemp(prefix="cds_", dir=fichero.parent))
        with zipfile.ZipFile(fichero) as z:
            z.extractall(d)
        partes = [xr.open_dataset(p) for p in sorted(d.rglob("*.nc"))]
        return xr.merge(partes, compat="override", join="outer"), partes, d
    ds = xr.open_dataset(fichero)
    return ds, [ds], None


def instantes_esperados(anyo: int, mes, por_dia: int) -> int:
    dias = calendar.monthrange(anyo, mes)[1] if mes else (366 if calendar.isleap(anyo) else 365)
    return dias * por_dia


def trocear(fichero: Path, nombre_de, por: str, por_dia: int = 4) -> list:
    """Parte `fichero` en un fichero por mes (por="M") o por año (por="Y").

    nombre_de(anyo, mes) da la ruta de cada trozo (mes es None si por="Y"). Antes de escribir nada comprueba
    que cada trozo tiene todos sus instantes (días × por_dia); si falta alguno, no escribe y lanza un error.
    """
    import numpy as np
    import pandas as pd
    ds, abiertos, tmpdir = _abrir(fichero)
    try:
        t = "valid_time" if "valid_time" in ds.dims else "time"
        periodos = pd.DatetimeIndex(ds[t].values).to_period(por)
        grupos = []
        for p in periodos.unique():
            idx = np.flatnonzero(periodos == p)
            mes = p.month if por == "M" else None
            esperado = instantes_esperados(p.year, mes, por_dia)
            if len(idx) != esperado:
                raise RuntimeError(f"{fichero.name}: {p} tiene {len(idx)} instantes y deberían ser {esperado}")
            grupos.append((p.year, mes, idx))
        hechos = []
        for anyo, mes, idx in grupos:
            sub = ds.isel({t: idx}).load()
            for v in sub.variables.values():
                v.encoding = {}
            enc = {v: {"zlib": True, "complevel": 4, "shuffle": True} for v in sub.data_vars}
            out = nombre_de(anyo, mes)
            tmp = out.with_name(out.name + ".parcial")
            sub.to_netcdf(tmp, encoding=enc)
            tmp.rename(out)
            hechos.append(out)
        return hechos
    finally:
        for x in abiertos:
            x.close()
        ds.close()
        if tmpdir:
            shutil.rmtree(tmpdir, ignore_errors=True)


def terminar_pendientes(dataset: str, destino: Path, patron: str, trocear_fn, log=print) -> None:
    """Antes de pedir nada nuevo: retoma las peticiones con .id y trocea los bloques ya descargados.

    `patron` sin extensión (p. ej. "era5_3d_bloque_*"): vale para bloques .nc y .grib.
    """
    for f in sorted(destino.glob(patron + ".id")):
        bloque = f.with_name(f.name[:-3])
        try:
            descargar(dataset, None, bloque, log)
        except FileNotFoundError:
            continue                             # ya no estaba en el CDS: se volverá a planificar
    for bloque in sorted(destino.glob(patron)):
        if bloque.suffix in (".nc", ".grib"):
            log(f"{bloque.name}: troceando…")
            trocear_fn(bloque)
            bloque.unlink()
