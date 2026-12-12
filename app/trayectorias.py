"""Retrotrayectorias cinemáticas isobáricas (500 hPa) con RK4 vectorizado.

Sustituye a HYSPLIT para el análisis masivo (1986–2025): integra hacia atrás dλ/dt = u / (R cos φ) y
dφ/dt = v / R sobre los vientos de ERA5 en un nivel de presión, con interpolación bilineal en el espacio y
lineal en el tiempo. Es 2D: no tiene velocidad vertical, a diferencia de HYSPLIT, que sale de 5500 m sobre
el nivel del mar y se mueve en 3D. Esa diferencia se mide en la validación frente a HYSPLIT.

Convenciones: grados en la entrada y la salida, latitudes y longitudes crecientes en la malla, tiempos como
``numpy.datetime64``. Una partícula que sale de la malla queda en NaN desde ese punto.
"""
from __future__ import annotations

import numpy as np

R_TIERRA_M = 6371000.0


def malla_tfg(lon=(-30.0, 30.0, 2.5), lat=(30.0, 65.0, 2.5)):
    """Puntos de salida del TFG: 25 longitudes × 15 latitudes (orden: lat lenta, lon rápida)."""
    lons = np.arange(lon[0], lon[1] + 1e-9, lon[2])
    lats = np.arange(lat[0], lat[1] + 1e-9, lat[2])
    LA, LO = np.meshgrid(lats, lons, indexing="ij")
    return LA.ravel(), LO.ravel(), lats, lons


class Vientos:
    """u, v (m/s) en (tiempo, lat, lon) con interpolación bilineal en espacio y lineal en tiempo."""

    def __init__(self, u, v, tiempos, lat, lon):
        self.u = np.asarray(u, dtype=np.float32)
        self.v = np.asarray(v, dtype=np.float32)
        self.t = (np.asarray(tiempos, "datetime64[s]") - np.datetime64("1970-01-01", "s")).astype(np.float64)
        self.lat = np.asarray(lat, float)
        self.lon = np.asarray(lon, float)
        if self.lat[0] > self.lat[-1]:
            self.lat = self.lat[::-1]; self.u = self.u[:, ::-1]; self.v = self.v[:, ::-1]
        if np.any(np.diff(self.t) <= 0):
            raise ValueError("los tiempos deben ser crecientes")
        self.dlat = float(np.diff(self.lat).mean()); self.dlon = float(np.diff(self.lon).mean())

    def __call__(self, ts, la, lo):
        """Viento en los instantes ts (s desde 1970) y posiciones (grados), todos arrays de igual forma."""
        fi = (la - self.lat[0]) / self.dlat
        fj = (lo - self.lon[0]) / self.dlon
        ft = np.interp(ts, self.t, np.arange(len(self.t)), left=np.nan, right=np.nan)
        fuera = (~np.isfinite(fi + fj + ft)) | (fi < 0) | (fj < 0) | (fi > len(self.lat) - 1) | (fj > len(self.lon) - 1)
        fi = np.where(fuera, 0, fi); fj = np.where(fuera, 0, fj); ft = np.where(fuera, 0, ft)
        i = np.minimum(fi.astype(int), len(self.lat) - 2); wi = fi - i
        j = np.minimum(fj.astype(int), len(self.lon) - 2); wj = fj - j
        k = np.minimum(ft.astype(int), len(self.t) - 2); wk = ft - k
        def bil(c, kk):
            return ((1 - wi) * (1 - wj) * c[kk, i, j] + wi * (1 - wj) * c[kk, i + 1, j]
                    + (1 - wi) * wj * c[kk, i, j + 1] + wi * wj * c[kk, i + 1, j + 1])
        u = (1 - wk) * bil(self.u, k) + wk * bil(self.u, k + 1)
        v = (1 - wk) * bil(self.v, k) + wk * bil(self.v, k + 1)
        return np.where(fuera, np.nan, u), np.where(fuera, np.nan, v)


def _derivadas(viento, ts, la, lo):
    u, v = viento(ts, la, lo)
    dla = np.degrees(v / R_TIERRA_M)
    dlo = np.degrees(u / (R_TIERRA_M * np.cos(np.radians(la))))
    return dla, dlo


def retrotrayectorias(viento: Vientos, t0, lat0, lon0, horas: int = 48, salida_h: float = 1.0,
                      subpasos: int = 4):
    """Integra hacia atrás ``horas`` desde (t0, lat0, lon0); devuelve lat, lon (n, horas/salida_h + 1).

    ``t0`` puede ser un instante o un array (uno por partícula). La columna 0 es el punto de salida, como en
    los ficheros del TFG; la última, el punto más antiguo.
    """
    lat0 = np.asarray(lat0, float).ravel(); lon0 = np.asarray(lon0, float).ravel()
    ts = np.broadcast_to((np.asarray(t0, "datetime64[s]") - np.datetime64("1970-01-01", "s")).astype(np.float64),
                         lat0.shape).astype(np.float64).copy()
    nsal = int(round(horas / salida_h))
    h = -salida_h * 3600.0 / subpasos
    LA = np.full((lat0.size, nsal + 1), np.nan); LO = np.full_like(LA, np.nan)
    la, lo = lat0.copy(), lon0.copy()
    LA[:, 0], LO[:, 0] = la, lo
    for s in range(nsal):
        for _ in range(subpasos):
            k1 = _derivadas(viento, ts, la, lo)
            k2 = _derivadas(viento, ts + h / 2, la + h / 2 * k1[0], lo + h / 2 * k1[1])
            k3 = _derivadas(viento, ts + h / 2, la + h / 2 * k2[0], lo + h / 2 * k2[1])
            k4 = _derivadas(viento, ts + h, la + h * k3[0], lo + h * k3[1])
            la = la + h / 6 * (k1[0] + 2 * k2[0] + 2 * k3[0] + k4[0])
            lo = lo + h / 6 * (k1[1] + 2 * k2[1] + 2 * k3[1] + k4[1])
            ts = ts + h
        LA[:, s + 1], LO[:, s + 1] = la, lo
    # una vez fuera, NaN para siempre
    malo = np.cumsum(~np.isfinite(LA + LO), axis=1) > 0
    LA[malo] = np.nan; LO[malo] = np.nan
    return LA, LO


# --------------------------------------------------------------------------- 3D, como HYSPLIT
class Vientos3D:
    """u, v (m/s), ω (velocidad vertical en presión) y altura geopotencial (m) en (tiempo, nivel, lat, lon).

    Interpolación lineal en el tiempo, en ln p y bilineal en la horizontal (HYSPLIT interpola linealmente
    en su coordenada vertical, casi proporcional a la altura, que en la troposfera libre va como ln p).
    ``w_hpa_s``: factor para pasar ω a hPa/s (1 si ya está en hPa/s, como WWND de los ARL; 0.01 si está en
    Pa/s, como la w de ERA5).
    """

    def __init__(self, u, v, w, z, tiempos, niveles_hpa, lat, lon, w_hpa_s: float = 1.0):
        niv = np.asarray(niveles_hpa, float)
        orden = np.argsort(niv)                       # presión creciente (de arriba abajo)
        sel = lambda a: np.asarray(a, np.float32)[:, orden]
        self.u, self.v, self.z = sel(u), sel(v), sel(z)
        self.w = sel(w) * np.float32(w_hpa_s)
        self.p = niv[orden]
        self.lnp = np.log(self.p)
        self.t = (np.asarray(tiempos, "datetime64[s]") - np.datetime64("1970-01-01", "s")).astype(np.float64)
        self.lat = np.asarray(lat, float); self.lon = np.asarray(lon, float)
        if self.lat[0] > self.lat[-1]:
            self.lat = self.lat[::-1]
            for k in ("u", "v", "w", "z"):
                setattr(self, k, getattr(self, k)[:, :, ::-1])
        self.dlat = float(np.diff(self.lat).mean()); self.dlon = float(np.diff(self.lon).mean())

    def _indices(self, ts, la, lo):
        fi = (la - self.lat[0]) / self.dlat
        fj = (lo - self.lon[0]) / self.dlon
        ft = np.interp(ts, self.t, np.arange(len(self.t)), left=np.nan, right=np.nan)
        fuera = (~np.isfinite(fi + fj + ft)) | (fi < 0) | (fj < 0) | (fi > len(self.lat) - 1) | (fj > len(self.lon) - 1)
        fi = np.where(fuera, 0, fi); fj = np.where(fuera, 0, fj); ft = np.where(fuera, 0, ft)
        i = np.minimum(fi.astype(int), len(self.lat) - 2); j = np.minimum(fj.astype(int), len(self.lon) - 2)
        k = np.minimum(ft.astype(int), len(self.t) - 2)
        return fuera, i, fi - i, j, fj - j, k, ft - k

    def _hor(self, c, k, i, wi, j, wj):
        """Campo c en (k, todos los niveles) interpolado en la horizontal: (n, nniveles)."""
        return ((1 - wi)[:, None] * (1 - wj)[:, None] * c[k, :, i, j] + wi[:, None] * (1 - wj)[:, None] * c[k, :, i + 1, j]
                + (1 - wi)[:, None] * wj[:, None] * c[k, :, i, j + 1] + wi[:, None] * wj[:, None] * c[k, :, i + 1, j + 1])

    def perfiles(self, ts, la, lo, campos=("u", "v", "w", "z")):
        """Perfiles verticales (n, nniveles) de cada campo en (ts, la, lo), interpolados en tiempo y horizontal."""
        fuera, i, wi, j, wj, k, wk = self._indices(ts, la, lo)
        out = {}
        for c in campos:
            arr = getattr(self, c)
            out[c] = (1 - wk)[:, None] * self._hor(arr, k, i, wi, j, wj) + wk[:, None] * self._hor(arr, k + 1, i, wi, j, wj)
        return fuera, out

    def _vertical(self, perfil, p):
        """Interpola cada perfil (n, nniveles) en ln p; fuera del rango de niveles, el nivel extremo."""
        x = np.log(np.clip(p, self.p[0], self.p[-1]))
        kk = np.clip(np.searchsorted(self.lnp, x) - 1, 0, len(self.p) - 2)
        w = (x - self.lnp[kk]) / (self.lnp[kk + 1] - self.lnp[kk])
        r = np.arange(len(p))
        return (1 - w) * perfil[r, kk] + w * perfil[r, kk + 1]

    def __call__(self, ts, la, lo, p):
        fuera, pr = self.perfiles(ts, la, lo, ("u", "v", "w"))
        u, v, w = (self._vertical(pr[c], p) for c in ("u", "v", "w"))
        malo = fuera | ~np.isfinite(p)
        return tuple(np.where(malo, np.nan, a) for a in (u, v, w))

    def altura(self, ts, la, lo, p):
        fuera, pr = self.perfiles(ts, la, lo, ("z",))
        return np.where(fuera, np.nan, self._vertical(pr["z"], p))

    def presion_de_altura(self, ts, la, lo, z0):
        """Presión (hPa) a la que la altura geopotencial vale z0 (m), interpolando ln p linealmente en z."""
        fuera, pr = self.perfiles(ts, la, lo, ("z",))
        zz = pr["z"]                                    # (n, nniveles), decrece con p creciente
        z0 = np.broadcast_to(np.asarray(z0, float), (zz.shape[0],))
        # índice del primer nivel (desde arriba) por debajo de z0
        debajo = zz < z0[:, None]
        kk = np.clip(np.argmax(debajo, axis=1) - 1, 0, len(self.p) - 2)
        r = np.arange(zz.shape[0])
        z1, z2 = zz[r, kk], zz[r, kk + 1]
        w = (z0 - z1) / (z2 - z1)
        p = np.exp(self.lnp[kk] + w * (self.lnp[kk + 1] - self.lnp[kk]))
        return np.where(fuera, np.nan, p)


def retrotrayectorias_3d(viento: Vientos3D, t0, lat0, lon0, z0_msl: float = 5500.0, horas: int = 48,
                         salida_h: float = 1.0, paso_min: float = 10.0):
    """Retrotrayectorias 3D con el esquema predictor-corrector de HYSPLIT.

    P'(t+Δt) = P(t) + V(P, t)·Δt;  P(t+Δt) = P(t) + ½[V(P, t) + V(P', t+Δt)]·Δt, con Δt < 0 (hacia atrás).
    Sale de ``z0_msl`` m sobre el nivel del mar (KMSL = 1 en el TFG). Devuelve lat, lon, p (hPa) y z (m),
    cada uno (n, horas/salida_h + 1). Una partícula que sale de la malla horizontal queda en NaN; en la
    vertical se mantiene dentro del rango de niveles disponible.
    """
    lat0 = np.asarray(lat0, float).ravel(); lon0 = np.asarray(lon0, float).ravel()
    ts = np.broadcast_to((np.asarray(t0, "datetime64[s]") - np.datetime64("1970-01-01", "s")).astype(np.float64),
                         lat0.shape).astype(np.float64).copy()
    la, lo = lat0.copy(), lon0.copy()
    p = viento.presion_de_altura(ts, la, lo, z0_msl)
    nsal = int(round(horas / salida_h))
    sub = int(round(salida_h * 60 / paso_min))
    h = -salida_h * 3600.0 / sub
    out = {k: np.full((lat0.size, nsal + 1), np.nan) for k in ("lat", "lon", "p", "z")}
    def guarda(s):
        out["lat"][:, s], out["lon"][:, s], out["p"][:, s] = la, lo, p
        out["z"][:, s] = viento.altura(ts, la, lo, p)
    def tend(t_, la_, lo_, p_):
        u, v, w = viento(t_, la_, lo_, p_)
        return np.degrees(v / R_TIERRA_M), np.degrees(u / (R_TIERRA_M * np.cos(np.radians(la_)))), w
    guarda(0)
    for s in range(nsal):
        for _ in range(sub):
            a = tend(ts, la, lo, p)
            la1, lo1, p1 = la + h * a[0], lo + h * a[1], np.clip(p + h * a[2], viento.p[0], viento.p[-1])
            b = tend(ts + h, la1, lo1, p1)
            la = la + h / 2 * (a[0] + b[0]); lo = lo + h / 2 * (a[1] + b[1])
            p = np.clip(p + h / 2 * (a[2] + b[2]), viento.p[0], viento.p[-1])
            ts = ts + h
        guarda(s + 1)
    malo = np.cumsum(~np.isfinite(out["lat"] + out["lon"]), axis=1) > 0
    for k in out:
        out[k][malo] = np.nan
    return out
