"""Método lagrangiano del TFG para identificar bloqueos, aplicable a series largas.

Las métricas y los pasos son los de ``lagblock`` (reimplementación del TFG, versión «corregido»: lo que
describe la memoria, con los fallos del código arreglados):

1. Retrotrayectorias de 48 h desde 5500 m en los 375 puntos de la malla (2,5°, 30°O–30°E, 30–65°N).
2. Proyección zonal de cada trayectoria, en km: R·cos(φ̄)·Δλ.
3. Criterio temporal: la serie media de la región por debajo de (máximo + mínimo)/2 durante al menos
   20 instantes (5 días), rellenando huecos de menos de 4 instantes.
4. Criterio espacial, en los instantes bloqueados: puntos por debajo del percentil 40 (sobre todos los puntos
   e instantes de la ventana), regla de vecinos del código del TFG y el grupo de DBSCAN con más puntos.

En el TFG, los dos umbrales (pasos 3 y 4) se calculan sobre la ventana del episodio, elegida a mano. Para
series largas hay dos formas de fijarlos (``etiquetas_tfg``, con ventana móvil, y ``etiquetas_clima``):

* ventana móvil centrada en cada instante (o la serie entera con ``ventana=None``, como en el TFG);
* respecto a lo normal: la serie regional se divide por su climatología diaria (1991–2020) y se marca por
  debajo de una fracción ``k`` de lo normal. ``k`` es el umbral del TFG en 2003 expresado como fracción de la
  climatología de esa ventana. El criterio espacial usa una ventana de al menos 27 días centrada en el episodio.
"""
from __future__ import annotations

import numpy as np

R_TIERRA_KM = 6371.0


# --------------------------------------------------------------------------------------------- métricas
def haversine(lat1, lon1, lat2, lon2, R: float = R_TIERRA_KM):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return R * 2 * np.arctan2(np.sqrt(a), np.sqrt(1 - a))


def metricas(lat, lon) -> dict:
    """Métricas por trayectoria; ``lat``/``lon`` con forma (..., puntos), el primero en el instante de salida."""
    lam = np.unwrap(np.radians(lon), axis=-1)
    return {
        "zonal_km": R_TIERRA_KM * np.cos(np.radians(np.mean(lat, axis=-1))) * (lam.max(-1) - lam.min(-1)),
        "zonal_grados": np.max(lon, axis=-1) - np.min(lon, axis=-1),
        "meridional_km": R_TIERRA_KM * np.radians(np.max(lat, axis=-1) - np.min(lat, axis=-1)),
        "end_to_end_km": haversine(lat[..., 0], lon[..., 0], lat[..., -1], lon[..., -1]),
        "longitud_km": haversine(lat[..., :-1], lon[..., :-1], lat[..., 1:], lon[..., 1:]).sum(axis=-1),
    }


# ----------------------------------------------------------------------------------- criterio temporal
def _ventanas(n: int, ventana: int | None):
    """Índices [a, b) de la ventana centrada en cada instante (recortada en los bordes)."""
    if ventana is None:
        return np.zeros(n, int), np.full(n, n)
    h = ventana // 2
    k = np.arange(n)
    return np.maximum(k - h, 0), np.minimum(k + h + 1, n)


def umbral_temporal(serie, ventana: int | None = None):
    """(máximo + mínimo)/2 de la serie en la ventana de cada instante."""
    s = np.asarray(serie, float)
    a, b = _ventanas(len(s), ventana)
    if ventana is None:
        return np.full(len(s), 0.5 * (np.nanmax(s) + np.nanmin(s)))
    from numpy.lib.stride_tricks import sliding_window_view
    h = ventana // 2
    p = np.pad(s, h, constant_values=np.nan)
    w = sliding_window_view(p, 2 * h + 1)
    return 0.5 * (np.nanmax(w, axis=1) + np.nanmin(w, axis=1))


def rachas(mask, max_salto: int = 4, duracion_minima: int = 20):
    """Rellena huecos entre instantes marcados con diferencia de índice < max_salto y conserva rachas largas."""
    marcados = np.flatnonzero(mask)
    m = np.zeros(len(mask), bool); m[marcados] = True
    for a, b in zip(marcados[:-1], marcados[1:]):
        if 1 < b - a < max_salto:
            m[a:b] = True
    episodios, i = [], 0
    while i < len(m):
        if m[i]:
            j = i
            while j + 1 < len(m) and m[j + 1]:
                j += 1
            if j - i + 1 >= duracion_minima:
                episodios.append((i, j))
            i = j + 1
        else:
            i += 1
    return episodios


def criterio_temporal(F, ventana: int | None = None, max_salto: int = 4, duracion_minima: int = 20):
    """F con forma (t, lat, lon). Devuelve serie, umbral (por instante), episodios [(i, j)] e instantes bloqueados."""
    serie = np.nanmean(F.reshape(F.shape[0], -1), axis=1)
    u = umbral_temporal(serie, ventana)
    ep = rachas(serie < u, max_salto, duracion_minima)
    bl = np.zeros(len(serie), bool)
    for a, b in ep:
        bl[a:b + 1] = True
    return {"serie": serie, "umbral": u, "episodios": ep, "bloqueado": bl}


# ----------------------------------------------------------------------------------- criterio espacial
def percentil_ventana(F, q: float = 40, ventana: int | None = None, paso: int = 4):
    """Percentil q de todos los puntos e instantes de la ventana de cada instante (calculado cada ``paso``)."""
    nt = F.shape[0]
    plano = F.reshape(nt, -1)
    if ventana is None:
        return np.full(nt, np.nanpercentile(plano, q))
    a, b = _ventanas(nt, ventana)
    out = np.empty(nt)
    for k in range(0, nt, paso):
        out[k:k + paso] = np.nanpercentile(plano[a[k]:b[k]], q)
    return out


def _vecinos4(m2d):
    p = np.pad(m2d.astype(int), 1)
    return p[2:, 1:-1] + p[:-2, 1:-1] + p[1:-1, 2:] + p[1:-1, :-2]


def vecinos_legado(m2d):
    """Regla del código del TFG: punto a 1 con al menos 2 de sus 4 vecinos a 1; bordes excluidos."""
    out = m2d & (_vecinos4(m2d) >= 2)
    out[0, :] = out[-1, :] = False
    out[:, 0] = out[:, -1] = False
    return out


def region_mayor(cand2d, min_vecinos: int = 3):
    """El grupo de DBSCAN con más puntos (eps = 2,5°, distancia del taxista, min_samples = 3) sobre la malla de 2,5°.

    Con esa distancia, los vecinos de un punto son sus 4 vecinos inmediatos; un punto es núcleo si él y sus
    vecinos candidatos suman al menos ``min_vecinos``. Los grupos son las componentes de núcleos conectados
    más los puntos frontera alcanzables, como en DBSCAN.
    """
    c = np.asarray(cand2d, bool)
    nucleo = c & (_vecinos4(c) + 1 >= min_vecinos)
    ni, nj = c.shape
    etiqueta = -np.ones(c.shape, int)
    g = 0
    for i0 in range(ni):
        for j0 in range(nj):
            if not nucleo[i0, j0] or etiqueta[i0, j0] >= 0:
                continue
            pila = [(i0, j0)]; etiqueta[i0, j0] = g
            while pila:
                i, j = pila.pop()
                for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    a, b = i + di, j + dj
                    if 0 <= a < ni and 0 <= b < nj and c[a, b] and etiqueta[a, b] < 0:
                        etiqueta[a, b] = g
                        if nucleo[a, b]:
                            pila.append((a, b))
            g += 1
    if g == 0:
        return np.zeros(c.shape, bool)
    cuenta = np.bincount(etiqueta[etiqueta >= 0], minlength=g)
    return etiqueta == int(np.argmax(cuenta))


def etiquetas_tfg(F, ventana: int | None = None, percentil: float = 40, max_salto: int = 4, duracion_minima: int = 20):
    """Máscara de bloqueo (t, lat, lon) con el método del TFG, y los campos intermedios."""
    F = np.asarray(F, float)
    tc = criterio_temporal(F, ventana, max_salto, duracion_minima)
    p = percentil_ventana(F, percentil, ventana)
    bajo = F <= p[:, None, None]
    region = np.zeros(F.shape, bool)
    for k in np.flatnonzero(tc["bloqueado"]):
        region[k] = region_mayor(vecinos_legado(bajo[k]))
    return {"bloqueo": region, "bajo_percentil": bajo, "percentil": p, **tc}


# ----------------------------------------------------------------------------- umbral respecto a lo normal
def climatologia_diaria(serie, tiempos, desde="1991-01-01", hasta="2020-12-31", ventana: int = 31):
    """Media de la serie por día del año (366) en el periodo de referencia, con media móvil circular."""
    import pandas as pd
    t = pd.DatetimeIndex(tiempos)
    sel = (t >= pd.Timestamp(desde)) & (t <= pd.Timestamp(hasta) + pd.Timedelta(hours=23)) & np.isfinite(serie)
    doy = t.dayofyear.values - 1
    suma = np.bincount(doy[sel], weights=np.asarray(serie)[sel], minlength=366)
    n = np.bincount(doy[sel], minlength=366)
    c = np.where(n > 0, suma / np.maximum(n, 1), np.nan)
    for d in np.flatnonzero(~np.isfinite(c)):
        c[d] = np.nanmean(c[[(d - 1) % 366, (d + 1) % 366]])
    h = ventana // 2
    ext = np.concatenate([c[-h:], c, c[:h]])
    cs = np.concatenate([[0.0], np.cumsum(ext)])
    return (cs[ventana:] - cs[:-ventana]) / ventana


def cociente_normal(F, tiempos, clim):
    """Serie regional (media de los puntos) dividida por su valor normal para ese día del año."""
    import pandas as pd
    serie = np.nanmean(F.reshape(F.shape[0], -1), axis=1)
    doy = pd.DatetimeIndex(tiempos).dayofyear.values - 1
    return serie, serie / clim[doy]


def k_desde_tfg(F, tiempos, clim, ini, fin):
    """Umbral del TFG en una ventana fija [ini, fin], (máx + mín)/2, como fracción de la climatología media de esa ventana."""
    import pandas as pd
    t = pd.DatetimeIndex(tiempos)
    s = (t >= pd.Timestamp(ini)) & (t <= pd.Timestamp(fin))
    serie = np.nanmean(F[s].reshape(s.sum(), -1), axis=1)
    u = 0.5 * (np.nanmax(serie) + np.nanmin(serie))
    return u / np.mean(clim[t[s].dayofyear.values - 1]), u


def etiquetas_clima(F, tiempos, clim, k, percentil: float = 40, ventana_espacial: int = 108,
                    max_salto: int = 4, duracion_minima: int = 20):
    """Método del TFG con el umbral temporal respecto a lo normal (cociente < k durante 5 días)."""
    F = np.asarray(F, float)
    serie, q = cociente_normal(F, tiempos, clim)
    ep = rachas(np.nan_to_num(q, nan=np.inf) < k, max_salto, duracion_minima)
    bl = np.zeros(len(q), bool)
    region = np.zeros(F.shape, bool)
    nt = F.shape[0]
    plano = F.reshape(nt, -1)
    for a, b in ep:
        bl[a:b + 1] = True
        c = (a + b) // 2; h = max(ventana_espacial, b - a + 1) // 2
        p = np.nanpercentile(plano[max(c - h, 0):min(c + h + 1, nt)], percentil)
        for i in range(a, b + 1):
            region[i] = region_mayor(vecinos_legado(F[i] <= p))
    return {"bloqueo": region, "serie": serie, "cociente": q, "k": k, "episodios": ep, "bloqueado": bl}
