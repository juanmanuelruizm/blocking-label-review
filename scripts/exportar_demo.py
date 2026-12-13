"""Exporta un episodio a la demo estática de la carpeta ``docs/`` (la que publica GitHub Pages).

Uso:
    python scripts/exportar_demo.py --datos ~/era5_lagblock --desde 2003-07-20 --hasta 2003-08-25

Toma las mismas respuestas que daría el servidor local (``app/servidor.py``) para cada instante del periodo y
las guarda en tres ficheros que la página lee sin servidor:

* ``docs/datos/demo.json``: fechas, regla, colas, episodios, criterios y catálogos del periodo;
* ``docs/datos/campos.bin``: Z500 y anomalía en la ventana del mapa, en metros, como enteros de 16 bits;
* ``docs/datos/trayectorias.bin`` (con ``--trayectorias``): retrotrayectorias 3D de 48 h, si hay ERA5 3D.

Copia además la interfaz (``app/web``) a ``docs/``, con Plotly desde un CDN.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "app"))
import servidor  # noqa: E402

Z_DESPLAZAMIENTO = 5000          # Z500 se guarda como z − 5000 m para que quepa en int16 con 1 m de resolución
PLOTLY_CDN = "https://cdn.jsdelivr.net/npm/plotly.js-dist-min@4.1.1/plotly.min.js"
PASO_H = 3                        # una posición de las trayectorias cada 3 h (17 por trayectoria de 48 h)
SIN_DATO = -32768
PERIODO = {"es": "ola de calor de agosto de 2003", "en": "August 2003 heatwave"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--datos", type=Path, default=Path.home() / "era5_lagblock", help="carpeta con era5_500hPa_AAAA.nc (y 3d/)")
    ap.add_argument("--desde", default="2003-07-20")
    ap.add_argument("--hasta", default="2003-08-25")
    ap.add_argument("--etiquetas", type=Path, default=None, help="fichero de etiquetas (por defecto, el más reciente de app/datos)")
    ap.add_argument("--trayectorias", action="store_true", help="exportar también las trayectorias (necesita ERA5 3D)")
    ap.add_argument("--repo", default="https://github.com/juanmanuelruizm/blocking-label-review")
    ap.add_argument("--salida", type=Path, default=RAIZ / "docs")
    a = ap.parse_args()

    # el servidor escribe sus revisiones en <datos>/revisiones: se le da una carpeta temporal que solo enlaza Z500 y 3D
    tmp = Path(tempfile.mkdtemp())
    base = a.datos.expanduser()
    for f in base.glob("era5_500hPa_*.nc"):
        (tmp / f.name).symlink_to(f)
    if (base / "3d").exists():
        (tmp / "3d").symlink_to(base / "3d")
    d = servidor.Datos(tmp, a.etiquetas)

    t = pd.DatetimeIndex(d.t)
    sel = np.flatnonzero((t >= pd.Timestamp(a.desde)) & (t <= pd.Timestamp(a.hasta) + pd.Timedelta(hours=18)))
    i0, i1 = int(sel[0]), int(sel[-1])
    n = i1 - i0 + 1
    print(f"etiquetas {d.version}: {n} instantes, de {d.iso[i0]} a {d.iso[i1]}")

    lat_m = np.array(sorted(d.lat_mapa.tolist())); lon_m = d.lon_mapa
    campos = np.empty((n, 2, len(lat_m), len(lon_m)), np.int16)
    crit = np.empty((n, len(d.lat0), len(d.lon0)), np.uint8)
    dur_max = []
    for k, i in enumerate(range(i0, i1 + 1)):
        r = d.instante(i)
        if "error_z" in r:
            raise SystemExit(r["error_z"])
        campos[k, 0] = np.asarray(r["z"]) - Z_DESPLAZAMIENTO
        campos[k, 1] = np.asarray(r["anom"])
        crit[k] = np.asarray(r["criterios"], np.uint8)
        dur_max.append(r["dur_max"])

    # episodios recortados al periodo e índices relativos a su comienzo
    episodios = [[max(x0, i0) - i0, min(x1, i1) - i0] for x0, x1 in d.episodios if x1 >= i0 and x0 <= i1]
    cats = d.catalogos_entre(t[i0], t[i1])
    tira = lambda b: "".join("1" if x else "0" for x in b[i0:i1 + 1])
    regla = tira(d.nb > 0)
    demo = {
        "version": d.version, "atributos": d.atributos, "iso": d.iso[i0:i1 + 1],
        "regla": regla, "dudoso": tira(d.dudoso), "discrepa": tira(d.discrepa), "nb": d.nb[i0:i1 + 1].tolist(),
        "dur_max": dur_max, "lat0": d.lat0.tolist(), "lon0": d.lon0.tolist(),
        "lat_mapa": lat_m.tolist(), "lon_mapa": lon_m.tolist(), "z_desplazamiento": Z_DESPLAZAMIENTO,
        "episodios": episodios, "catalogos": cats, "notas_catalogos": d.cat.get("notas", {}),
        "criterios_b64": base64.b64encode(crit.tobytes()).decode("ascii"),
        "colas": {"bloqueados": regla.count("1"), "dudosos": tira(d.dudoso).count("1"),
                  "catalogo": tira(d.discrepa).count("1"), "todo": n},
        "trayectorias": [],
    }

    out = a.salida
    (out / "datos").mkdir(parents=True, exist_ok=True)
    if a.trayectorias:
        # un solo fichero binario: por instante, 375 trayectorias × posiciones cada PASO_H horas × (lat, lon) en centésimas de grado
        filas, idx = [], []
        for k, i in enumerate(range(i0, i1 + 1)):
            r = d.trayectorias(i)
            if r.get("error"):
                continue
            la = np.array(r["lat"], dtype=float)[:, ::PASO_H]; lo = np.array(r["lon"], dtype=float)[:, ::PASO_H]
            x = np.stack([la, lo], axis=-1) * 100
            filas.append(np.where(np.isfinite(x), np.round(x), SIN_DATO).astype(np.int16)); idx.append(k)
        if filas:
            np.stack(filas).tofile(out / "datos" / "trayectorias.bin")
            demo["trayectorias"] = idx
            demo["tray_puntos"] = int(filas[0].shape[1])
            demo["tray_paso_h"] = PASO_H
        viejo = out / "datos" / "trayectorias"
        if viejo.exists():
            shutil.rmtree(viejo)
        print(f"trayectorias: {len(idx)} de {n} instantes")
    (out / "datos" / "demo.json").write_text(json.dumps(demo, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    campos.tofile(out / "datos" / "campos.bin")

    # interfaz: la misma de la app, con la configuración de la demo y Plotly desde un CDN
    web = RAIZ / "app" / "web"
    for f in ("app.js", "i18n.js", "estilo.css", "costas.json"):
        shutil.copy(web / f, out / f)
    html = (web / "index.html").read_text(encoding="utf-8")
    # huella de cada fichero en su dirección, para que el navegador no use una versión vieja tras publicar cambios
    huella = lambda f: hashlib.md5(f.read_bytes()).hexdigest()[:10]
    for f in ("app.js", "i18n.js", "estilo.css"):
        html = html.replace(f'"{f}"', f'"{f}?v={huella(out / f)}"')
    datos = b"".join((out / "datos" / f).read_bytes() for f in ("demo.json", "campos.bin", "trayectorias.bin") if (out / "datos" / f).exists())
    cfg = {"datos": "datos/", "v": hashlib.md5(datos).hexdigest()[:10], "repo": a.repo, "periodo": PERIODO}
    html = html.replace('<script src="plotly.min.js"></script>', f'<script src="{PLOTLY_CDN}" charset="utf-8"></script>')
    html = html.replace("<!-- DEMO -->", f"<script>window.DEMO = {json.dumps(cfg, ensure_ascii=False)};</script>")
    (out / "index.html").write_text(html, encoding="utf-8")
    (out / ".nojekyll").write_text("")
    tam = sum(f.stat().st_size for f in (out / "datos").rglob("*") if f.is_file())
    print(f"demo escrita en {out} ({tam / 1e6:.1f} MB de datos)")
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
