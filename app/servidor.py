"""App local para revisar, instante a instante, las etiquetas de bloqueo sobre el mapa.

Uso (en el Mac):
    cd ~/era5_lagblock
    source ~/venvs/era5/bin/activate
    python app_revision/servidor.py

Se abre http://localhost:8765 en el navegador. Para pararla: Ctrl+C en el Terminal.

Qué lee:
    ~/era5_lagblock/era5_500hPa_AAAA.nc          Z500 de ERA5 (para el mapa)
    ~/era5_lagblock/3d/era5_3d_AAAA_MM.nc        ERA5 en 9 niveles (para las trayectorias, si está el mes)
    app_revision/datos/etiquetas_*.nc            etiquetas de la regla (la versión más reciente)
    app_revision/datos/climatologia_z500_*.nc    climatología diaria de Z500 (para la anomalía)
    app_revision/datos/catalogos.json            Missouri, Grams y episodios de la literatura
Qué escribe:
    ~/era5_lagblock/revisiones/revisiones_<versión>.csv   tus veredictos (una fila por cambio; manda la última)
    ~/era5_lagblock/revisiones/muestra_<versión>.json     la muestra al azar, fija para poder retomarla

Solo usa la biblioteca estándar, numpy, pandas y xarray (ya instalados en ~/venvs/era5).
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
import threading
import time
import webbrowser
from collections import OrderedDict
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np
import pandas as pd
import xarray as xr

APP = Path(__file__).resolve().parent
sys.path.insert(0, str(APP))
G = 9.80665
VENTANA_LAT, VENTANA_LON = (25.0, 80.0), (-70.0, 50.0)      # ventana del mapa
VEREDICTOS = ("correcto", "falso_positivo", "falso_negativo", "zona_mal", "dudoso")
REGIMENES_BLOQUEADOS = ("AR", "EuBL", "ScBL", "GL")


# ------------------------------------------------------------------------------------------- datos
class Datos:
    def __init__(self, base: Path, etiquetas: Path | None = None):
        self.base = base
        self.cerrojo = threading.Lock()
        d = APP / "datos"
        if etiquetas is None:
            cands = sorted(d.glob("etiquetas_*.nc"), key=lambda p: ("provisional" in p.name, p.stat().st_mtime))
            if not cands:
                raise SystemExit(f"No encuentro etiquetas en {d}")
            definitivas = [p for p in cands if "provisional" not in p.name]
            etiquetas = (definitivas or cands)[-1]
        self.version = etiquetas.stem.replace("etiquetas_", "")
        e = xr.open_dataset(etiquetas)
        self.t = pd.DatetimeIndex(e.valid_time.values)
        self.iso = [x.strftime("%Y-%m-%dT%H") for x in self.t]
        self.idx = {s: i for i, s in enumerate(self.iso)}
        self.lat0, self.lon0 = e.lat.values.astype(float), e.lon.values.astype(float)
        self.bloqueo = e["bloqueo"].values.astype(bool)
        self.inversion = e["inversion"].values.astype(bool)
        self.gran = e["gran_escala"].values.astype(bool)
        self.anom0 = e["anomalia"].values
        self.dur = e["duracion"].values
        self.atributos = dict(e.attrs)
        e.close()
        if "lat_min" in self.atributos:                   # v2: al sur de la latitud mínima no se evalúa nada
            sur = self.lat0 < float(self.atributos["lat_min"])
            self.inversion[:, sur, :] = False
            self.gran[:, sur, :] = False
        nb = self.bloqueo.sum((1, 2))
        self.nb = nb
        corta = (self.gran & (self.anom0 > 0) & ~self.bloqueo).any((1, 2))       # dura menos de 5 días
        sin_anom = (self.gran & (self.anom0 <= 0)).any((1, 2))                    # inversión con anomalía negativa
        self.cat = json.loads((d / "catalogos.json").read_text(encoding="utf-8"))
        self.cat_activo = self._catalogo_activo()
        self.dudoso = (nb == 0) & (corta | sin_anom | self.cat_activo)
        self.discrepa = ((nb > 0) & ~self.cat_activo) | ((nb == 0) & self.cat_activo)
        self.episodios = self._episodios(nb > 0)
        # climatología para la anomalía
        cl = sorted(d.glob("climatologia_z500_*.nc"), key=lambda p: (self.version not in p.name, -p.stat().st_mtime))[0]
        c = xr.open_dataset(cl)
        lat, lon = c.latitude.values, c.longitude.values
        self.li = np.flatnonzero((lat >= VENTANA_LAT[0]) & (lat <= VENTANA_LAT[1]))
        self.lj = np.flatnonzero((lon >= VENTANA_LON[0]) & (lon <= VENTANA_LON[1]))
        self.lat_mapa, self.lon_mapa = lat[self.li], lon[self.lj]
        self.clim = c["z_clim"].values[:, self.li][:, :, self.lj].astype(np.float32)
        c.close()
        self.z_cache: OrderedDict = OrderedDict()
        self.tray_cache: OrderedDict = OrderedDict()
        self.mes_cache: OrderedDict = OrderedDict()
        self.revisiones: dict = {}
        self.deshacer_pila: list = []
        dr = base / "revisiones"
        dr.mkdir(exist_ok=True)
        self.f_rev = dr / f"revisiones_{self.version}.csv"
        self.f_muestra = dr / f"muestra_{self.version}.json"
        self._cargar_revisiones()

    # -- catálogos
    def _intervalos(self, lista, filtro=None):
        out = []
        for x in lista:
            if filtro and not filtro(x):
                continue
            out.append((pd.Timestamp(x["ini"]), pd.Timestamp(x["fin"]), x))
        return out

    def _catalogo_activo(self):
        act = np.zeros(len(self.t), bool)
        for a, b, _ in self._intervalos(self.cat["missouri"]) + self._intervalos(
                self.cat["grams"], lambda x: x["regimen"] in REGIMENES_BLOQUEADOS):
            act |= (self.t >= a) & (self.t <= b)
        return act

    def catalogos_en(self, ts: pd.Timestamp):
        out = {"missouri": [], "grams": [], "literatura": []}
        for k in out:
            for a, b, x in self._intervalos(self.cat[k]):
                if a <= ts <= b:
                    out[k].append(x)
        return out

    def catalogos_entre(self, a: pd.Timestamp, b: pd.Timestamp):
        out = {}
        for k in ("missouri", "grams", "literatura"):
            out[k] = [x for i0, i1, x in self._intervalos(self.cat[k]) if i1 >= a and i0 <= b]
        return out

    @staticmethod
    def _episodios(b):
        """Rachas de instantes con bloqueo, uniendo huecos de hasta 3 instantes: lista de (i0, i1)."""
        r = b.copy()
        n = len(r)
        i = 0
        while i < n:
            if not r[i]:
                j = i
                while j < n and not r[j]:
                    j += 1
                if 0 < i and j < n and j - i <= 3:
                    r[i:j] = True
                i = j
            else:
                i += 1
        ini = np.flatnonzero(r & ~np.r_[False, r[:-1]])
        fin = np.flatnonzero(r & ~np.r_[r[1:], False])
        return list(zip(ini.tolist(), fin.tolist()))

    # -- Z500
    def z500(self, i: int) -> np.ndarray:
        ts = self.t[i]
        y = ts.year
        with self.cerrojo:
            if y in self.z_cache:
                self.z_cache.move_to_end(y)
                tt, z = self.z_cache[y]
            else:
                f = self.base / f"era5_500hPa_{y}.nc"
                if not f.exists():
                    raise FileNotFoundError(f"falta {f.name}")
                ds = xr.open_dataset(f)
                lat, lon = ds.latitude.values, ds.longitude.values
                li = np.flatnonzero((lat >= VENTANA_LAT[0]) & (lat <= VENTANA_LAT[1]))
                lj = np.flatnonzero((lon >= VENTANA_LON[0]) & (lon <= VENTANA_LON[1]))
                z = (ds["z"].values[:, 0][:, li][:, :, lj] / G).astype(np.float32)
                tt = {pd.Timestamp(x).strftime("%Y-%m-%dT%H"): k for k, x in enumerate(ds.valid_time.values)}
                ds.close()
                self.z_cache[y] = (tt, z)
                while len(self.z_cache) > 4:
                    self.z_cache.popitem(last=False)
        return z[tt[self.iso[i]]]

    # -- revisiones
    def _cargar_revisiones(self):
        if not self.f_rev.exists():
            with open(self.f_rev, "w", newline="", encoding="utf-8") as fh:
                csv.writer(fh).writerow(["instante", "veredicto", "nota", "fecha_revision"])
            return
        with open(self.f_rev, newline="", encoding="utf-8") as fh:
            for fila in csv.DictReader(fh):
                if fila["veredicto"] or fila["nota"]:
                    self.revisiones[fila["instante"]] = {"veredicto": fila["veredicto"], "nota": fila["nota"]}
                else:
                    self.revisiones.pop(fila["instante"], None)

    def _escribir(self, filas):
        ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(self.f_rev, "a", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            for inst, r in filas:
                w.writerow([inst, r.get("veredicto", "") if r else "", r.get("nota", "") if r else "", ahora])

    def revisar(self, indices, veredicto=None, nota=None):
        cambios, filas = [], []
        with self.cerrojo:
            for i in indices:
                inst = self.iso[i]
                antes = dict(self.revisiones[inst]) if inst in self.revisiones else None
                nuevo = dict(antes or {"veredicto": "", "nota": ""})
                if veredicto is not None:
                    nuevo["veredicto"] = veredicto
                if nota is not None:
                    nuevo["nota"] = nota
                if not nuevo["veredicto"] and not nuevo["nota"]:
                    self.revisiones.pop(inst, None); nuevo = None
                else:
                    self.revisiones[inst] = nuevo
                cambios.append((inst, antes)); filas.append((inst, nuevo))
            self._escribir(filas)
            self.deshacer_pila.append(cambios)
        return len(cambios)

    def deshacer(self):
        with self.cerrojo:
            if not self.deshacer_pila:
                return []
            cambios = self.deshacer_pila.pop()
            filas = []
            for inst, antes in cambios:
                if antes:
                    self.revisiones[inst] = antes
                else:
                    self.revisiones.pop(inst, None)
                filas.append((inst, antes))
            self._escribir(filas)
        return [self.idx[inst] for inst, _ in cambios]

    # -- colas
    def cola(self, modo: str):
        n = len(self.t)
        if modo == "bloqueados":
            return np.flatnonzero(self.nb > 0).tolist()
        if modo == "dudosos":
            return np.flatnonzero(self.dudoso).tolist()
        if modo == "catalogo":
            return np.flatnonzero(self.discrepa).tolist()
        if modo == "muestra":
            return self.muestra()["indices"]
        if modo == "revisados":
            return sorted(self.idx[k] for k in self.revisiones if k in self.idx)
        return list(range(n))

    def estratos(self):
        e = np.full(len(self.t), 2)            # 2 = la regla dice no y nada sugiere lo contrario
        e[self.dudoso] = 1                     # 1 = la regla dice no, pero hay indicios de bloqueo
        e[self.nb > 0] = 0                     # 0 = la regla dice bloqueo
        return e

    def muestra(self, n: int = 300, semilla: int = 2026):
        if self.f_muestra.exists():
            return json.loads(self.f_muestra.read_text())
        rng = np.random.default_rng(semilla)
        e = self.estratos()
        reparto = {0: int(0.5 * n), 1: int(0.3 * n), 2: n - int(0.5 * n) - int(0.3 * n)}
        idx = []
        for k, m in reparto.items():
            pob = np.flatnonzero(e == k)
            idx += rng.choice(pob, size=min(m, len(pob)), replace=False).tolist()
        rng.shuffle(idx)
        out = {"indices": [int(i) for i in idx], "n": n, "semilla": semilla, "reparto": reparto,
               "poblacion": {int(k): int((e == k).sum()) for k in reparto},
               "creada": datetime.now().strftime("%Y-%m-%d %H:%M")}
        self.f_muestra.write_text(json.dumps(out))
        return out

    def estimaciones(self, remuestreos: int = 2000):
        """Precisión y exhaustividad de la regla, a partir de la muestra revisada (estratificada)."""
        m = self.muestra()
        e = self.estratos()
        N = {k: int((e == k).sum()) for k in (0, 1, 2)}
        verdad = {0: [], 1: [], 2: []}            # True = hay bloqueo de verdad, según tus veredictos
        zona_bien = []
        for i in m["indices"]:
            r = self.revisiones.get(self.iso[i])
            if not r or r["veredicto"] in ("", "dudoso"):
                continue
            k, v = int(e[i]), r["veredicto"]
            regla = k == 0
            hay = (regla and v in ("correcto", "zona_mal")) or v == "falso_negativo"
            verdad[k].append(hay)
            if regla and hay:
                zona_bien.append(v == "correcto")
        nrev = {k: len(v) for k, v in verdad.items()}
        out = {"revisados": nrev, "objetivo": {int(k): int(v) for k, v in m["reparto"].items()}, "poblacion": N}

        def wilson(x, n, zz=1.96):
            if n == 0:
                return None
            p = x / n; den = 1 + zz ** 2 / n
            c = (p + zz ** 2 / (2 * n)) / den; h = zz * math.sqrt(p * (1 - p) / n + zz ** 2 / (4 * n ** 2)) / den
            return [round(p, 3), round(max(0, c - h), 3), round(min(1, c + h), 3)]
        out["precision"] = wilson(sum(verdad[0]), nrev[0])
        out["zona_bien"] = wilson(sum(zona_bien), len(zona_bien))
        if nrev[0] and (nrev[1] or nrev[2]):
            rng = np.random.default_rng(0)
            arr = {k: np.array(v, float) for k, v in verdad.items()}

            def recall(a):
                tp = N[0] * (a[0].mean() if len(a[0]) else 0)
                fn = sum(N[k] * (a[k].mean() if len(a[k]) else 0) for k in (1, 2))
                return tp / (tp + fn) if tp + fn > 0 else float("nan")
            r0 = recall(arr)
            bs = [recall({k: rng.choice(v, len(v)) if len(v) else v for k, v in arr.items()}) for _ in range(remuestreos)]
            bs = np.array([b for b in bs if np.isfinite(b)])
            out["exhaustividad"] = [round(r0, 3), round(float(np.percentile(bs, 2.5)), 3), round(float(np.percentile(bs, 97.5)), 3)] if len(bs) else None
        else:
            out["exhaustividad"] = None
        return out

    # -- trayectorias (necesitan los meses 3D de t-48 h y t)
    def trayectorias(self, i: int):
        ts = self.t[i]
        with self.cerrojo:
            if i in self.tray_cache:
                return self.tray_cache[i]
        meses = sorted({(x.year, x.month) for x in (ts - pd.Timedelta(hours=54), ts)})
        fs = [self.base / "3d" / f"era5_3d_{y}_{m:02d}.nc" for y, m in meses]
        falta = [f.name for f in fs if not f.exists()]
        if falta:
            return {"error_codigo": "sin3d", "error": "sin datos 3D para esta fecha (faltan " + ", ".join(falta) + ")"}
        import trayectorias as tr
        partes = []
        for f in fs:
            with self.cerrojo:                     # meses 3D en memoria (los dos últimos usados)
                ds = self.mes_cache.get(f.name)
                if ds is not None:
                    self.mes_cache.move_to_end(f.name)
            if ds is None:
                with xr.open_dataset(f) as d0:
                    ds = d0.load()
                with self.cerrojo:
                    self.mes_cache[f.name] = ds
                    while len(self.mes_cache) > 2:
                        self.mes_cache.popitem(last=False)
            sub = ds.sel(valid_time=slice(ts - pd.Timedelta(hours=54), ts + pd.Timedelta(hours=6)))[["u", "v", "w", "z"]]
            sub = sub.drop_vars([c for c in sub.coords if c not in ("valid_time", "pressure_level", "latitude", "longitude")])
            if sub.sizes["valid_time"]:
                partes.append(sub)
        ds = xr.concat(partes, "valid_time") if len(partes) > 1 else partes[0]
        v = tr.Vientos3D(ds["u"].values, ds["v"].values, ds["w"].values, ds["z"].values / G, ds.valid_time.values,
                         ds.pressure_level.values, ds.latitude.values, ds.longitude.values, w_hpa_s=0.01)
        LO, LA = np.meshgrid(self.lon0, self.lat0)
        o = tr.retrotrayectorias_3d(v, np.datetime64(ts.to_datetime64(), "s"), LA.ravel(), LO.ravel(),
                                    z0_msl=5500.0, horas=48, salida_h=1.0)
        bl = self.bloqueo[i].ravel()
        red = lambda a, d: np.where(np.isfinite(a), np.round(a, d), np.nan)
        out = {"lat": red(o["lat"], 2).tolist(), "lon": red(o["lon"], 2).tolist(), "p": red(o["p"], 0).tolist(),
               "bloqueado": bl.tolist()}
        out = json.loads(json.dumps(out).replace("NaN", "null"))
        with self.cerrojo:
            self.tray_cache[i] = out
            while len(self.tray_cache) > 40:
                self.tray_cache.popitem(last=False)
        return out

    def meses_3d(self):
        return sorted(re.sub(r"era5_3d_(\d{4})_(\d{2})\.nc", r"\1-\2", p.name) for p in (self.base / "3d").glob("era5_3d_*_*.nc"))

    # -- respuestas
    def info(self):
        anyos = sorted(int(p.stem[-4:]) for p in self.base.glob("era5_500hPa_*.nc") if p.stem[-4:].isdigit())
        return {"version": self.version, "atributos": self.atributos, "n": len(self.t), "iso": self.iso,
                "regla": "".join("1" if x else "0" for x in (self.nb > 0)),
                "lat0": self.lat0.tolist(), "lon0": self.lon0.tolist(),
                "lat_mapa": sorted(self.lat_mapa.tolist()), "lon_mapa": self.lon_mapa.tolist(),
                "episodios": self.episodios, "anyos_z500": anyos, "meses_3d": self.meses_3d(),
                "colas": {k: len(self.cola(k)) for k in ("bloqueados", "dudosos", "catalogo", "muestra", "todo")},
                "notas_catalogos": self.cat.get("notas", {}), "veredictos": VEREDICTOS}

    def instante(self, i: int):
        ts = self.t[i]
        out = {"i": i, "iso": self.iso[i], "nb": int(self.nb[i]), "dudoso": bool(self.dudoso[i])}
        try:
            z = self.z500(i)
            doy = ts.dayofyear - 1
            an = z - self.clim[doy]
            if self.lat_mapa[0] > self.lat_mapa[-1]:
                z, an = z[::-1], an[::-1]
            out["z"] = np.round(z).astype(int).tolist(); out["anom"] = np.round(an).astype(int).tolist()
        except FileNotFoundError as e:
            out["error_z"] = str(e)
        b, inv, ge, an0, du = (self.bloqueo[i], self.inversion[i], self.gran[i], self.anom0[i], self.dur[i])
        cat = np.zeros(b.shape, int)                        # 0 nada, 1 poca extensión, 2 anomalía ≤ 0, 3 dura < 5 d, 4 bloqueado
        cat[inv & ~ge] = 1
        cat[ge & (an0 <= 0)] = 2
        cat[ge & (an0 > 0) & ~b] = 3
        cat[b] = 4
        out["criterios"] = cat.tolist()
        out["bloqueo"] = b.astype(int).tolist()
        out["dur_max"] = int(du[b].max()) if b.any() else 0
        out["conteo"] = {"poca_extension": int((cat == 1).sum()), "anomalia_negativa": int((cat == 2).sum()),
                         "corta": int((cat == 3).sum()), "bloqueado": int((cat == 4).sum())}
        out["catalogos"] = self.catalogos_en(ts)
        out["revision"] = self.revisiones.get(self.iso[i])
        out["episodio"] = next(([a, b_] for a, b_ in self.episodios if a <= i <= b_), None)
        out["hay3d"] = all((self.base / "3d" / f"era5_3d_{y}_{m:02d}.nc").exists()
                           for y, m in {(x.year, x.month) for x in (ts - pd.Timedelta(hours=54), ts)})
        return out

    def linea(self, i: int, dias: int = 10):
        a, b = max(0, i - 4 * dias), min(len(self.t) - 1, i + 4 * dias)
        rev = []
        for k in range(a, b + 1):
            r = self.revisiones.get(self.iso[k])
            rev.append(r["veredicto"] if r else "")
        return {"a": a, "b": b, "iso": self.iso[a:b + 1], "nb": self.nb[a:b + 1].tolist(),
                "dudoso": self.dudoso[a:b + 1].astype(int).tolist(), "revision": rev,
                "catalogos": self.catalogos_entre(self.t[a], self.t[b])}

    def resumen(self):
        cuenta = {v: 0 for v in VEREDICTOS}
        for r in self.revisiones.values():
            if r["veredicto"] in cuenta:
                cuenta[r["veredicto"]] += 1
        return {"total": len(self.revisiones), "por_veredicto": cuenta}


# ------------------------------------------------------------------------------------------- servidor
class Manejador(SimpleHTTPRequestHandler):
    datos: Datos = None

    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(APP / "web"), **k)

    def log_message(self, fmt, *args):            # silencio en el Terminal, salvo errores
        if args and str(args[1]).startswith(("4", "5")):
            sys.stderr.write("%s\n" % (fmt % args))

    def _json(self, obj, codigo=200):
        cuerpo = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        d = self.datos
        try:
            if u.path == "/api/info":
                return self._json(d.info())
            if u.path == "/api/instante":
                return self._json(d.instante(int(q["i"])))
            if u.path == "/api/linea":
                return self._json(d.linea(int(q["i"]), int(q.get("dias", 10))))
            if u.path == "/api/cola":
                return self._json({"indices": d.cola(q.get("modo", "bloqueados"))})
            if u.path == "/api/revisiones":
                return self._json({"revisiones": {d.idx[k]: v for k, v in d.revisiones.items() if k in d.idx},
                                   "resumen": d.resumen()})
            if u.path == "/api/estimaciones":
                return self._json(d.estimaciones())
            if u.path == "/api/trayectorias":
                return self._json(d.trayectorias(int(q["i"])))
            if u.path == "/api/buscar":
                ts = pd.Timestamp(q["fecha"])
                return self._json({"i": int(np.argmin(np.abs((d.t - ts).total_seconds())))})
        except Exception as e:                    # el error se ve en la página, no tumba el servidor
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)
        if u.path == "/":
            self.path = "/index.html"
        return super().do_GET()

    def do_POST(self):
        u = urlparse(self.path)
        n = int(self.headers.get("Content-Length", 0))
        cuerpo = json.loads(self.rfile.read(n) or b"{}")
        d = self.datos
        try:
            if u.path == "/api/revisar":
                v = cuerpo.get("veredicto")
                if v is not None and v not in VEREDICTOS and v != "":
                    return self._json({"error": "veredicto desconocido"}, 400)
                k = d.revisar([int(i) for i in cuerpo["indices"]], v, cuerpo.get("nota"))
                return self._json({"ok": True, "cambiados": k, "resumen": d.resumen()})
            if u.path == "/api/deshacer":
                return self._json({"ok": True, "indices": d.deshacer(), "resumen": d.resumen()})
        except Exception as e:
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)
        return self._json({"error": "no existe"}, 404)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--datos", type=Path, default=Path.home() / "era5_lagblock", help="carpeta con los ficheros de ERA5")
    ap.add_argument("--etiquetas", type=Path, default=None, help="fichero de etiquetas (por defecto, el más reciente)")
    ap.add_argument("--puerto", type=int, default=8765)
    ap.add_argument("--sin-navegador", action="store_true")
    a = ap.parse_args()
    t0 = time.time()
    print("Cargando etiquetas y catálogos…", flush=True)
    Manejador.datos = Datos(a.datos.expanduser(), a.etiquetas)
    d = Manejador.datos
    print(f"Etiquetas {d.version}: {len(d.t)} instantes ({d.iso[0]} a {d.iso[-1]}); "
          f"ya revisados: {len(d.revisiones)} ({time.time() - t0:.0f} s)", flush=True)
    srv = ThreadingHTTPServer(("127.0.0.1", a.puerto), Manejador)
    url = f"http://localhost:{a.puerto}"
    print(f"App abierta en {url}  (Ctrl+C para pararla)", flush=True)
    if not a.sin_navegador:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nApp parada. Tus revisiones están guardadas en", d.f_rev)


if __name__ == "__main__":
    main()
