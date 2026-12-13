// App de revisión de etiquetas de bloqueo.
// Dos modos con la misma interfaz: con el servidor local (servidor.py, revisiones en un CSV) o como demo
// estática (window.DEMO = {datos: "datos/", repo: "https://...", periodo: "..."}: datos precalculados y revisiones
// guardadas solo en el navegador).
"use strict";

const COLAS = [["bloqueados", "B"], ["dudosos", "D"], ["catalogo", "K"], ["muestra", "M"], ["revisados", "R"], ["todo", "X"]];
const VEREDICTOS = ["correcto", "falso_positivo", "falso_negativo", "zona_mal", "dudoso"];
const COLOR_V = { correcto: "#2e8b57", falso_positivo: "#c0392b", falso_negativo: "#d35400", zona_mal: "#8e44ad", dudoso: "#7f8c8d" };
const COLOR_GRAMS = { AR: "#e67e22", EuBL: "#2980b9", ScBL: "#16a085", GL: "#8e44ad" };
const ESCALA_Y = 1 / Math.cos(52.5 * Math.PI / 180);   // para que el mapa no se vea estirado a 50°N
const DEMO = window.DEMO || null;

const S = {
  info: null, idx: new Map(), modo: "bloqueados", cola: [], pos: 0, i: null,
  cache: new Map(), tray: new Map(), rev: {}, costas: null, play: null,
  capas: { anom: true, iso: true, crit: false, tray: false }, avanzar: true,
};

// ----------------------------------------------------------------------------------------- utilidades
const $ = (id) => document.getElementById(id);
const PREF = DEMO ? "bloqueos.demo." : "bloqueos.";
function guardarPref(k, v) { try { localStorage.setItem(PREF + k, JSON.stringify(v)); } catch (e) { /* sin almacenamiento */ } }
function leerPref(k, def) { try { const v = localStorage.getItem(PREF + k); return v === null ? def : JSON.parse(v); } catch (e) { return def; } }
let toastT = null;
function toast(txt, ms = 1800) {
  const el = $("toast"); el.textContent = txt; el.classList.add("visible");
  clearTimeout(toastT); toastT = setTimeout(() => el.classList.remove("visible"), ms);
}
const num = (n) => Number(n).toLocaleString(t("num"));
function fecha(iso, conAnyo, conHora) {
  const d = new Date(iso.slice(0, 13) + ":00:00Z");
  let s = `${d.getUTCDate()} ${t("meses")[d.getUTCMonth()]}`;
  if (conAnyo) s += ` ${d.getUTCFullYear()}`;
  if (conHora) s = `${t("dias")[d.getUTCDay()]} ${s}, ${String(d.getUTCHours()).padStart(2, "0")} UTC`;
  return s;
}
const fechaLarga = (iso) => fecha(iso, true, true);
const fechaCorta = (iso) => fecha(iso, false, false);
const fechaAnyo = (iso) => fecha(iso, true, false);
const lonTxt = (x) => (x < 0 ? `${-x}°${t("oeste")}` : `${x}°E`);
const revDe = (i) => S.rev[String(i)];
const pts = (n) => (n === 1 ? t("pt1") : t("ptn", { n }));
const nombreV = (v) => t("v_" + v);
const enIdioma = (x, k) => (IDIOMA === "en" && x[k + "_en"]) || x[k];

// ----------------------------------------------------------------------------------------- fuentes de datos
function fuenteServidor() {
  async function api(ruta, cuerpo) {
    const r = await fetch(ruta, cuerpo === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(cuerpo) });
    const j = await r.json();
    if (!r.ok || (j.error && !j.error_codigo)) { toast(t("error", { e: j.error || r.status }), 4000); throw new Error(j.error || r.status); }
    return j;
  }
  return {
    info: () => api("/api/info"),
    cola: (modo) => api("/api/cola?modo=" + modo).then((r) => r.indices),
    instante: (i) => api("/api/instante?i=" + i),
    linea: (i) => api(`/api/linea?i=${i}&dias=10`),
    revisiones: () => api("/api/revisiones").then((r) => r.revisiones),
    revisar: (indices, veredicto, nota) => api("/api/revisar", { indices, veredicto, nota }),
    deshacer: () => api("/api/deshacer", {}).then((r) => r.indices),
    estimaciones: () => api("/api/estimaciones"),
    trayectorias: (i) => api("/api/trayectorias?i=" + i),
    buscar: (txt) => api("/api/buscar?fecha=" + encodeURIComponent(txt)).then((r) => r.i),
  };
}

function fuenteDemo(cfg) {
  const base = cfg.datos || "datos/", q = cfg.v ? "?v=" + cfg.v : "";
  let M = null, campos = null, crit = null, tray = null;
  const clave = "bloqueos.demo.revisiones";
  let rev = {};
  const pila = [];
  try { rev = JSON.parse(localStorage.getItem(clave) || "{}"); } catch (e) { rev = {}; }
  const guardar = () => { try { localStorage.setItem(clave, JSON.stringify(rev)); } catch (e) { /* sin almacenamiento */ } };
  const b64 = (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
  async function cargar() {
    if (M) return;
    M = await fetch(base + "demo.json" + q).then((r) => r.json());
    campos = new Int16Array(await fetch(base + "campos.bin" + q).then((r) => r.arrayBuffer()));
    crit = b64(M.criterios_b64);
    M.t = M.iso.map((s) => Date.parse(s + ":00:00Z"));
  }
  const nlat = () => M.lat_mapa.length, nlon = () => M.lon_mapa.length;
  function campo(i, k) {                 // k = 0: Z500 (m), 1: anomalía (m)
    const n = nlat() * nlon(), o = (i * 2 + k) * n, out = [];
    for (let a = 0; a < nlat(); a++) {
      const f = new Array(nlon());
      for (let b = 0; b < nlon(); b++) f[b] = campos[o + a * nlon() + b] + (k === 0 ? M.z_desplazamiento : 0);
      out.push(f);
    }
    return out;
  }
  function catalogosEntre(ta, tb) {
    const out = {};
    for (const k of ["missouri", "grams", "literatura"]) out[k] = M.catalogos[k].filter((e) => Date.parse(e.fin + ":00Z") >= ta && Date.parse(e.ini + ":00Z") <= tb);
    return out;
  }
  return {
    info: async () => { await cargar(); return { ...M, colas: { ...M.colas, revisados: Object.keys(rev).length } }; },
    cola: async (modo) => {
      await cargar();
      const todo = [...Array(M.iso.length).keys()];
      if (modo === "bloqueados") return todo.filter((i) => M.regla[i] === "1");
      if (modo === "dudosos") return todo.filter((i) => M.dudoso[i] === "1");
      if (modo === "catalogo") return todo.filter((i) => M.discrepa[i] === "1");
      if (modo === "revisados") return Object.keys(rev).map(Number).sort((a, b) => a - b);
      return todo;
    },
    instante: async (i) => {
      await cargar();
      const nl0 = M.lat0.length, nn0 = M.lon0.length, c = [], bl = [];
      const conteo = { poca_extension: 0, anomalia_negativa: 0, corta: 0, bloqueado: 0 };
      const nombres = [null, "poca_extension", "anomalia_negativa", "corta", "bloqueado"];
      for (let a = 0; a < nl0; a++) {
        const f = [], g = [];
        for (let b = 0; b < nn0; b++) {
          const v = crit[(i * nl0 + a) * nn0 + b];
          f.push(v); g.push(v === 4 ? 1 : 0);
          if (v) conteo[nombres[v]]++;
        }
        c.push(f); bl.push(g);
      }
      const tt = M.t[i];
      return {
        i, iso: M.iso[i], nb: M.nb[i], dudoso: M.dudoso[i] === "1", z: campo(i, 0), anom: campo(i, 1), criterios: c, bloqueo: bl,
        dur_max: M.dur_max[i], conteo, catalogos: catalogosEntre(tt, tt), revision: rev[String(i)] || null,
        episodio: M.episodios.find(([a, b]) => a <= i && i <= b) || null, hay3d: (M.trayectorias || []).includes(i),
      };
    },
    linea: async (i) => {
      await cargar();
      const a = Math.max(0, i - 40), b = Math.min(M.iso.length - 1, i + 40), r = [];
      for (let k = a; k <= b; k++) r.push(rev[String(k)] ? rev[String(k)].veredicto : "");
      return {
        a, b, iso: M.iso.slice(a, b + 1), nb: M.nb.slice(a, b + 1), dudoso: [...M.dudoso.slice(a, b + 1)].map(Number), revision: r,
        catalogos: catalogosEntre(M.t[a], M.t[b]),
      };
    },
    revisiones: async () => ({ ...rev }),
    revisar: async (indices, veredicto, nota) => {
      const cambios = [];
      for (const i of indices) {
        const k = String(i), antes = rev[k] ? { ...rev[k] } : null, nuevo = { ...(antes || { veredicto: "", nota: "" }) };
        if (veredicto !== undefined && veredicto !== null) nuevo.veredicto = veredicto;
        if (nota !== undefined && nota !== null) nuevo.nota = nota;
        if (!nuevo.veredicto && !nuevo.nota) delete rev[k]; else rev[k] = nuevo;
        cambios.push([k, antes]);
      }
      pila.push(cambios); guardar();
      return { ok: true };
    },
    deshacer: async () => {
      const c = pila.pop();
      if (!c) return [];
      for (const [k, antes] of c) { if (antes) rev[k] = antes; else delete rev[k]; }
      guardar();
      return c.map(([k]) => Number(k));
    },
    estimaciones: async () => null,
    trayectorias: async (i) => {
      await cargar();
      const k = (M.trayectorias || []).indexOf(i);
      if (k < 0) return { error_codigo: "sin3d" };
      if (!tray) tray = new Int16Array(await fetch(base + "trayectorias.bin" + q).then((r) => r.arrayBuffer()));
      const nt = M.lat0.length * M.lon0.length, np_ = M.tray_puntos, lat = [], lon = [], bloqueado = [];
      for (let q = 0; q < nt; q++) {
        const la = [], lo = [];
        for (let h = 0; h < np_; h++) {
          const o = ((k * nt + q) * np_ + h) * 2;
          la.push(tray[o] === -32768 ? null : tray[o] / 100); lo.push(tray[o + 1] === -32768 ? null : tray[o + 1] / 100);
        }
        lat.push(la); lon.push(lo);
        bloqueado.push(crit[i * nt + q] === 4 ? 1 : 0);
      }
      return { lat, lon, bloqueado };
    },
    buscar: async (txt) => {
      await cargar();
      const s = txt.length === 10 ? txt + "T00" : txt;
      const x = Date.parse(s.slice(0, 13) + ":00:00Z");
      if (Number.isNaN(x)) throw new Error(txt);
      let mejor = 0;
      M.t.forEach((v, k) => { if (Math.abs(v - x) < Math.abs(M.t[mejor] - x)) mejor = k; });
      return mejor;
    },
  };
}
const F = DEMO ? fuenteDemo(DEMO) : fuenteServidor();

// ----------------------------------------------------------------------------------------- idioma
function aplicarIdioma() {
  document.documentElement.lang = IDIOMA;
  document.querySelectorAll("[data-i18n]").forEach((el) => { el.innerHTML = t(el.dataset.i18n); });
  document.querySelectorAll("[data-i18n-ph]").forEach((el) => { el.placeholder = t(el.dataset.i18nPh); });
  document.querySelectorAll("[data-i18n-title]").forEach((el) => { el.title = t(el.dataset.i18nTitle); });
  $("lang").textContent = IDIOMA === "es" ? "EN" : "ES";
  $("lang").title = IDIOMA === "es" ? "English (L)" : "Español (L)";
  document.title = t("titulo");
  const kbd = (k) => k.split(" ").map((x) => (x === "/" || x === "…" ? x : `<kbd>${x}</kbd>`)).join(" ");
  $("ayuda-tabla").innerHTML = t("ayuda_filas").map(([k, v]) => `<tr><td>${kbd(k)}</td><td>${v}</td></tr>`).join("");
  $("ayuda-guardado").innerHTML = DEMO ? t("ayuda_guardado_demo") : t("ayuda_guardado");
  if (DEMO) $("demo-txt").textContent = t("demo_aviso", { p: DEMO.periodo ? DEMO.periodo[IDIOMA] || DEMO.periodo.es : "" });
  if (S.info) {
    const a = S.info.iso[0].slice(0, 4), b = S.info.iso[S.info.iso.length - 1].slice(0, 4);
    $("version").textContent = "· " + t("version", { v: S.info.version, r: a === b ? a : `${a}–${b}` });
    pintarColas();
    if (S.i !== null) mostrar(S.i);
    if (S.modo === "muestra") actualizarMuestra();
  }
}
function cambiarIdioma() {
  IDIOMA = IDIOMA === "es" ? "en" : "es";
  try { localStorage.setItem("bloqueos.idioma", IDIOMA); } catch (e) { /* sin almacenamiento */ }
  aplicarIdioma();
}

// ----------------------------------------------------------------------------------------- arranque
async function iniciar() {
  S.capas = leerPref("capas", S.capas); S.avanzar = leerPref("avanzar", true);
  for (const k of ["anom", "iso", "crit", "tray"]) $("capa-" + k).checked = S.capas[k];
  $("avanzar").checked = S.avanzar;
  if (DEMO) {
    document.body.classList.add("demo");
    if (DEMO.repo) $("demo-repo").href = DEMO.repo;
    $("demo-cerrar").onclick = () => $("demo").remove();
  }
  aplicarIdioma();
  const [info, costas, rv] = await Promise.all([F.info(), fetch("costas.json").then((r) => r.json()), F.revisiones()]);
  S.info = info; S.costas = costas; S.rev = rv;
  if (DEMO && !(info.trayectorias || []).length) { S.capas.tray = false; $("capa-tray").parentElement.style.display = "none"; }
  info.iso.forEach((s, k) => S.idx.set(s, k));
  aplicarIdioma();
  await cambiarCola(leerPref("modo", "bloqueados"), leerPref("instante", null));
  enlazar();
  if (DEMO && !leerPref("ayuda_vista", false)) { $("ayuda").classList.remove("oculto"); guardarPref("ayuda_vista", true); }
}

function colasVisibles() { return COLAS.filter(([m]) => !(DEMO && m === "muestra")); }
function pintarColas() {
  $("colas").innerHTML = "";
  for (const [modo, tecla] of colasVisibles()) {
    const b = document.createElement("button");
    const n = modo === "revisados" ? Object.keys(S.rev).length : S.info.colas[modo];
    b.innerHTML = `${t("cola_" + modo)}<span class="n">${n !== undefined ? num(n) : ""}</span>`;
    b.title = t("cola_titulo", { c: t("cola_" + modo), k: tecla });
    b.className = modo === S.modo ? "activa" : "";
    b.onclick = () => cambiarCola(modo, S.i);
    $("colas").appendChild(b);
  }
}

async function cambiarCola(modo, instante) {
  stopPlay();
  if (!colasVisibles().some(([m]) => m === modo)) modo = "bloqueados";
  S.cola = await F.cola(modo);
  S.modo = modo; guardarPref("modo", modo);
  pintarColas();
  $("bloque-muestra").style.display = modo === "muestra" ? "" : "none";
  if (!S.cola.length) { S.pos = 0; toast(t("vacia")); return mostrar(S.i !== null ? S.i : 0); }
  let pos = 0;
  if (instante !== null && instante !== undefined) {
    const k = S.cola.indexOf(instante);
    if (k >= 0) pos = k;
    else if (modo !== "muestra") { pos = S.cola.findIndex((x) => x >= instante); if (pos < 0) pos = S.cola.length - 1; }
  }
  await ir(pos);
  if (modo === "muestra") actualizarMuestra();
}

// ----------------------------------------------------------------------------------------- navegación
async function ir(pos) {
  if (!S.cola.length) return;
  S.pos = Math.max(0, Math.min(S.cola.length - 1, pos));
  await mostrar(S.cola[S.pos]);
}
async function irInstante(i) {
  i = Math.max(0, Math.min(S.info.iso.length - 1, i));
  const k = S.cola.indexOf(i);
  if (k >= 0) S.pos = k;
  await mostrar(i);
}
function siguienteSinRevisar() {
  for (let k = S.pos + 1; k < S.cola.length; k++) if (!revDe(S.cola[k])) return ir(k);
  for (let k = 0; k <= S.pos; k++) if (!revDe(S.cola[k])) { toast(t("vuelta")); return ir(k); }
  toast(t("terminada"), 3000);
}
function episodio(dir) {
  const ep = S.info.episodios;
  if (dir > 0) { const e = ep.find(([a]) => a > S.i); if (e) return irInstante(e[0]); return toast(t("no_mas_ep")); }
  const actual = ep.findIndex(([a, b]) => a <= S.i && S.i <= b);
  let k = actual >= 0 ? (S.i > ep[actual][0] ? actual : actual - 1) : ep.findIndex(([a]) => a > S.i) - 1;
  if (k < 0 && actual < 0) k = ep.length - 1;
  if (k >= 0) return irInstante(ep[k][0]);
  toast(t("no_ep_antes"));
}

async function datosInstante(i) {
  if (S.cache.has(i)) return S.cache.get(i);
  const p = F.instante(i);
  S.cache.set(i, p);
  if (S.cache.size > 80) S.cache.delete(S.cache.keys().next().value);
  try { return await p; } catch (e) { S.cache.delete(i); throw e; }
}
function precargar() {
  for (let k = 1; k <= 3; k++) { const j = S.cola[S.pos + k]; if (j !== undefined && !S.cache.has(j)) datosInstante(j).catch(() => {}); }
}

let pidiendo = 0;
async function mostrar(i) {
  const yo = ++pidiendo;
  S.i = i; guardarPref("instante", i);
  $("cargando").textContent = t("cargando");
  let d;
  try { d = await datosInstante(i); } finally { if (yo === pidiendo) $("cargando").textContent = ""; }
  if (yo !== pidiendo) return;
  d.revision = revDe(i) || null;
  dibujarMapa(d);
  panel(d);
  linea(i);
  precargar();
  if (S.capas.tray) cargarTrayectorias(d);
}

// ----------------------------------------------------------------------------------------- mapa
function dibujarMapa(d) {
  const I = S.info, tr = [];
  if (d.error_z) $("cargando").innerHTML = `<span class="err">${t("falta_z")}</span>`;
  if (S.capas.anom && d.anom) tr.push({
    type: "heatmap", x: I.lon_mapa, y: I.lat_mapa, z: d.anom, zmin: -350, zmax: 350, zmid: 0, zsmooth: "best",
    colorscale: [[0, "#2c5aa0"], [0.25, "#7fa8d6"], [0.5, "#f7f7f7"], [0.75, "#e8907a"], [1, "#b2182b"]],
    colorbar: { title: { text: t("cb_anom"), font: { size: 11 } }, thickness: 11, len: 0.75, tickfont: { size: 10 } },
    hovertemplate: "%{x}°, %{y}°N<br>" + t("hover_anom") + "<extra></extra>",
  });
  if (S.capas.iso && d.z) tr.push({
    type: "contour", x: I.lon_mapa, y: I.lat_mapa, z: d.z, showscale: false, hoverinfo: "skip", showlegend: false, name: "Z500",
    contours: { coloring: "none", start: 4800, end: 6100, size: 80, showlabels: true, labelfont: { size: 9, color: "#333" } },
    line: { color: "#2b2b2b", width: 0.8 },
  });
  tr.push({ type: "scatter", mode: "lines", x: S.costas.lon, y: S.costas.lat, line: { color: "#555", width: 0.7 }, hoverinfo: "skip", showlegend: false });
  // zona bloqueada: relleno + contorno
  tr.push({
    type: "heatmap", x: I.lon0, y: I.lat0, z: d.bloqueo.map((f) => f.map((v) => (v ? 1 : null))), showscale: false, hoverinfo: "skip",
    colorscale: [[0, "rgba(214,0,170,0.33)"], [1, "rgba(214,0,170,0.33)"]],
  });
  if (d.nb > 0) tr.push({
    type: "contour", x: I.lon0, y: I.lat0, z: d.bloqueo, showscale: false, hoverinfo: "skip", name: t("leg_bloqueo"),
    contours: { start: 0.5, end: 0.5, size: 1, coloring: "none" }, line: { color: "#b0008e", width: 2.6 }, showlegend: true,
  });
  if (S.capas.crit) {
    const cats = [[1, "leg_ext", "#e1b000", "circle"], [2, "leg_anom", "#2f80ed", "circle"], [3, "leg_corta", "#f2994a", "diamond"]];
    for (const [c, clave, color, simb] of cats) {
      const x = [], y = [];
      d.criterios.forEach((f, a) => f.forEach((v, b) => { if (v === c) { x.push(I.lon0[b]); y.push(I.lat0[a]); } }));
      tr.push({ type: "scatter", mode: "markers", x, y, name: t(clave), marker: { color, size: 8, symbol: simb, line: { color: "#fff", width: 0.8 } },
        hovertemplate: `${t(clave)}<br>%{x}°, %{y}°N<extra></extra>` });
    }
  }
  const tj = S.tray.get(d.i);
  if (S.capas.tray && tj && !tj.error && !tj.error_codigo) {
    const capa = (bl) => {
      const x = [], y = [];
      tj.lat.forEach((la, k) => { if (!!tj.bloqueado[k] !== bl) return; x.push(...tj.lon[k], null); y.push(...la, null); });
      return { x, y };
    };
    const fuera = capa(false), dentro = capa(true);
    tr.push({ type: "scatter", mode: "lines", ...fuera, line: { color: "rgba(70,70,70,0.33)", width: 0.7 }, name: t("leg_tray"), hoverinfo: "skip" });
    if (dentro.x.length) tr.push({ type: "scatter", mode: "lines", ...dentro, line: { color: "#5b0050", width: 1.4 }, name: t("leg_tray_bl"), hoverinfo: "skip" });
  }
  const regla = d.nb > 0 ? t("r_bloqueo", { n: d.nb }) : t("r_sin");
  Plotly.react("mapa", tr, {
    title: { text: t("titulo_mapa", { f: fechaLarga(d.iso), r: regla }), font: { size: 14 }, x: 0.01, xanchor: "left" },
    xaxis: { range: [-70, 50], ticksuffix: "°", showgrid: false, zeroline: false, constrain: "domain" },
    yaxis: { range: [25, 80], ticksuffix: "°N", showgrid: false, zeroline: false, scaleanchor: "x", scaleratio: ESCALA_Y, constrain: "domain" },
    shapes: [{ type: "rect", x0: -30, x1: 30, y0: 30, y1: 65, line: { color: "#333", width: 1, dash: "dash" } }],
    margin: { l: 48, r: 8, t: 34, b: 28 }, legend: { orientation: "h", x: 0, y: -0.06, font: { size: 11 } },
    paper_bgcolor: "#fff", plot_bgcolor: "#fff", uirevision: "mapa", hovermode: "closest",
  }, { displaylogo: false, responsive: true, scrollZoom: true, modeBarButtonsToRemove: ["select2d", "lasso2d", "autoScale2d"] });
}

async function cargarTrayectorias(d) {
  if (!d.hay3d) { $("cargando").textContent = t("tray_no3d"); return; }
  if (S.tray.has(d.i)) return;
  $("cargando").textContent = t("tray_calc");
  try {
    const tj = await F.trayectorias(d.i);
    S.tray.set(d.i, tj);
    if (S.tray.size > 40) S.tray.delete(S.tray.keys().next().value);
    if (S.i === d.i) {
      $("cargando").textContent = tj.error_codigo === "sin3d" ? t("tray_no3d") : tj.error ? t("tray_err", { e: tj.error }) : "";
      dibujarMapa(d);
    }
  } catch (e) { $("cargando").textContent = ""; }
}

// ----------------------------------------------------------------------------------------- panel
function panel(d) {
  $("txt-fecha").textContent = fechaLarga(d.iso);
  const nombre = t("cola_" + S.modo);
  const enCola = S.cola[S.pos] === d.i ? t("en_cola", { p: num(S.pos + 1), n: num(S.cola.length), c: nombre }) : t("fuera_cola", { c: nombre });
  let ep = "";
  if (d.episodio) {
    const [a, b] = d.episodio;
    ep = t("episodio", { a: fechaCorta(S.info.iso[a]), b: fechaAnyo(S.info.iso[b]), d: Math.floor((d.i - a) / 4) + 1, n: Math.floor((b - a) / 4) + 1 });
  }
  $("txt-pos").textContent = enCola + ep;
  const r = $("txt-regla");
  if (d.nb > 0) {
    r.className = "regla si";
    const p = 100 * d.nb / 375;
    r.textContent = t("regla_si", { n: pts(d.nb), p: p < 1 ? "< 1" : Math.round(p), d: Math.round(d.dur_max / 4) });
  }
  else if (d.dudoso) { r.className = "regla casi"; r.textContent = t("regla_casi"); }
  else { r.className = "regla"; r.textContent = t("regla_no"); }
  const c = d.conteo, partes = [];
  if (c.corta) partes.push(t(c.corta === 1 ? "c_corta1" : "c_corta", { p: pts(c.corta) }));
  if (c.anomalia_negativa) partes.push(t("c_anom", { p: pts(c.anomalia_negativa) }));
  if (c.poca_extension) partes.push(t("c_ext", { p: pts(c.poca_extension) }));
  $("txt-criterios").textContent = partes.join(" · ");
  const v = d.revision;
  const tv = $("txt-veredicto");
  tv.textContent = v && v.veredicto ? nombreV(v.veredicto) : t("sin_revisar");
  tv.style.color = v && v.veredicto ? COLOR_V[v.veredicto] : "var(--tenue)";
  $("txt-nota").textContent = v && v.nota ? "“" + v.nota + "”" : "";
  document.querySelectorAll(".v").forEach((b) => b.classList.toggle("elegido", !!(v && b.dataset.v === v.veredicto)));
  $("n-racha").textContent = `(${racha().length})`;
  catalogos(d.catalogos);
  progreso();
}

function catalogos(c) {
  const out = [];
  for (const m of c.missouri) {
    const txt = t("missouri", { a: fechaCorta(m.ini), b: fechaAnyo(m.fin), d: m.dias, lon: lonTxt(m.lon), lat: m.lat, bi: m.BI });
    const k = txt.indexOf(":") + 1;
    out.push(`<div class="c"><span class="fuente">${txt.slice(0, k)}</span>${txt.slice(k)}</div>`);
  }
  for (const g of c.grams) out.push(`<div class="c"><span class="fuente" style="color:${COLOR_GRAMS[g.regimen] || "#333"}">Grams:</span> ${t("grams", { n: t("grams_" + g.regimen), a: fechaCorta(g.ini), b: fechaAnyo(g.fin), m: fechaCorta(g.max) })}</div>`);
  for (const l of c.literatura) out.push(`<div class="c"><span class="fuente">${t("lit")}:</span> ${t("literatura", { e: enIdioma(l, "episodio"), x: enIdioma(l, "extremo"), r: l.referencias })}</div>`);
  $("txt-catalogos").innerHTML = out.length ? out.join("") : `<span class="tenue">${t("ninguno")}</span>`;
}

function progreso() {
  let hechos = 0;
  for (const j of S.cola) if (revDe(j)) hechos++;
  const n = S.cola.length || 1;
  $("barra-prog").style.width = (100 * hechos / n) + "%";
  $("txt-prog").textContent = t("prog", { h: num(hechos), n: num(S.cola.length) });
  const cuenta = {};
  for (const r of Object.values(S.rev)) if (r.veredicto) cuenta[r.veredicto] = (cuenta[r.veredicto] || 0) + 1;
  $("txt-resumen").textContent = t("total", { n: num(Object.keys(S.rev).length) }) + " · " + VEREDICTOS.map((k) => `${nombreV(k).toLowerCase()} ${cuenta[k] || 0}`).join(" · ");
}

async function actualizarMuestra() {
  const e = await F.estimaciones().catch(() => null);
  if (!e) { $("txt-muestra").textContent = "—"; return; }
  const r = e.revisados, o = e.objetivo;
  const fmt = (x, txt) => (x ? `<b>${Math.round(100 * x[0])} %</b> (${t("entre", { a: Math.round(100 * x[1]), b: Math.round(100 * x[2]) })}) ${txt}` : t("sin_datos"));
  $("txt-muestra").innerHTML =
    t("muestra_rev", { a: r[0], oa: o[0], b: r[1], ob: o[1], c: r[2], oc: o[2] }) + "<br>" +
    `${t("precision")}: ${fmt(e.precision, t("precision_txt"))}.<br>` +
    `${t("exhaust")}: ${fmt(e.exhaustividad, t("exhaust_txt"))}.<br>` +
    `${t("zona")}: ${fmt(e.zona_bien, t("zona_txt"))}.`;
}

// ----------------------------------------------------------------------------------------- línea de tiempo
async function linea(i) {
  const L = await F.linea(i);
  if (S.i !== i) return;
  const x = L.iso.map((s) => s + ":00"), tr = [];
  const fr = L.nb.map((v) => v / 375), m = Math.max(0.02, ...fr);
  const cuando = L.iso.map((s) => `${fechaCorta(s)}, ${s.slice(11, 13)} UTC`);
  const marcas = L.iso.map((s, k) => k).filter((k) => L.iso[k].endsWith("T00") && (L.a + k) % 12 === 0);
  tr.push({ type: "bar", x, y: fr, customdata: cuando, marker: { color: "rgba(214,0,170,0.6)" }, hovertemplate: "%{customdata}<br>" + t("lt_frac") + "<extra></extra>" });
  tr.push({ type: "bar", x, y: L.dudoso.map((v, k) => (v && !L.nb[k] ? m * 0.08 : 0)), marker: { color: "rgba(242,153,74,0.85)" },
    customdata: cuando, hovertemplate: "%{customdata}<br>" + t("lt_dudoso") + "<extra></extra>" });
  const vx = [], vy = [], vc = [], vt = [];
  L.revision.forEach((v, k) => { if (v) { vx.push(x[k]); vy.push(m * 1.12); vc.push(COLOR_V[v]); vt.push(nombreV(v)); } });
  tr.push({ type: "scatter", mode: "markers", x: vx, y: vy, marker: { color: vc, size: 7, symbol: "square" }, text: vt, hovertemplate: "%{text}<extra></extra>" });
  const seg = (lista, yv, color, txt) => {
    const sx = [], sy = [], st = [];
    for (const e of lista) { sx.push(e.ini, e.fin, null); sy.push(yv, yv, null); st.push(txt(e), txt(e), null); }
    if (sx.length) tr.push({ type: "scatter", mode: "lines", x: sx, y: sy, yaxis: "y2", text: st, line: { color, width: 7 }, hovertemplate: "%{text}<extra></extra>" });
  };
  seg(L.catalogos.missouri, 2.5, "#444", (e) => `Missouri: ${lonTxt(e.lon)} ${e.lat}°N, BI ${e.BI}`);
  for (const reg of Object.keys(COLOR_GRAMS)) seg(L.catalogos.grams.filter((g) => g.regimen === reg), 1.5, COLOR_GRAMS[reg], () => "Grams: " + t("grams_" + reg));
  seg(L.catalogos.literatura, 0.5, "#27ae60", (e) => enIdioma(e, "episodio") + ": " + enIdioma(e, "extremo"));
  const xi = S.info.iso[i] + ":00";
  Plotly.react("linea", tr, {
    barmode: "overlay", bargap: 0, showlegend: false, hovermode: "closest", margin: { l: 58, r: 8, t: 6, b: 24 },
    xaxis: { range: [x[0], x[x.length - 1]], type: "date", tickvals: marcas.map((k) => x[k]), ticktext: marcas.map((k) => fechaCorta(L.iso[k])), showgrid: false, anchor: "y2" },
    yaxis: { domain: [0.42, 1], range: [0, m * 1.25], tickformat: ".0%", nticks: 3, tickfont: { size: 10 }, showgrid: false, zeroline: true, title: { text: t("lt_regla"), font: { size: 10 } } },
    yaxis2: { domain: [0, 0.36], range: [0, 3], tickvals: [0.5, 1.5, 2.5], ticktext: [t("lt_lit"), "Grams", "Missouri"], tickfont: { size: 10 }, showgrid: false, zeroline: false },
    shapes: [{ type: "line", x0: xi, x1: xi, yref: "paper", y0: 0, y1: 1, line: { color: "#111", width: 1.5 } }],
    paper_bgcolor: "#fff", plot_bgcolor: "#fff",
  }, { displaylogo: false, responsive: true, displayModeBar: false });
  const el = $("linea");
  if (!el._clic) {
    el._clic = true;
    el.on("plotly_click", (ev) => {
      const p = ev.points[0];
      if (!p || p.x === undefined) return;
      const k = S.idx.get(String(p.x).slice(0, 13).replace(" ", "T"));
      if (k !== undefined) irInstante(k);
    });
  }
}

// ----------------------------------------------------------------------------------------- revisar
function racha() {
  if (S.i === null || !S.info) return [];
  const reg = S.info.regla, est = reg[S.i], out = [];
  for (let j = S.i; j < reg.length && reg[j] === est; j++) { if (revDe(j) && j !== S.i) break; if (!revDe(j)) out.push(j); }
  return out;
}
async function veredicto(v, indices) {
  indices = indices || [S.i];
  await F.revisar(indices, v);
  for (const j of indices) {
    const k = String(j), r = revDe(j);
    if (v) S.rev[k] = { veredicto: v, nota: (r || {}).nota || "" };
    else if (r && r.nota) S.rev[k] = { ...r, veredicto: "" };
    else delete S.rev[k];
  }
  toast(indices.length > 1 ? t("n_inst", { n: indices.length, v: nombreV(v) }) : (v ? t("guardado", { v: nombreV(v) }) : t("quitado")));
  pintarColas();
  if (S.modo === "muestra") actualizarMuestra();
  if (S.avanzar && v) {
    if (indices.length > 1) { const ult = Math.max(...indices); const k = S.cola.findIndex((x) => x > ult && !revDe(x)); if (k >= 0) return ir(k); }
    return siguienteSinRevisar();
  }
  mostrar(S.i);
}
async function aceptarRacha() {
  const r = racha();
  if (!r.length) return toast(t("sin_racha"));
  if (r.length > 40 && !confirm(t("confirmar_racha", { n: r.length, a: fechaAnyo(S.info.iso[r[0]]), b: fechaAnyo(S.info.iso[r[r.length - 1]]) }))) return;
  await veredicto("correcto", r);
}
async function nota() {
  const actual = (revDe(S.i) || {}).nota || "";
  const txt = prompt(t("nota_para", { f: fechaLarga(S.info.iso[S.i]) }), actual);
  if (txt === null) return;
  await F.revisar([S.i], null, txt);
  const r = { ...(revDe(S.i) || { veredicto: "", nota: "" }), nota: txt };
  if (r.veredicto || r.nota) S.rev[String(S.i)] = r; else delete S.rev[String(S.i)];
  toast(t("nota_guardada"));
  mostrar(S.i);
}
async function deshacer() {
  const ind = await F.deshacer();
  if (!ind.length) return toast(t("nada_deshacer"));
  S.rev = await F.revisiones();
  toast(ind.length > 1 ? t("deshechos", { n: ind.length }) : t("deshecho"));
  pintarColas();
  irInstante(ind[0]);
}

// ----------------------------------------------------------------------------------------- reproducir y teclado
function stopPlay() { if (S.play) { clearInterval(S.play); S.play = null; toast(t("pausa")); } }
function togglePlay() {
  if (S.play) return stopPlay();
  toast(t("reproduciendo"));
  S.play = setInterval(() => { if (S.pos >= S.cola.length - 1) return stopPlay(); ir(S.pos + 1); }, 450);
}
function capa(k, valor) {
  S.capas[k] = valor === undefined ? !S.capas[k] : valor;
  $("capa-" + k).checked = S.capas[k];
  guardarPref("capas", S.capas);
  if (S.i !== null) datosInstante(S.i).then((d) => { dibujarMapa(d); if (k === "tray" && S.capas.tray) cargarTrayectorias(d); });
}

function enlazar() {
  document.querySelectorAll(".v").forEach((b) => (b.onclick = () => veredicto(b.dataset.v)));
  $("btn-racha").onclick = aceptarRacha; $("btn-nota").onclick = nota; $("btn-deshacer").onclick = deshacer;
  $("btn-borrar").onclick = () => veredicto("");
  for (const k of ["anom", "iso", "crit", "tray"]) $("capa-" + k).onchange = (e) => capa(k, e.target.checked);
  $("avanzar").onchange = (e) => { S.avanzar = e.target.checked; guardarPref("avanzar", S.avanzar); };
  $("btn-ayuda").onclick = () => $("ayuda").classList.toggle("oculto");
  $("cerrar-ayuda").onclick = () => $("ayuda").classList.add("oculto");
  $("lang").onclick = cambiarIdioma;
  $("fecha").addEventListener("keydown", async (e) => {
    if (e.key === "Enter") {
      const txt = e.target.value.trim().replace(" ", "T");
      if (!txt) return;
      try { const i = await F.buscar(txt); e.target.blur(); irInstante(i); } catch (err) { toast(t("error", { e: txt })); }
    } else if (e.key === "Escape") e.target.blur();
  });
  document.addEventListener("keydown", (e) => {
    if (e.target.tagName === "INPUT" || e.metaKey || e.ctrlKey || e.altKey) return;
    const k = e.key, may = e.shiftKey;
    const acciones = {
      ArrowRight: () => (may ? irInstante(S.i + 4) : ir(S.pos + 1)),
      ArrowLeft: () => (may ? irInstante(S.i - 4) : ir(S.pos - 1)),
      Enter: siguienteSinRevisar, PageDown: () => episodio(1), PageUp: () => episodio(-1),
      "1": () => (may ? aceptarRacha() : veredicto("correcto")), "!": aceptarRacha,
      "2": () => veredicto("falso_positivo"), "3": () => veredicto("falso_negativo"),
      "4": () => veredicto("zona_mal"), "5": () => veredicto("dudoso"), "0": () => veredicto(""),
      z: deshacer, Z: deshacer, n: nota, N: nota, " ": togglePlay, l: cambiarIdioma, L: cambiarIdioma,
      a: () => capa("anom"), A: () => capa("anom"), i: () => capa("iso"), I: () => capa("iso"),
      c: () => capa("crit"), C: () => capa("crit"), t: () => capa("tray"), T: () => capa("tray"),
      f: () => $("fecha").focus(), F: () => $("fecha").focus(), "?": () => $("ayuda").classList.toggle("oculto"),
      Escape: () => $("ayuda").classList.add("oculto"),
    };
    for (const [modo, tecla] of colasVisibles()) acciones[tecla] = acciones[tecla.toLowerCase()] = () => cambiarCola(modo, S.i);
    const f = acciones[k];
    if (f) { e.preventDefault(); f(); }
  });
  window.addEventListener("resize", () => { Plotly.Plots.resize("mapa"); Plotly.Plots.resize("linea"); });
}

iniciar().catch((e) => { document.body.insertAdjacentHTML("afterbegin", `<p class="err" style="padding:10px">${t("no_arranca", { e })}</p>`); });
