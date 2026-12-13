# blocking-label-review

[English](README.md) · **Español**

Una herramienta pequeña para comprobar, instante a instante (cada 6 h), si una regla objetiva de **bloqueo atmosférico** acierta en el sector euroatlántico. Muestra la altura geopotencial de 500 hPa de ERA5, qué partes de la regla cumple o no cada punto de la malla, tres catálogos externos y retrotrayectorias de 48 h. Se responde con una tecla por mapa, y una muestra al azar estratificada convierte esas respuestas en estimaciones de la precisión y la exhaustividad de la regla.

**[Probar la demo →](https://juanmanuelruizm.github.io/blocking-label-review/)** (la ola de calor de agosto de 2003, con datos reales de ERA5 y retrotrayectorias 3D, sin instalar nada; tus veredictos se quedan en tu navegador)

![La app de revisión el 8 de agosto de 2003, 12 UTC](docs/img/demo_es.png)

*8 ago 2003, 12 UTC. La regla marca un trozo de la dorsal subtropical cerca de 30°N (en magenta) y se deja el bloqueo sobre las islas británicas y Francia: los puntos amarillos tienen una inversión del gradiente de menos de 15° de longitud. Es justo el tipo de caso para el que sirve la herramienta.*

## Para qué

Forma parte de la continuación de mi TFG de Física, que identificaba bloqueos a ojo a partir de retrotrayectorias de HYSPLIT. El siguiente paso es entrenar un modelo con etiquetas objetivas de 1986–2025. Antes de entrenar con ellas hay que comprobarlas: un índice que da una climatología razonable puede marcar lo que no es en mapas concretos. La herramienta hace esa comprobación rápida y deja constancia de cada decisión.

## La regla que se revisa

Un punto (λ₀, φ₀) de la malla del TFG (2,5°, 30°O–30°E × 30–65°N) está bloqueado en el instante *t* si:

1. **Inversión del gradiente** (índice de Tibaldi–Molteni en dos dimensiones, según Davini et al., 2012): GHGS > 0 y GHGN < −10 m por grado de latitud, con φ₀ ± 15°.
2. **Gran escala**: la inversión ocupa al menos 15° de longitud seguidos que incluyen λ₀.
3. **Anomalía positiva** de Z500 en el punto, respecto a la climatología diaria de 1991–2020 suavizada con una media móvil de 31 días.
4. **Persistencia**: hay una inversión de gran escala con anomalía positiva dentro de una caja de 5° × 10° alrededor del punto durante al menos 5 días (20 instantes), rellenando huecos de hasta 3 instantes.

El código está en [`app/bloqueo_z500.py`](app/bloqueo_z500.py) y [`scripts/calcular_etiquetas.py`](scripts/calcular_etiquetas.py).

Las etiquetas v1 cubren 1986–2025 cada 6 horas: 58 440 instantes. `calcular_etiquetas.py` las reproduce bit a bit a partir de los ficheros de ERA5.

## Qué se ve

- **Mapa**: anomalía de Z500 (color), isolíneas de Z500 cada 80 m, la zona que marca la regla (magenta) y el dominio del TFG (rectángulo discontinuo). Capas opcionales: **criterios** (dónde falla una inversión: poca extensión, anomalía negativa o menos de 5 días) y **trayectorias** (retrotrayectorias 3D de 48 h desde 5500 m; en magenta oscuro las que salen de la zona marcada).
- **Línea de tiempo** (±10 días): fracción del dominio bloqueada, instantes dudosos, tus veredictos y los episodios del archivo de Missouri, los regímenes de Grams et al. y la literatura. Un clic lleva a ese instante.
- **Panel**: qué dice la regla y por qué, tu veredicto, los catálogos en esa fecha y tu progreso.

### Colas

| Cola | Qué contiene |
|---|---|
| Bloqueados | instantes en los que la regla marca bloqueo en algún punto del dominio |
| Dudosos | la regla dice que no, pero hay indicios: inversión de gran escala de menos de 5 días, inversión con anomalía negativa, o un catálogo marca bloqueo |
| Catálogo ≠ regla | la regla y los catálogos (Missouri o Grams) no coinciden |
| Muestra | 300 instantes al azar, estratificados (150 marcados, 90 dudosos, 60 del resto), fijos para poder retomarla |
| Revisados / Todo | lo que ya has revisado, y todos los instantes |

### Veredictos y teclas

`1` correcto · `2` no hay bloqueo · `3` falta un bloqueo · `4` zona mal · `5` dudoso · `⇧1` aceptar una racha de instantes con la misma etiqueta · `0` quitar · `Z` deshacer · `N` nota.
`→`/`←` siguiente/anterior de la cola · `⇧→`/`⇧←` ±1 día · `Intro` siguiente sin revisar · `AvPág`/`RePág` episodio siguiente/anterior · `Espacio` reproducir · `A I C T` capas · `B D K M R X` colas · `F` ir a fecha · `L` idioma · `?` ayuda.

En la cola Muestra, el panel da la precisión (intervalo de Wilson al 95 %) y la exhaustividad (ponderada por estratos, intervalo bootstrap al 95 %) de la regla según tus veredictos.

## Usarla en tu ordenador

Hace falta Python 3.9 o posterior y una cuenta del [CDS de Copernicus](https://cds.climate.copernicus.eu) con la licencia de ERA5 aceptada.

```bash
pip install -r requirements.txt

# 1. ERA5 a 500 hPa, 1986–2025, unos 4 GB en ~/era5_lagblock (de una petición en una, como pide ECMWF;
#    con la cola del CDS tarda días). Tu clave del CDS va en ~/.cdsapirc.
python scripts/descargar_era5_500hpa.py
# opcional, para las trayectorias: ERA5 en 9 niveles con la velocidad vertical, en ~/era5_lagblock/3d
python scripts/descargar_era5_3d.py

# 2. Las etiquetas (unos 2 minutos): app/datos/etiquetas_v1.nc y la climatología del mapa
python scripts/calcular_etiquetas.py --version v1

# 3. La app, en http://localhost:8765
python app/servidor.py
```

Los veredictos se escriben al momento en `~/era5_lagblock/revisiones/revisiones_<versión>.csv` (una fila por cambio; manda la última fila de cada instante). Cada versión de las etiquetas tiene su fichero, para no mezclar revisiones de reglas distintas.

La demo de `docs/` sale de la misma app con `python scripts/exportar_demo.py --desde 2003-07-20 --hasta 2003-08-25`, que guarda los campos y las etiquetas del periodo como ficheros estáticos.

## Estructura

```
app/          servidor local (biblioteca estándar + numpy, pandas, xarray), página web, código de la regla y de las trayectorias
scripts/      descarga de ERA5, cálculo de las etiquetas, exportación de la demo
docs/         la demo que publica GitHub Pages
```

## Datos y créditos

- **ERA5**: Hersbach, H., et al. (2020). The ERA5 global reanalysis. *Q. J. R. Meteorol. Soc.* [doi:10.1002/qj.3803](https://doi.org/10.1002/qj.3803). La demo contiene información modificada del Copernicus Climate Change Service (2026); ni la Comisión Europea ni el ECMWF responden del uso que se haga de ella.
- **Índice de bloqueo**: Tibaldi, S. y Molteni, F. (1990), [doi:10.3402/tellusa.v42i3.11882](https://doi.org/10.3402/tellusa.v42i3.11882); Davini, P., et al. (2012), [doi:10.1175/JCLI-D-12-00032.1](https://doi.org/10.1175/JCLI-D-12-00032.1).
- **Archivo de bloqueos de Missouri** (Universidad de Missouri, A. R. Lupo): eventos que empiezan en el dominio, con la intensidad de bloqueo de Wiedenmann et al. (2002), [doi:10.1175/1520-0442(2002)015<3459:TCOBAF>2.0.CO;2](https://doi.org/10.1175/1520-0442(2002)015%3C3459:TCOBAF%3E2.0.CO;2).
- **Regímenes de tiempo**: Grams, C. M., et al. (2017), [doi:10.1038/nclimate3338](https://doi.org/10.1038/nclimate3338); ciclos de vida de los regímenes bloqueados del conjunto de ERA5, versión 1.1.
- **Costas**: [Natural Earth](https://www.naturalearthdata.com) 1:50m (dominio público). **Gráficos**: [Plotly.js](https://github.com/plotly/plotly.js) (MIT).

## Licencia

El código tiene [licencia MIT](LICENSE). Los datos conservan sus propias condiciones.
