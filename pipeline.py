"""Hoja topográfica 1:50 000 (GeoPDF) -> carpeta del visor 3D «terreno de papel».

    from pipeline import preparar
    carpeta = preparar("Jarabacoa", salida="visor_jarabacoa")          # busca y descarga la hoja en la PCL (UT Austin)
    carpeta = preparar(pdf="mi_hoja.pdf", titulo="Mi lugar", salida="visor")   # o con tu propio GeoPDF

La carpeta resultante (index.html, datos.json, dem.png, topo1988.jpg, actual.jpg) es estática: se sirve tal cual (GitHub Pages)
y es la que lee html_unico.py para crear el visor de un solo archivo.
"""
import os, io, re, json, math, shutil, zipfile, urllib.request
import numpy as np, cv2, rasterio, httpx
from PIL import Image
from pyproj import Transformer
import catalogo_utexas as cat
from georef_hoja import georef

Image.MAX_IMAGE_PIXELS = None
AQUI = os.path.dirname(os.path.abspath(__file__))
UTM = 32619
FCODES = {"MT", "MTS", "PK", "PKS", "HLL", "HLLS", "RDGE", "SPUR"}   # montañas, picos, lomas, cordilleras
FC_PICOS = {"PK", "PKS"}                                             # el resto de FCODES cuenta como «montañas»


# ----------------------------------------------------------------------------- DEM
def _tile_xy(lon, lat, z):
    n = 2 ** z; return (lon + 180) / 360 * n, (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n


def dem_terrarium(b, res=30.0, z=13):
    """DEM AWS Terrarium (SRTM/otros) remuestreado a la rejilla UTM 19N/WGS84 del recorte b=(izq, abajo, der, arriba)."""
    T = Transformer.from_crs(UTM, 4326, always_xy=True)
    lon0, lat0 = T.transform(b[0], b[1]); lon1, lat1 = T.transform(b[2], b[3])
    xs = [_tile_xy(lon, lat, z) for lon in (lon0, lon1) for lat in (lat0, lat1)]
    tx0, tx1 = int(min(x for x, _ in xs)) - 1, int(max(x for x, _ in xs)) + 1
    ty0, ty1 = int(min(y for _, y in xs)) - 1, int(max(y for _, y in xs)) + 1
    mos = np.zeros(((ty1 - ty0 + 1) * 256, (tx1 - tx0 + 1) * 256), np.float32)
    with httpx.Client(timeout=60, follow_redirects=True) as c:
        for tx in range(tx0, tx1 + 1):
            for ty in range(ty0, ty1 + 1):
                r = c.get(f"https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{tx}/{ty}.png"); r.raise_for_status()
                a = np.asarray(Image.open(io.BytesIO(r.content)).convert("RGB"), np.float32)
                mos[(ty - ty0) * 256:(ty - ty0 + 1) * 256, (tx - tx0) * 256:(tx - tx0 + 1) * 256] = a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768
    w, h = int(round((b[2] - b[0]) / res)), int(round((b[3] - b[1]) / res))
    gx, gy = np.meshgrid(b[0] + (np.arange(w) + .5) * (b[2] - b[0]) / w, b[3] - (np.arange(h) + .5) * (b[3] - b[1]) / h)
    lon, lat = T.transform(gx, gy); n = 2 ** z
    fx = ((lon + 180) / 360 * n - tx0) * 256 - .5
    fy = ((1 - np.arcsinh(np.tan(np.radians(lat))) / np.pi) / 2 * n - ty0) * 256 - .5
    return cv2.remap(mos, fx.astype(np.float32), fy.astype(np.float32), cv2.INTER_CUBIC).astype(np.float32)


def _abrir_gem15(url, trabajo):
    """COG remoto por /vsicurl/; si no se puede leer, baja la celda (~220 MB) al disco de trabajo."""
    import gem15
    try:
        d = rasterio.open("/vsicurl/" + url); d.read(1, window=((0, 1), (0, 1))); return d
    except Exception as e:
        print("  lectura remota no disponible (", repr(e)[:70], "): se baja la celda"); return rasterio.open(gem15.descargar(url, os.path.join(trabajo, "gem15")))


_SIN_DATO = {}                                                       # celdas sin dato del último GEM-15 (el mar), para las olas


def dem_gem15(b, res=30.0, trabajo="trabajo"):
    """DTM de 15 m de Google (GEM-15, CC BY 4.0, alturas ortométricas EGM96) en la rejilla UTM 19N del recorte b=(izq, abajo, der, arriba).
    Lee solo la ventana de la hoja de las celdas de 1° del bucket público. Con res > 15 promedia (sin ruido); píxeles sin dato se rellenan con el vecino."""
    import gem15
    from rasterio.warp import reproject, Resampling
    from rasterio.transform import from_origin
    from scipy import ndimage as ndi
    T = Transformer.from_crs(UTM, 4326, always_xy=True)
    ll = [T.transform(x, y) for x in (b[0], b[2]) for y in (b[1], b[3])]
    bbox = (min(p[0] for p in ll) - 0.001, min(p[1] for p in ll) - 0.001, max(p[0] for p in ll) + 0.001, max(p[1] for p in ll) + 0.001)
    urls = gem15.fuentes(bbox); print("  GEM-15 (Google):", ", ".join(u.split("/gem-15/")[1] for u in urls))
    w, h = int(round((b[2] - b[0]) / res)), int(round((b[3] - b[1]) / res)); tf = from_origin(b[0], b[3], (b[2] - b[0]) / w, (b[3] - b[1]) / h)
    z = np.full((h, w), np.nan, np.float32); metodo = Resampling.average if res > 15 else Resampling.cubic
    for u in urls:
        zi = np.full((h, w), np.nan, np.float32)
        with _abrir_gem15(u, trabajo) as s:
            reproject(rasterio.band(s, 1), zi, dst_transform=tf, dst_crs=f"EPSG:{UTM}", resampling=metodo, src_nodata=(np.nan if s.nodata is None else s.nodata), dst_nodata=np.nan)
        z = np.where(np.isnan(z), zi, z)
    z[(z < -200) | (z > 4000)] = np.nan
    if np.isnan(z).all(): raise RuntimeError("GEM-15 no cubre la hoja (todo sin dato)")
    _SIN_DATO["m"] = np.isnan(z)
    if np.isnan(z).any(): z = z[tuple(ndi.distance_transform_edt(np.isnan(z), return_distances=False, return_indices=True))]
    return z.astype(np.float32)


# ----------------------------------------------------------------------------- textura de la hoja
def textura_hoja(tif, ancho=6144, realce=0.65):
    """Recorta el marco de la hoja (sin márgenes) y devuelve (imagen RGB, límites UTM del recorte)."""
    with rasterio.open(tif) as s:
        a = s.read(); T = s.transform; res = T.a
    rgb = np.moveaxis(a[:3], 0, 2); m = a[3] > 0; h, w = m.shape
    def valido(i): return m[i:h - i, i].all() and m[i:h - i, w - 1 - i].all() and m[i, i:w - i].all() and m[h - 1 - i, i:w - i].all()
    i = 0
    while not valido(i): i += 1
    i += int(round(20 / res))                                       # ~20 m de holgura hacia dentro
    crop = rgb[i:h - i, i:w - i]
    izq, arr = T.c + i * res, T.f - i * res
    b = (izq, arr - crop.shape[0] * res, izq + crop.shape[1] * res, arr)
    alto = int(round(ancho * crop.shape[0] / crop.shape[1]))
    out = cv2.resize(crop, (ancho, alto), interpolation=cv2.INTER_CUBIC)
    if realce:
        lab = cv2.cvtColor(out, cv2.COLOR_RGB2LAB); L = lab[..., 0].astype(np.float32)
        lab[..., 0] = np.clip(L + realce * (L - cv2.GaussianBlur(L, (0, 0), 1.6)), 0, 255).astype(np.uint8); out = cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)
    return out, b


# ----------------------------------------------------------------------------- imagen «actual» (tinte hipsométrico + sombras + curvas)
_PAL = [(0.00, (0.45, 0.68, 0.36)), (0.20, (0.80, 0.85, 0.45)), (0.40, (0.97, 0.88, 0.55)), (0.65, (0.96, 0.62, 0.28)), (0.85, (0.85, 0.42, 0.16)), (1.00, (0.60, 0.28, 0.12))]


def imagen_actual(dem, res, ancho=3072):
    h, w = dem.shape; alto = int(round(ancho * h / w))
    z = cv2.resize(dem, (ancho, alto), interpolation=cv2.INTER_CUBIC); z = cv2.GaussianBlur(z, (0, 0), 1.2)
    t = np.clip((z - z.min()) / max(np.ptp(z), 1), 0, 1); xs, cols = [p[0] for p in _PAL], np.array([p[1] for p in _PAL])
    rgb = np.stack([np.interp(t, xs, cols[:, k]) for k in range(3)], -1)
    px = res * w / ancho                                             # metros por píxel
    gy, gx = np.gradient(z, px); az, el = math.radians(315), math.radians(42)
    hs = np.clip(math.sin(el) + math.cos(el) * (-gx * math.sin(az) - gy * math.cos(az)) / np.sqrt(1 + gx ** 2 + gy ** 2) * 1.0, 0, 1)
    hs = 0.5 + 0.6 * (hs - np.median(hs)) + 0.0
    rgb = np.clip(rgb * (0.80 + 0.30 * np.clip(hs, 0, 1))[..., None] * 1.05, 0, 1)
    paso = 50 if np.ptp(z) < 700 else 100 if np.ptp(z) < 1600 else 200
    k = np.floor(z / paso); lin = np.zeros(z.shape, np.float32)
    lin[:, 1:] = np.maximum(lin[:, 1:], (k[:, 1:] != k[:, :-1])); lin[1:, :] = np.maximum(lin[1:, :], (k[1:, :] != k[:-1, :]))
    lin = cv2.GaussianBlur(lin, (0, 0), 0.8); rgb = rgb * (1 - 0.35 * np.clip(lin * 1.6, 0, 1))[..., None]
    return (rgb * 255).astype(np.uint8)


# ----------------------------------------------------------------------------- nombres de cumbres (GeoNames)
def leer_geonames(cache="DO.txt"):
    if not os.path.exists(cache):
        raw = urllib.request.urlopen(urllib.request.Request("https://download.geonames.org/export/dump/DO.zip", headers={"User-Agent": "curl/8.5.0"}), timeout=120).read()
        with zipfile.ZipFile(io.BytesIO(raw)) as zf: open(cache, "wb").write(zf.read("DO.txt"))
    filas = []
    for ln in open(cache, encoding="utf-8"):
        c = ln.rstrip("\n").split("\t")
        if len(c) > 7 and c[6] == "T" and c[7] in FCODES: filas.append((c[1], float(c[4]), float(c[5]), c[7]))
    return filas


def leer_geonames_pueblos(cache="DO.txt"):
    """Lugares poblados de GeoNames (fclass P): (nombre, lat, lon, fcode, población)."""
    if not os.path.exists(cache): leer_geonames(cache)
    filas = []
    for ln in open(cache, encoding="utf-8"):
        c = ln.rstrip("\n").split("\t")
        if len(c) > 14 and c[6] == "P":
            try: pop = int(c[14] or 0)
            except ValueError: pop = 0
            filas.append((c[1], float(c[4]), float(c[5]), c[7], pop))
    return filas


def elegir_picos(dem, b, nombres, n=18, sep_km=1.7, extras=None, excluir=(), margen=0.02, alturas=None, renombrar=None):
    """Une GeoNames y `extras` ([{'n','lon','lat'|'u','v','z'?,'s'?}]), toma la altura del DEM (máx. en 3×3) y elige n cumbres separadas ≥ sep_km."""
    h, w = dem.shape; T = Transformer.from_crs(4326, UTM, always_xy=True); W_m, H_m = b[2] - b[0], b[3] - b[1]; cand = []
    propios = {e["n"] for e in (extras or [])}                       # un nombre dado en `extras` reemplaza al de GeoNames
    for nom, lat, lon, fc in nombres:
        if nom in propios: continue
        x, y = T.transform(lon, lat); u, v = (x - b[0]) / W_m, (b[3] - y) / H_m
        if margen < u < 1 - margen and margen < v < 1 - margen and nom not in excluir: cand.append(dict(n=nom, u=u, v=v, s="DEM", fc=fc))
    for e in extras or []:
        if "u" in e: u, v = e["u"], e["v"]
        else:
            x, y = T.transform(e["lon"], e["lat"]); u, v = (x - b[0]) / W_m, (b[3] - y) / H_m
        cand.append(dict(n=e["n"], u=u, v=v, s=e.get("s", "DEM"), z=e.get("z"), fc="X", fijo=True))
    for c in cand:
        j, i = int(round(c["v"] * (h - 1))), int(round(c["u"] * (w - 1)))
        win = dem[max(0, j - 1):j + 2, max(0, i - 1):i + 2]; c["zdem"] = float(win.max()); c["z"] = int(round(c["z"] if c.get("z") else c["zdem"]))
        if renombrar and c["n"] in renombrar: c["n"] = renombrar[c["n"]]
        if alturas and c["n"] in alturas: c["z"], c["s"] = int(alturas[c["n"]]), "hoja"          # cota leída en la hoja impresa
    prio = lambda c: c.get("fijo", False) or c["s"] == "hoja"                                             # verificadas en la hoja: siempre entran, sin separación mínima
    cand.sort(key=lambda c: (not prio(c), -c["z"])); out = []
    for c in cand:
        if len(out) >= n and not prio(c): break
        if prio(c) or all(math.hypot((c["u"] - o["u"]) * W_m, (c["v"] - o["v"]) * H_m) / 1000 >= sep_km for o in out): out.append(c)
    return sorted(out, key=lambda c: -c["z"])


# ----------------------------------------------------------------------------- pueblos y ríos (OpenStreetMap vía Overpass)
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter", "https://overpass.private.coffee/api/interpreter"]
_RANGO_LUGAR = {"city": 1, "town": 2, "village": 3, "suburb": 4, "hamlet": 4}


def leer_osm(b, cache):
    """Ríos/arroyos con nombre y lugares poblados dentro del recorte b (UTM). Se guarda en `cache` para no repetir la consulta."""
    if os.path.exists(cache): return json.load(open(cache, encoding="utf-8"))
    T = Transformer.from_crs(UTM, 4326, always_xy=True)
    pts = [T.transform(x, y) for x in (b[0], b[2]) for y in (b[1], b[3])]
    bb = f"{min(p[1] for p in pts):.5f},{min(p[0] for p in pts):.5f},{max(p[1] for p in pts):.5f},{max(p[0] for p in pts):.5f}"
    q = ('[out:json][timeout:120];(way["waterway"~"^(river|stream|canal)$"]["name"](%s);'
         'node["place"~"^(city|town|village|hamlet|suburb)$"]["name"](%s););out geom tags;' % (bb, bb))
    for url in OVERPASS:
        try:
            r = httpx.post(url, data={"data": q}, timeout=240, headers={"User-Agent": "terreno-papel/1.0"}); r.raise_for_status()
            d = r.json()
            if "elements" in d:
                json.dump(d, open(cache, "w", encoding="utf-8")); return d
        except Exception as e: print(f"  (Overpass {url.split('/')[2]}: {type(e).__name__})")
    return None


def _norm(t):
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(ch) != "Mn").replace("rio ", "").strip()


def _a_uv(b):
    T = Transformer.from_crs(4326, UTM, always_xy=True); W_m, H_m = b[2] - b[0], b[3] - b[1]
    def f(lat, lon): x, y = T.transform(lon, lat); return (x - b[0]) / W_m, (b[3] - y) / H_m
    return f


def elegir_pueblos(osm, b, n=10, sep_km=1.2, excluir=(), extras=None, margen=0.03, geo=None, rios=None, incluir=(), renombrar=None):
    """Los n lugares poblados más importantes: ciudad > pueblo > villa > paraje; dentro de cada rango, mayor población y con ficha en Wikipedia/Wikidata primero."""
    f = _a_uv(b); W_m, H_m = b[2] - b[0], b[3] - b[1]; c = []
    for e in (osm or {}).get("elements", []):
        t = e.get("tags", {})
        if e["type"] != "node" or "place" not in t or not t.get("name") or t["name"] in excluir: continue
        u, v = f(e["lat"], e["lon"])
        mg = 0.005 if _RANGO_LUGAR.get(t["place"], 4) <= 2 else margen            # ciudades y pueblos grandes se aceptan casi en el borde de la hoja
        if not (mg < u < 1 - mg and mg < v < 1 - mg): continue
        try: pop = int(str(t.get("population", "0")).replace(" ", "").replace(",", ""))
        except ValueError: pop = 0
        c.append(dict(n=t["name"], u=u, v=v, c=_RANGO_LUGAR.get(t["place"], 4), pop=pop, wk=int("wikidata" in t or "wikipedia" in t)))
    vistos = {_norm(p["n"]) for p in c}                                      # GeoNames completa lo que OSM no tenga (sin repetir nombres)
    _rg = {"PPLA": 2, "PPLA2": 2, "PPLA3": 3, "PPLA4": 3, "PPLC": 1}
    for nom, lat, lon, fc, pop in geo or []:
        if nom in excluir or _norm(nom) in vistos or re.match(r"^(Arroyo|Río|Rio|Cañada|Loma|Alto|Pico)\b", nom): continue
        u, v = f(lat, lon)
        if margen < u < 1 - margen and margen < v < 1 - margen: c.append(dict(n=nom, u=u, v=v, c=_rg.get(fc, 4), pop=pop, wk=0)); vistos.add(_norm(nom))
    for x in extras or []:
        u, v = ((x["u"], x["v"]) if "u" in x else f(x["lat"], x["lon"]))
        c.append(dict(n=x["n"], u=u, v=v, c=x.get("c", 3), pop=10 ** 9, wk=1))
    segs = [(np.array(r[i]) * [W_m, H_m], np.array(r[i + 1]) * [W_m, H_m]) for rio in rios or [] for r in rio["l"] for i in range(len(r) - 1)]
    def dist_rio(p):                                                         # los poblados menores se ordenan por cercanía a un río principal
        if not segs: return 0.0
        q = np.array([p["u"] * W_m, p["v"] * H_m]); m = 1e9
        for a_, b_ in segs:
            d = b_ - a_; t = np.clip(np.dot(q - a_, d) / max(np.dot(d, d), 1e-9), 0, 1); m = min(m, float(np.hypot(*(a_ + t * d - q))))
        return m
    for p in c: p["dr"] = dist_rio(p) if p["c"] >= 4 else 0.0
    c.sort(key=lambda p: (p["n"] not in incluir, p["c"], -p["pop"], -p["wk"], round(p["dr"] / 500), p["n"])); out = []         # `incluir`: nombres confirmados en la hoja impresa, van primero
    for p in c:
        if len(out) >= n: break
        if all(math.hypot((p["u"] - o["u"]) * W_m, (p["v"] - o["v"]) * H_m) / 1000 >= sep_km for o in out) and all(p["n"] != o["n"] for o in out): out.append(p)
    return [dict(n=(renombrar or {}).get(p["n"], p["n"]), u=round(p["u"], 4), v=round(p["v"], 4), c=p["c"]) for p in out]


def elegir_rios(osm, b, n=7, excluir=(), min_rio_km=2.5, min_arroyo_km=7.0, tol_m=14.0):
    """Los n ríos principales (waterway=river) y, si faltan, los arroyos con nombre más largos. Devuelve líneas en (u,v) recortadas al marco de la hoja."""
    f = _a_uv(b); W_m, H_m = b[2] - b[0], b[3] - b[1]; por = {}
    for e in (osm or {}).get("elements", []):
        t = e.get("tags", {})
        if e["type"] != "way" or "waterway" not in t or not t.get("name") or t["name"] in excluir or "geometry" not in e: continue
        nm = re.sub(r"^Rio\b", "Río", t["name"].strip())                       # «Rio» y «Río» son el mismo río; las líneas del mismo nombre se unen
        uv = [f(p["lat"], p["lon"]) for p in e["geometry"]]; run = []
        for p in uv + [None]:                                                   # corta la línea donde sale del marco
            if p is not None and 0 <= p[0] <= 1 and 0 <= p[1] <= 1: run.append(p)
            else:
                if len(run) > 1: por.setdefault(nm, dict(rio=False, runs=[]))["runs"].append(run)
                run = []
        if nm in por and t["waterway"] in ("river", "canal"): por[nm]["rio"] = True
    res = []
    for nom, d in por.items():
        runs = []; tot = 0.0
        for r in d["runs"]:
            m = np.array([[p[0] * W_m, p[1] * H_m] for p in r], np.float32); L = float(np.hypot(*np.diff(m, axis=0).T).sum()); tot += L
            s = cv2.approxPolyDP(m.reshape(-1, 1, 2), tol_m, False).reshape(-1, 2) if len(m) > 2 else m
            runs.append((L, s))
        km = tot / 1000
        if km < (min_rio_km if d["rio"] else min_arroyo_km): continue
        def en(s_, fr):                                                          # punto a la fracción `fr` del largo de la línea s_
            acc = np.r_[0, np.cumsum(np.hypot(*np.diff(s_, axis=0).T))]; j = min(max(int(np.searchsorted(acc, acc[-1] * fr)), 1), len(s_) - 1)
            a0 = (acc[-1] * fr - acc[j - 1]) / max(acc[j] - acc[j - 1], 1e-6); p = s_[j - 1] + (s_[j] - s_[j - 1]) * a0
            return [round(float(p[0]) / W_m, 4), round(float(p[1]) / H_m, 4)]
        L, s = max(runs, key=lambda x: x[0])                                     # posibles sitios de la etiqueta: el visor muestra el primero que se vea
        labs = [en(s, fr) for fr in (0.5, 0.25, 0.75, 0.12, 0.88)] + [en(r, 0.5) for Lr, r in runs if r is not s and Lr > 2500]
        res.append(dict(n=nom, k="rio" if d["rio"] else "arroyo", km=km, l=[[[round(float(x) / W_m, 4), round(float(y) / H_m, 4)] for x, y in r.reshape(-1, 2)] for _, r in runs], lab=labs[0], labs=labs))
    res.sort(key=lambda r: (r["k"] != "rio", -r["km"])); out = res[:n]
    return [{k: v for k, v in r.items() if k != "km"} | dict(km=round(r["km"], 1)) for r in out]


# ----------------------------------------------------------------------------- rutas (GeoJSON de líneas) recortadas a la hoja
COLORES_RUTA = ["#e3261c", "#f5c518", "#9b4dca", "#2fb7ff", "#ff8a1f", "#ffffff"]          # rojo, amarillo, morado y, si hay más, otros (como zona3D)


def _simplificar(xy, tol):
    """Douglas-Peucker sobre (x, y) en metros; devuelve los índices que quedan."""
    n = len(xy)
    if n < 3: return list(range(n))
    a = np.asarray(xy, float); keep = np.zeros(n, bool); keep[0] = keep[-1] = True; pila = [(0, n - 1)]
    while pila:
        i, j = pila.pop()
        if j <= i + 1: continue
        p, q = a[i], a[j]; d = q - p; L = math.hypot(*d); seg = a[i + 1:j] - p
        dist = np.abs(seg[:, 0] * d[1] - seg[:, 1] * d[0]) / L if L > 0 else np.hypot(seg[:, 0], seg[:, 1])
        k = int(dist.argmax())
        if dist[k] > tol: keep[i + 1 + k] = True; pila += [(i, i + 1 + k), (i + 1 + k, j)]
    return list(np.nonzero(keep)[0])


def _recortar(p, q):
    """Recorta el segmento p-q (en u, v) al cuadrado [0,1]² (Liang-Barsky). Devuelve (p', q') o None."""
    t0, t1 = 0.0, 1.0; dx, dy = q[0] - p[0], q[1] - p[1]
    for pk, qk in ((-dx, p[0]), (dx, 1 - p[0]), (-dy, p[1]), (dy, 1 - p[1])):
        if pk == 0:
            if qk < 0: return None
        else:
            t = qk / pk
            if pk < 0: t0 = max(t0, t)
            else: t1 = min(t1, t)
            if t0 > t1: return None
    return (p[0] + t0 * dx, p[1] + t0 * dy), (p[0] + t1 * dx, p[1] + t1 * dy)


def rutas_en_hoja(archivos, b, tol=5.0):
    """Lee rutas (GeoJSON con LineString o MultiLineString) y las recorta a la hoja b (UTM).
    Devuelve [dict(n, c=color, autor, url, fuente, p=[[[u, v], ...], ...], recortada, km)] solo con las que entran en la hoja."""
    T = Transformer.from_crs(4326, UTM, always_xy=True); W_m, H_m = b[2] - b[0], b[3] - b[1]
    salida = []; k = 0
    for f in archivos:
        try: gj = json.load(open(f, encoding="utf-8"))
        except Exception as e: print("  (no pude leer la ruta", os.path.basename(f), ":", e, ")"); continue
        for ft in gj.get("features") or [gj]:
            geo = ft.get("geometry") or {}; pr = ft.get("properties") or {}
            cs = [geo["coordinates"]] if geo.get("type") == "LineString" else geo.get("coordinates", []) if geo.get("type") == "MultiLineString" else []
            color = pr.get("color") or COLORES_RUTA[k % len(COLORES_RUTA)]; k += 1
            runs, km, fuera = [], 0.0, False
            for linea in cs:
                if len(linea) < 2: continue
                xs, ys = T.transform([c[0] for c in linea], [c[1] for c in linea])
                km += float(np.hypot(np.diff(xs), np.diff(ys)).sum()) / 1000
                uv = [((x - b[0]) / W_m, (b[3] - y) / H_m) for x, y in zip(xs, ys)]
                cur = []
                for i in range(len(uv) - 1):
                    r = _recortar(uv[i], uv[i + 1])
                    if r is None:
                        fuera = True
                        if len(cur) > 1: runs.append(cur)
                        cur = []; continue
                    a, c2 = r
                    if a != uv[i]: fuera = True
                    if not cur: cur = [a]
                    cur.append(c2)
                    if c2 != uv[i + 1]:
                        fuera = True
                        if len(cur) > 1: runs.append(cur)
                        cur = []
                if len(cur) > 1: runs.append(cur)
            runs = [[[round(r[i][0], 5), round(r[i][1], 5)] for i in _simplificar([(u * W_m, v * H_m) for u, v in r], tol)] for r in runs]
            runs = [r for r in runs if len(r) > 1]
            if runs:
                salida.append(dict(n=pr.get("nombre") or pr.get("name") or os.path.splitext(os.path.basename(f))[0], c=color, autor=pr.get("autor", ""),
                                   url=pr.get("url", ""), fuente=pr.get("fuente", ""), p=runs, recortada=fuera, km=round(km, 1)))
    return salida


# ----------------------------------------------------------------------------- principal
def preparar(hoja=None, pdf=None, salida="visor", titulo=None, autor="", anio=None, n_picos=18, sep_km=1.7, extras=None, excluir=(),
             ancho_tex=6144, res_dem=30.0, fuente_dem="gem15", geonames=True, correcciones=True, alturas=None, renombrar=None, minimo=None, n_pueblos=10, n_rios=7, osm=True, pueblos_extra=None, excluir_pueblos=(), excluir_rios=(), linea="TERRENO DE PAPEL · REPÚBLICA DOMINICANA", trabajo="trabajo",
             geologia=True, construida=True, pdf_geologia=None, ancho_capas=4096, satelite=None, ancho_satelite=None, progreso=None,
             capa_picos=True, capa_montanas=True, capa_pueblos=True, capa_rios=True, capa_rutas=True, capas_propias=None, olas=None, lluvia=False):
    """capa_picos / capa_montanas / capa_pueblos / capa_rios: qué nombres se rotulan (picos = PK de GeoNames; montañas = lomas, montes, cordilleras).
    lluvia: True = el visor abre con la lluvia animada encendida (en cualquier hoja se puede encender con su botón «Lluvia»).
    olas: True = olas animadas en el mar (mar.png, ver olas.py); None = en toda hoja que toque el mar (oceano_rd.png); False = sin olas.
    capas_propias: lista de dict(ruta, nombre=None, color=None, usar_colores=True): KML, KMZ, GPX, GeoJSON, Shapefile o GeoPackage propios
    que se montan sobre la hoja (ver capa_propia.py); se encienden y apagan en el visor con «Mis capas».
    capa_rutas: dibuja las rutas que correcciones_hojas.json da para esa hoja (hoy, las del Pico Duarte en Manabao).
    progreso: función opcional progreso(fraccion, texto) que recibe el avance (0-1) y la etapa, para la barra del cuaderno."""
    def _p(f, t):
        if progreso:
            try: progreso(f, t)
            except Exception: pass
    os.makedirs(trabajo, exist_ok=True); os.makedirs(salida, exist_ok=True)
    info = {}
    if pdf is None:
        _p(0.02, "Descargando la hoja de la Biblioteca PCL…")
        info = cat.buscar(hoja, anio=anio); print("Hoja:", info["nombre"], info["hoja"], info["anio"]); pdf = cat.descargar(info, carpeta=os.path.join(trabajo, "hojas"))
    corr = {}
    if correcciones and info.get("hoja"):
        try: corr = json.load(open(os.path.join(AQUI, "correcciones_hojas.json"), encoding="utf-8")).get(info["hoja"], {})
        except FileNotFoundError: pass
        if corr: print("Correcciones verificadas en la hoja impresa:", info["hoja"], "→", len(corr.get("alturas", {})), "cotas,", len(corr.get("extras", [])), "cumbres añadidas")
    extras = list(corr.get("extras", [])) + list(extras or []); excluir = list(corr.get("excluir", [])) + list(excluir or [])
    alturas = {**corr.get("alturas", {}), **(alturas or {})}; renombrar = {**corr.get("renombrar", {}), **(renombrar or {})}; minimo = minimo or corr.get("minimo")
    pueblos_extra = list(corr.get("pueblos_extra", [])) + list(pueblos_extra or []); excluir_pueblos = list(corr.get("excluir_pueblos", [])) + list(excluir_pueblos or [])
    incluir_pueblos = list(corr.get("pueblos_incluir", [])); renombrar_pueblos = corr.get("renombrar_pueblos", {})
    excluir_rios = list(corr.get("excluir_rios", [])) + list(excluir_rios or []); n_rios = corr.get("n_rios", n_rios); n_pueblos = corr.get("n_pueblos", n_pueblos)
    titulo = titulo or info.get("nombre") or os.path.splitext(os.path.basename(pdf))[0]
    _p(0.12, "Georreferenciando la hoja…"); print("1/5 georreferenciando…"); tif = os.path.join(trabajo, "hoja_utm.tif"); georef(pdf, tif, dpi=300, res=4.0)
    _p(0.22, "Preparando la textura de la hoja…"); print("2/5 textura de la hoja…"); tex, b = textura_hoja(tif, ancho=ancho_tex)
    Image.fromarray(tex).save(os.path.join(salida, "topo1988.jpg"), quality=78, optimize=True, progressive=True, subsampling="4:2:0")
    dem = None; credito_dem = "AWS Terrain Tiles (SRTM)"; _SIN_DATO.clear()
    _p(0.32, "Bajando el relieve…")
    if fuente_dem == "gem15":
        print("3/5 relieve (GEM-15, Google)…")
        try: dem = dem_gem15(b, res=res_dem, trabajo=trabajo); credito_dem = "GEM-15 DTM 15 m © Google (CC BY 4.0)"
        except Exception as e: print("  GEM-15 no disponible (", repr(e)[:90], "): se usa AWS Terrarium")
    if dem is None: print("3/5 relieve (AWS Terrarium)…"); dem = dem_terrarium(b, res=res_dem)
    h, w = dem.shape
    mar = None
    if olas is None:                                                  # por defecto: en toda hoja que toque el mar
        try: import olas as _ol; olas = bool(corr.get("olas")) or _ol.costera_utm(b)
        except Exception: olas = bool(corr.get("olas"))
    if olas:
        _p(0.44, "Buscando el mar para las olas…")
        try:
            import olas as _ol
            m = _ol.mascara_mar(dem, tex, _SIN_DATO.get("m"), oceano_hoja=_ol.oceano_en_hoja(b, dem.shape), res=(b[2] - b[0]) / w)
            if m is not None: mar = _ol.guardar_mar(m, (b[2] - b[0]) / w, salida); print(f"  olas: mar en el {mar['pct']} % de la hoja")
            else: print("  (olas: no encontré mar abierto en esta hoja)")
        except Exception as e:
            print("  (olas no disponibles:", repr(e)[:120], ")")
    zmin, zmax = float(dem.min()), float(dem.max()); doff = math.floor(zmin) if zmin < 0 else 0
    q = np.clip(np.round((dem - doff) * 10), 0, 65535).astype(np.uint16)
    Image.fromarray(np.dstack([q >> 8, q & 255, np.zeros_like(q)]).astype(np.uint8)).save(os.path.join(salida, "dem.png"), optimize=True)
    _p(0.45, "Pintando la imagen «actual»…"); print("4/5 imagen «actual»…"); Image.fromarray(imagen_actual(dem, (b[2] - b[0]) / w)).save(os.path.join(salida, "actual.jpg"), quality=86, optimize=True)
    _p(0.52, "Colocando las cumbres…"); print("5/5 cumbres…"); nombres = []
    if geonames:
        try: nombres = leer_geonames(os.path.join(trabajo, "DO.txt"))
        except Exception as e: print("  (no pude leer GeoNames, sigo solo con las cumbres que indicaste):", e)
    nombres = [x for x in nombres if (capa_picos if x[3] in FC_PICOS else capa_montanas)]
    picos = [] if not (capa_picos or capa_montanas) else elegir_picos(dem, b, nombres, n=n_picos, sep_km=sep_km, extras=extras, excluir=excluir, alturas=alturas, renombrar=renombrar)
    pueblos, rios = [], []
    if osm and (capa_pueblos or capa_rios):
        _p(0.58, "Buscando pueblos y ríos…"); print("  pueblos y ríos (OpenStreetMap + GeoNames)…"); d_osm = leer_osm(b, os.path.join(trabajo, "osm_%s.json" % (info.get("hoja") or "hoja").replace(" ", "_")))
        if d_osm is None: print("  (Overpass no respondió: sigo sin ríos; los pueblos salen de GeoNames)")
        geo = []
        try: geo = leer_geonames_pueblos(os.path.join(trabajo, "DO.txt"))
        except Exception as e: print("  (sin pueblos de GeoNames):", e)
        rios = elegir_rios(d_osm, b, n=n_rios, excluir=excluir_rios)
        pueblos = elegir_pueblos(d_osm, b, n=n_pueblos, excluir=excluir_pueblos, extras=pueblos_extra, geo=geo, rios=rios, incluir=incluir_pueblos, renombrar=renombrar_pueblos)
        if not capa_pueblos: pueblos = []
        if not capa_rios: rios = []
        print("  pueblos:", ", ".join(p["n"] for p in pueblos) or "—"); print("  ríos:", ", ".join(f"{r['n']} ({r['km']} km)" for r in rios) or "—")
    rutas = []
    if capa_rutas and corr.get("rutas"):
        _p(0.62, "Trazando las rutas…"); rutas = rutas_en_hoja([os.path.join(AQUI, f) for f in corr["rutas"]], b)
        print("  rutas:", ", ".join(r["n"] + (" (tramo dentro de la hoja)" if r["recortada"] else "") for r in rutas) or "—")
    propias = []
    for i, cp in enumerate(capas_propias or [], 1):
        _p(0.64, "Montando tus capas…")
        try:
            import capa_propia
            c = capa_propia.capa_en_hoja(cp["ruta"], b, salida, indice=i, nombre=cp.get("nombre"), color=cp.get("color"), usar_colores=cp.get("usar_colores", True), ancho=ancho_capas)
            if c: propias.append(c)
        except Exception as e:
            print(f"  (no pude montar la capa {os.path.basename(str(cp.get('ruta')))}: {e})")
    capas = {}                                                                                              # capas que se encienden y apagan en el visor
    if geologia or construida or satelite:
        import capas as _cp
        print("  capas temáticas…")
        etq = (info.get("hoja") or "hoja")
        if geologia:
            _p(0.66, "Preparando la capa de geología…")
            c = _cp.capa_geologia(info.get("hoja"), b, trabajo, salida, ancho=ancho_capas, pdf=pdf_geologia)
            if c: capas["geologia"] = c
        if satelite:                                                                                        # "sentinel" (10 m, mediana sin nubes) o "esri" (la más nítida)
            _p(0.72, "Armando la imagen satelital…")
            c = _cp.capa_satelite(b, trabajo, salida, fuente=satelite, ancho=ancho_satelite)
            if c: capas["satelite"] = c
        if construida:
            _p(0.88, "Dibujando la huella construida…")
            c = _cp.capa_construida(b, trabajo, salida, ancho=int(ancho_capas * 1.5), etiqueta=etq)
            if c: capas["construida"] = c
    _p(0.96, "Escribiendo el visor…")
    jm, im = np.unravel_index(np.argmax(dem), dem.shape); jn, i_n = np.unravel_index(np.argmin(dem), dem.shape)
    umax, vmax = im / (w - 1), jm / (h - 1)
    # la cumbre más alta lleva el nombre de la cumbre cercana (≤1,5 km) o, si no hay, «Punto más alto»
    W_m, H_m = b[2] - b[0], b[3] - b[1]
    cerca = [p for p in picos if math.hypot((p["u"] - umax) * W_m, (p["v"] - vmax) * H_m) < 1500]
    mx = dict(n=cerca[0]["n"] if cerca else "Punto más alto", u=round(umax, 4), v=round(vmax, 4), z=int(round(zmax)), s="DEM")
    cerca.sort(key=lambda p: -p["z"])                                                                       # la de cota más alta (con cotas de la hoja si las hay)
    if cerca: mx["n"] = cerca[0]["n"]
    if cerca and (cerca[0].get("fijo") or cerca[0]["s"] == "hoja"):                                           # cumbre dada a mano / con cota impresa: usa su posición y cota
        mx = dict(n=cerca[0]["n"], u=round(cerca[0]["u"], 4), v=round(cerca[0]["v"], 4), z=cerca[0]["z"], s=cerca[0]["s"])
    if cerca: picos = [p for p in picos if p is not cerca[0]]
    lista = [mx] + [dict(n=p["n"], u=round(p["u"], 4), v=round(p["v"], 4), z=p["z"], s=p["s"]) for p in picos]
    cred = (f"Mapa: Instituto Cartográfico Militar RD / DMA, serie E733 hoja {info['hoja']}, ed. {info['anio']} (Perry-Castañeda Library, UT Austin)" if info
            else "Mapa: hoja topográfica 1:50 000") + f" · Relieve: {credito_dem} · Nombres: GeoNames" + (" · Ríos y pueblos: © colaboradores de OpenStreetMap" if osm else "") + (f" · Satélite: {capas['satelite']['fuente']}" if "satelite" in capas else "") + (f" · Geología: {capas['geologia']['fuente']}" if "geologia" in capas else "") + (f" · Edificios: {capas['construida']['fuente']}" if "construida" in capas else "") + ((" · Rutas: " + ", ".join(sorted({r["fuente"] or "archivo" for r in rutas})) + " (" + ", ".join(r["autor"] for r in rutas if r["autor"]) + ")") if rutas else "") + ((" · Capas propias: " + ", ".join(c["n"] for c in propias)) if propias else "") + (" · Costa: AWS Terrain Tiles" if mar else "") + (f" · Elaboración: {autor}" if autor else "")
    datos = dict(w=round(W_m / 1000, 3), h=round(H_m / 1000, 3), zmin=zmin, zmax=zmax, doff=doff, peaks=lista,
                 max=mx,
                 min={**dict(u=round(min(0.995, i_n / (w - 1)), 4), v=round(jn / (h - 1), 4), z=int(round(zmin)), s="DEM"), **(minimo or {})},
                 pueblos=pueblos, rios=rios, rutas=rutas, propias=propias, mar=mar, lluvia=bool(lluvia), titulo=titulo, sub=(f"Hoja topográfica {info['hoja']} · escala 1:50 000" if info else "Hoja topográfica · escala 1:50 000"),
                 linea=linea, credito=cred, a1988=str(info.get("anio") or ""), capas=capas)
    json.dump(datos, open(os.path.join(salida, "datos.json"), "w", encoding="utf-8"), ensure_ascii=False)
    shutil.copy(os.path.join(AQUI, "plantilla", "index.html"), os.path.join(salida, "index.html")); open(os.path.join(salida, ".nojekyll"), "w").close()
    _p(1.0, "Listo"); print(f"Listo: {salida}/  ({len(lista)} cumbres, textura {os.path.getsize(os.path.join(salida, 'topo1988.jpg')) / 1e6:.1f} MB)")
    return salida
