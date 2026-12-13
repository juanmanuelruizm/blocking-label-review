"""Etiquetas objetivas de bloqueo sobre Z500 (definición en docs/definicion_bloqueo.md).

Máscara por instante (cada 6 h) y punto de la malla de 2,5° del TFG. Un punto (λ0, φ0) está bloqueado en t si:

1. inversión instantánea 2D (Davini et al. 2012, apéndice A): GHGS > 0 y GHGN < −10 m/°lat, con
   φS = φ0 − 15° y φN = φ0 + 15°;
2. la inversión se extiende al menos ``extension_grados`` (15°) de longitud contiguos que incluyen λ0;
3. anomalía de Z500 positiva en (λ0, φ0) respecto a la climatología diaria (1991–2020, media móvil de 31 días);
4. hay un bloqueo de gran escala con anomalía positiva dentro de una caja de 5° lat × 10° lon centrada en
   el punto durante al menos 20 instantes (5 días), rellenando huecos de hasta 3 instantes (§4 del TFG).

Todas las funciones trabajan con arrays ``(tiempo, lat, lon)`` en una malla regular con latitudes crecientes.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

UMBRAL_GHGN = -10.0        # m/°lat (Davini et al. 2012)
DESPLAZAMIENTO = 15.0      # grados: φS = φ0 − 15, φN = φ0 + 15
EXTENSION = 15.0           # grados de longitud contiguos (large-scale blocking)
CAJA_LAT, CAJA_LON = 5.0, 10.0
MIN_INSTANTES = 20         # 5 días de instantes de 6 h
MAX_HUECO = 3              # huecos de menos de 4 instantes (§4 del TFG)


def a_malla(z, lat, lon, lat_nueva, lon_nueva):
    """Interpolación bilineal de z(t, lat, lon) a otra malla regular (p. ej. de 1° a 2,5°)."""
    z = np.asarray(z, dtype=float)
    lat, lon = np.asarray(lat, float), np.asarray(lon, float)
    if lat[0] > lat[-1]:
        lat, z = lat[::-1], z[:, ::-1, :]
    def pesos(x, xn):
        i = np.clip(np.searchsorted(x, xn) - 1, 0, len(x) - 2)
        w = (xn - x[i]) / (x[i + 1] - x[i])
        if np.any((w < -1e-9) | (w > 1 + 1e-9)):
            raise ValueError("la malla nueva se sale de la original")
        return i, w
    i, wi = pesos(lat, np.asarray(lat_nueva, float))
    j, wj = pesos(lon, np.asarray(lon_nueva, float))
    z00 = z[:, i][:, :, j]; z10 = z[:, i + 1][:, :, j]
    z01 = z[:, i][:, :, j + 1]; z11 = z[:, i + 1][:, :, j + 1]
    wi = wi[None, :, None]; wj = wj[None, None, :]
    return ((1 - wi) * (1 - wj) * z00 + wi * (1 - wj) * z10 + (1 - wi) * wj * z01 + wi * wj * z11).astype(np.float32)


def gradientes(z, lat, lat0, desplazamiento: float = DESPLAZAMIENTO):
    """GHGS y GHGN (m/°lat) en las latitudes ``lat0``; z en metros (altura geopotencial)."""
    lat = np.asarray(lat, float)
    idx = {round(float(x), 6): k for k, x in enumerate(lat)}
    def col(x):
        k = idx.get(round(float(x), 6))
        if k is None:
            raise ValueError(f"falta la latitud {x} en la malla")
        return k
    k0 = [col(x) for x in lat0]
    ks = [col(x - desplazamiento) for x in lat0]
    kn = [col(x + desplazamiento) for x in lat0]
    z0, zs, zn = z[:, k0, :], z[:, ks, :], z[:, kn, :]
    return (z0 - zs) / desplazamiento, (zn - z0) / desplazamiento


def inversion(ghgs, ghgn, umbral: float = UMBRAL_GHGN):
    return (ghgs > 0) & (ghgn < umbral)


def _rachas(b, eje):
    """Longitud de la racha de True a la que pertenece cada elemento, a lo largo de ``eje`` (0 en los False)."""
    b = np.moveaxis(np.asarray(b, bool), eje, -1)
    forma = b.shape
    b2 = b.reshape(-1, forma[-1])
    m, n = b2.shape
    inicio = b2 & ~np.concatenate([np.zeros((m, 1), bool), b2[:, :-1]], axis=1)
    rid = np.cumsum(inicio, axis=1) * b2                       # 1, 2, ... dentro de cada fila; 0 fuera
    clave = (np.arange(m)[:, None] * (n + 1) + rid).ravel()
    largo = np.bincount(clave, minlength=m * (n + 1))
    out = np.where(b2, largo[clave].reshape(m, n), 0)
    return np.moveaxis(out.reshape(forma), -1, eje)


def extension_zonal(ib, dlon: float, extension_grados: float = EXTENSION):
    """Gran escala: la inversión ocupa al menos ``extension_grados`` de longitud contiguos.

    Cada punto representa una celda de ``dlon`` grados, así que hacen falta ceil(extension/dlon) puntos
    seguidos (6 con 2,5° y 15°).
    """
    npts = int(np.ceil(extension_grados / dlon - 1e-9))
    return _rachas(ib, eje=-1) >= npts


def extension_en_banda(ib, lat0, dlon: float, extension_grados: float = EXTENSION, banda_lat: float = 5.0):
    """Gran escala medida en una banda de latitudes: el punto tiene inversión y pertenece a un tramo de al menos
    ``extension_grados`` de longitud contiguos en la unión de las inversiones de las filas a ±``banda_lat`` grados.

    Pensado para bloqueos inclinados o tipo omega, estrechos en cada fila de la malla.
    """
    lat0 = np.asarray(lat0, float)
    npts = int(np.ceil(extension_grados / dlon - 1e-9))
    union = np.stack([ib[:, np.abs(lat0 - x) <= banda_lat + 1e-9, :].any(axis=1) for x in lat0], axis=1)
    return ib & (_rachas(union, eje=-1) >= npts)


def climatologia_diaria(z, tiempos, desde="1991-01-01", hasta="2020-12-31", ventana: int = 31):
    """Media por día del año (366 días) en el periodo de referencia, suavizada con media móvil circular."""
    t = pd.DatetimeIndex(tiempos)
    sel = (t >= pd.Timestamp(desde)) & (t <= pd.Timestamp(hasta) + pd.Timedelta(hours=23))
    if not sel.any():
        raise ValueError("no hay datos en el periodo de referencia")
    doy = t.dayofyear.values - 1
    clim = np.full((366,) + z.shape[1:], np.nan)
    for d in range(366):
        m = sel & (doy == d)
        if m.any():
            clim[d] = z[m].mean(axis=0)
    # 29 de febrero sin datos suficientes: se rellena con la media de sus vecinos
    for d in range(366):
        if np.isnan(clim[d]).all():
            clim[d] = np.nanmean(clim[[(d - 1) % 366, (d + 1) % 366]], axis=0)
    h = ventana // 2
    ext = np.concatenate([clim[-h:], clim, clim[:h]], axis=0)
    cs = np.cumsum(ext, axis=0)
    cs = np.concatenate([np.zeros((1,) + clim.shape[1:]), cs], axis=0)
    return (cs[ventana:] - cs[:-ventana]) / ventana


def anomalia(z, tiempos, clim):
    doy = pd.DatetimeIndex(tiempos).dayofyear.values - 1
    return z - clim[doy]


def rellenar_huecos(b, max_hueco: int = MAX_HUECO, eje: int = 0):
    """Rellena rachas de False de longitud ≤ max_hueco que estén entre dos True (a lo largo de ``eje``)."""
    b = np.moveaxis(np.asarray(b, bool), eje, -1)
    n = b.shape[-1]
    idx = np.broadcast_to(np.arange(n), b.shape)
    previo = np.maximum.accumulate(np.where(b, idx, -1), axis=-1)            # último True a la izquierda
    siguiente = np.flip(np.minimum.accumulate(np.flip(np.where(b, idx, n), -1), axis=-1), -1)
    hueco = _rachas(~b, eje=-1)
    rellena = ~b & (previo >= 0) & (siguiente < n) & (hueco <= max_hueco)
    return np.moveaxis(b | rellena, -1, eje)


def caja_alguna(b, dlat: float, dlon: float, caja_lat: float = CAJA_LAT, caja_lon: float = CAJA_LON):
    """True en (t, i, j) si hay algún True en la caja de caja_lat × caja_lon centrada en (i, j)."""
    ri = int(round(caja_lat / 2 / dlat)); rj = int(round(caja_lon / 2 / dlon))
    nt, ni, nj = b.shape
    p = np.zeros((nt, ni + 2 * ri, nj + 2 * rj), bool)
    p[:, ri:ri + ni, rj:rj + nj] = b
    out = np.zeros_like(b)
    for di in range(2 * ri + 1):
        for dj in range(2 * rj + 1):
            out |= p[:, di:di + ni, dj:dj + nj]
    return out


def mascara(z, tiempos, lat, lon, lat0, lon0, clim=None, umbral=UMBRAL_GHGN,
            extension_grados=EXTENSION, min_instantes=MIN_INSTANTES, max_hueco=MAX_HUECO,
            lat_min=None, banda_lat=0.0):
    """Máscara de bloqueo (t, len(lat0), len(lon0)) y campos intermedios.

    ``z``: altura geopotencial (m) en la malla ``lat``×``lon`` (ya a 2,5° y con latitudes de 15 a 80°N);
    ``lat0``/``lon0``: puntos de la malla del TFG. La extensión y la caja se evalúan en toda la franja de
    longitudes de ``lon`` (con margen fuera del dominio) y luego se recorta a ``lon0``.

    Opciones de la v2 (por defecto, apagadas, que es la v1): ``lat_min``, latitud mínima de un punto bloqueado;
    ``banda_lat``, la extensión de 15° se mide en la unión de las filas a ±``banda_lat`` grados.
    """
    lat = np.asarray(lat, float); lon = np.asarray(lon, float)
    dlat = float(np.diff(lat).mean()); dlon = float(np.diff(lon).mean())
    ghgs, ghgn = gradientes(z, lat, lat0)                     # (t, lat0, lon)
    ib = inversion(ghgs, ghgn, umbral)
    if banda_lat:
        lsb = extension_en_banda(ib, lat0, dlon, extension_grados, banda_lat)
    else:
        lsb = extension_zonal(ib, dlon, extension_grados)
    if clim is None:
        clim = climatologia_diaria(z, tiempos)
    k0 = [int(np.argmin(np.abs(lat - x))) for x in lat0]
    an = anomalia(z[:, k0, :], tiempos, clim[:, k0, :])
    b = lsb & (an > 0)
    if lat_min is not None:
        b &= (np.asarray(lat0, float) >= lat_min)[None, :, None]
    persistente = rellenar_huecos(caja_alguna(b, dlat, dlon), max_hueco, eje=0)
    dur = _rachas(persistente, eje=0)
    m = b & (dur >= min_instantes)
    j0 = [int(np.argmin(np.abs(lon - x))) for x in lon0]
    sel = lambda a: a[:, :, j0]
    return {"bloqueo": sel(m), "inversion": sel(ib), "gran_escala": sel(lsb), "anomalia": sel(an),
            "ghgs": sel(ghgs), "ghgn": sel(ghgn), "duracion_instantes": sel(dur)}
