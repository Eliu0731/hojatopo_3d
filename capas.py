"""Capas temáticas del visor: geología (SGN, hoja 1:50 000) y huella construida (edificios).

Cada función escribe un PNG RGBA alineado con la hoja (norte arriba, mismo marco `b` UTM 19N que el relieve) en la carpeta del
visor y devuelve el bloque que `pipeline.preparar` pone en datos.json["capas"]. Si algo falla (sin red, hoja sin geología…) devuelven
None y el visor sigue sin esa capa: nunca interrumpen la preparación de la hoja.
"""
import os, re, json, math, time, pickle
import numpy as np, cv2, httpx
from PIL import Image
from pyproj import Transformer

UTM = 32619
AQUI = os.path.dirname(os.path.abspath(__file__))
ROJO_EDIF = (216, 78, 46)                                   # color de la huella construida
OVERTURE_S3 = "https://overturemaps-us-west-2.s3.amazonaws.com"
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter", "https://overpass.private.coffee/api/interpreter"]


def _malla(b, ancho):
    cs = (b[2] - b[0]) / ancho; return cs, ancho, int(round((b[3] - b[1]) / cs))


def _lonlat(b):
    T = Transformer.from_crs(UTM, 4326, always_xy=True)
    pts = [T.transform(x, y) for x in (b[0], b[2]) for y in (b[1], b[3])]
    return min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)


# ----------------------------------------------------------------------------- geología (SGN)
def geologia_sgn(hoja):
    """(código-con-guion, nombre) de la hoja geológica 1:50 000 del SGN para una hoja topográfica ('6073 II'), o None si no existe."""
    try: nom = json.load(open(os.path.join(AQUI, "geo_sgn50.json"), encoding="utf-8")).get(hoja)
    except FileNotFoundError: return None
    return (hoja.replace(" ", "-"), nom) if nom else None


def capa_geologia(hoja, b, trabajo, salida, ancho=4096, pdf=None):
    """Unidades geológicas de la hoja del SGN → geologia.png (RGBA, contactos oscurecidos) + leyenda. `pdf`: tu propio PDF del SGN."""
    try:
        import geologia_hoja as gh
        gc = geologia_sgn(hoja) if hoja else None
        if not pdf:
            if not gc: print("  (geología: el SGN no publica hoja geológica 1:50 000 para esta hoja; pasa pdf_geologia= si tienes el PDF)"); return None
            pdf = gh.descargar(gc[0], gc[1], os.path.join(trabajo, "datos_sgn50"))
        print("  geología: leyendo la hoja del SGN…"); g = gh.leer_hoja(pdf, px_por_pt=4.5, verbose=False)
        cs, Wp, Hp = _malla(b, ancho); E = b[0] + (np.arange(Wp) + 0.5) * cs; cls = np.zeros((Hp, Wp), np.uint8)
        for i0 in range(0, Hp, 400):
            i1 = min(Hp, i0 + 400); N = (b[3] - (np.arange(i0, i1) + 0.5) * cs)[:, None]
            cls[i0:i1] = gh.clases_en_malla(g, np.broadcast_to(E[None, :], (i1 - i0, Wp)), np.broadcast_to(N, (i1 - i0, Wp)))
        if not (cls > 0).any(): print("  (geología: la hoja del SGN no cae sobre este marco)"); return None
        from scipy import ndimage as ndi
        vac = cls == 0; cl = cls
        if vac.any():
            _, (iy, ix) = ndi.distance_transform_edt(vac, return_indices=True); cl = cls[iy, ix]          # el color se extiende bajo el borde (sin halos al filtrar)
        pal = np.array([(0, 0, 0)] + list(g["colores"]), np.float32); rgb = pal[cl]
        con = np.zeros(cl.shape, bool); con[1:] |= cl[1:] != cl[:-1]; con[:, 1:] |= cl[:, 1:] != cl[:, :-1]
        rgb[con] *= 0.62                                                                                  # contactos entre unidades
        a = np.where(vac, 0, 255).astype(np.uint8)
        Image.fromarray(np.dstack([np.clip(rgb, 0, 255).astype(np.uint8), a])).save(os.path.join(salida, "geologia.png"), optimize=True)
        pres = sorted({int(c) for c in np.unique(cls) if c > 0}); ley = []
        for i in pres:
            u = g["unidades"][i - 1]; col = g["colores"][i - 1]
            ley.append(dict(c="#%02x%02x%02x" % tuple(int(v) for v in col), e=[dict(n=int(n) if n else 0, t=re.sub(r"\s+", " ", u["textos"][n]).strip()) for n in u["unidades"]]))
        fuente = "SGN, hoja geológica 1:50 000 %s %s (IGME-BRGM-INYPSA)" % (gc[0] if gc else "", gc[1] if gc else "")
        print(f"  geología: {len(ley)} colores de unidad, {os.path.getsize(os.path.join(salida, 'geologia.png')) / 1e6:.1f} MB")
        return dict(f="geologia.png", leyenda=ley, fuente=fuente.replace("  ", " ").strip())
    except Exception as e:
        print("  (geología no disponible:", repr(e)[:140], ")"); return None


# ----------------------------------------------------------------------------- huella construida
def _version_overture():
    r = httpx.get(OVERTURE_S3 + "/?list-type=2&prefix=release/&delimiter=/", timeout=60); r.raise_for_status()
    v = sorted(re.findall(r"<Prefix>release/([^/<]+)/</Prefix>", r.text))
    if not v: raise RuntimeError("sin versiones de Overture")
    return v[-1]


def _edificios_overture(w, s, e, n):
    """Polígonos (lon, lat) de los edificios de Overture Maps (OSM + Microsoft + Google…) dentro del recuadro, leídos por duckdb sin descargar el mundo."""
    import duckdb, shapely
    ver = _version_overture(); con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs; INSTALL spatial; LOAD spatial; SET s3_region='us-west-2';")
    ruta = f"s3://overturemaps-us-west-2/release/{ver}/theme=buildings/type=building/*"
    filas = con.execute(f"SELECT ST_AsWKB(geometry) FROM read_parquet('{ruta}', hive_partitioning=1) "
                        f"WHERE bbox.xmin<={e} AND bbox.xmax>={w} AND bbox.ymin<={n} AND bbox.ymax>={s}").fetchall()
    g = shapely.from_wkb([bytes(f[0]) for f in filas]); partes = shapely.get_parts(g)
    polis = [shapely.get_coordinates(shapely.get_exterior_ring(p)) for p in partes if p.geom_type == "Polygon"]
    return polis, f"Overture Maps {ver}"


def _edificios_osm(w, s, e, n):
    """Respaldo: edificios (way[building]) de OpenStreetMap vía Overpass, en 2×2 teselas."""
    polis = []
    xs = np.linspace(w, e, 3); ys = np.linspace(s, n, 3)
    for i in range(2):
        for j in range(2):
            bb = f"{ys[j]:.5f},{xs[i]:.5f},{ys[j + 1]:.5f},{xs[i + 1]:.5f}"; q = '[out:json][timeout:180];way["building"](%s);out geom;' % bb; ok = False
            for url in OVERPASS:
                try:
                    r = httpx.post(url, data={"data": q}, timeout=300, headers={"User-Agent": "terreno-papel/1.0"}); r.raise_for_status(); d = r.json()
                    for el in d.get("elements", []):
                        if el.get("type") == "way" and len(el.get("geometry", [])) >= 3: polis.append(np.array([[p["lon"], p["lat"]] for p in el["geometry"]]))
                    ok = True; break
                except Exception as ex: print(f"    (Overpass {url.split('/')[2]}: {type(ex).__name__})")
            if not ok: raise RuntimeError("Overpass no respondió")
    return polis, "OpenStreetMap (Overpass)"


def capa_construida(b, trabajo, salida, ancho=6144, etiqueta="hoja"):
    """Huella de los edificios → construida.png (RGBA con el color fijo y la cobertura en alfa). Overture Maps; si falla, OpenStreetMap."""
    try:
        cache = os.path.join(trabajo, f"edificios_{etiqueta}.pkl".replace(" ", "_"))
        if os.path.exists(cache): polis, fuente = pickle.load(open(cache, "rb"))
        else:
            w, s, e, n = _lonlat(b); t0 = time.time(); print("  huella construida: leyendo edificios…")
            try: polis, fuente = _edificios_overture(w, s, e, n)
            except Exception as ex:
                print(f"    (Overture no disponible: {repr(ex)[:90]}; pruebo OpenStreetMap)"); polis, fuente = _edificios_osm(w, s, e, n)
            pickle.dump((polis, fuente), open(cache, "wb")); print(f"    {len(polis)} edificios · {fuente} · {time.time() - t0:.0f} s")
        if not polis: print("  (huella construida: no hay edificios en este marco)"); return None
        cs, Wp, Hp = _malla(b, ancho); T = Transformer.from_crs(4326, UTM, always_xy=True)
        lon = np.concatenate([p[:, 0] for p in polis]); lat = np.concatenate([p[:, 1] for p in polis]); x, y = T.transform(lon, lat)
        px = (np.asarray(x) - b[0]) / cs; py = (b[3] - np.asarray(y)) / cs; cortes = np.cumsum([len(p) for p in polis])[:-1]
        mask = np.zeros((Hp, Wp), np.uint8)
        for X, Y in zip(np.split(px, cortes), np.split(py, cortes)):
            if X.max() < 0 or X.min() > Wp or Y.max() < 0 or Y.min() > Hp: continue
            cv2.fillPoly(mask, [np.round(np.stack([X, Y], 1) * 8).astype(np.int32)], 255, lineType=cv2.LINE_AA, shift=3)
        mask = cv2.dilate(mask, np.ones((3, 3), np.uint8))                                                 # un píxel más: que se vean a escala de hoja
        rgba = np.zeros((Hp, Wp, 4), np.uint8); rgba[..., :3] = ROJO_EDIF; rgba[..., 3] = mask
        Image.fromarray(rgba).save(os.path.join(salida, "construida.png"), optimize=True)
        print(f"  huella construida: {len(polis)} edificios, {os.path.getsize(os.path.join(salida, 'construida.png')) / 1e6:.1f} MB")
        return dict(f="construida.png", n=len(polis), fuente=fuente)
    except Exception as e:
        print("  (huella construida no disponible:", repr(e)[:140], ")"); return None


# ----------------------------------------------------------------------------- imagen satelital sin nubes
def _estirar(rgb, p_lo=0.5, p_hi=99.5, gamma=0.86, sat=1.08):
    """Contraste natural: estira por percentiles (común a los tres canales), gamma suave y un poco de saturación."""
    x = rgb.astype(np.float32); ok = x.sum(2) > 0
    lo, hi = np.percentile(x[ok], [p_lo, p_hi]) if ok.any() else (0, 255)
    x = np.clip((x - lo) / max(hi - lo, 1), 0, 1) ** gamma; g = x.mean(2, keepdims=True); x = np.clip(g + (x - g) * sat, 0, 1)
    return (x * 255 + 0.5).astype(np.uint8)


def _nitidez(rgb, cantidad=0.45, radio=1.2):
    bl = cv2.GaussianBlur(rgb, (0, 0), radio); return cv2.addWeighted(rgb, 1 + cantidad, bl, -cantidad, 0)


def _satelite_sentinel(b, trabajo, ancho=None, max_escenas=30, dias=730, nubes=50):
    """Mediana sin nubes de Sentinel-2 L2A (10 m) de los últimos `dias` días, sobre el marco `b` (UTM 19N). Datos: Earth Search (AWS), COG públicos."""
    import rasterio, datetime
    from rasterio.vrt import WarpedVRT
    from rasterio.transform import from_origin
    from rasterio.enums import Resampling
    from concurrent.futures import ThreadPoolExecutor
    w, s, e, n = _lonlat(b); hoy = datetime.date.today()
    cuerpo = {"collections": ["sentinel-2-l2a"], "bbox": [w, s, e, n], "limit": 200, "query": {"eo:cloud_cover": {"lt": nubes}},
              "datetime": f"{hoy - datetime.timedelta(days=dias)}T00:00:00Z/{hoy}T23:59:59Z", "sortby": [{"field": "properties.eo:cloud_cover", "direction": "asc"}]}
    r = httpx.post("https://earth-search.aws.element84.com/v1/search", json=cuerpo, timeout=90); r.raise_for_status(); fs = r.json()["features"]
    if not fs: raise RuntimeError("sin escenas Sentinel-2 en el marco")
    elegidas = fs[:max_escenas]; por = {}
    for f in elegidas: por.setdefault(f["properties"].get("s2:mgrs_tile", f["id"][:11]), []).append(f)
    for f in fs[max_escenas:]:                                                                               # que cada tesela del marco tenga escenas suficientes
        t = f["properties"].get("s2:mgrs_tile", f["id"][:11])
        if len(por.get(t, [])) < 6 and t in por: por[t].append(f); elegidas.append(f)
    cs = 10.0; W = int(round((b[2] - b[0]) / cs)); H = int(round((b[3] - b[1]) / cs)); tr = from_origin(b[0], b[3], (b[2] - b[0]) / W, (b[3] - b[1]) / H)
    print(f"  satélite: {len(elegidas)} escenas Sentinel-2 ({min(f['properties']['datetime'][:10] for f in elegidas)} a {max(f['properties']['datetime'][:10] for f in elegidas)}), marco {W}×{H} px a 10 m")

    def leer(f):
        env = dict(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif", GDAL_HTTP_MAX_RETRY="4", GDAL_HTTP_RETRY_DELAY="1", AWS_NO_SIGN_REQUEST="YES")
        try:
            with rasterio.Env(**env):
                with rasterio.open(f["assets"]["visual"]["href"]) as s1, WarpedVRT(s1, crs=f"EPSG:{UTM}", transform=tr, width=W, height=H, resampling=Resampling.bilinear, src_nodata=0, nodata=0) as v1: rgb = v1.read([1, 2, 3])
                with rasterio.open(f["assets"]["scl"]["href"]) as s2, WarpedVRT(s2, crs=f"EPSG:{UTM}", transform=tr, width=W, height=H, resampling=Resampling.nearest) as v2: scl = v2.read(1)
            return np.moveaxis(rgb, 0, 2), scl
        except Exception as ex:
            print("    (escena omitida:", f["id"], type(ex).__name__, str(ex)[:60], ")"); return None
    with ThreadPoolExecutor(6) as ex: res = list(ex.map(leer, elegidas))
    res = [x for x in res if x is not None and x[0].any()]
    if not res: raise RuntimeError("no se pudo leer ninguna escena")
    N = len(res); rgbs = np.stack([x[0] for x in res]); malas = np.stack([np.isin(x[1], (0, 1, 3, 8, 9, 10)) for x in res]); del res
    k = np.ones((3, 3), np.uint8); malas = np.stack([cv2.dilate(m.astype(np.uint8), k, iterations=2).astype(bool) for m in malas])    # nube + borde de nube/sombra
    sin_dato = ~rgbs.any(3); malas |= sin_dato; out = np.zeros((H, W, 3), np.float32)
    for r0 in range(0, H, 256):
        r1 = min(H, r0 + 256); x = rgbs[:, r0:r1].astype(np.float32); x[malas[:, r0:r1]] = np.nan
        with np.errstate(all="ignore"):
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore"); med = np.nanmedian(x, axis=0)
                y = rgbs[:, r0:r1].astype(np.float32); y[sin_dato[:, r0:r1]] = np.nan; med2 = np.nanmedian(y, axis=0)                  # respaldo: sin máscara de nubes
        hueco = np.isnan(med); med[hueco] = med2[hueco]; out[r0:r1] = med
    pend = np.isnan(out[..., 0])
    if pend.any():
        from scipy import ndimage as ndi
        _, (iy, ix) = ndi.distance_transform_edt(pend, return_indices=True); out = out[iy, ix]
    rgb = np.clip(out, 0, 255).astype(np.uint8); fuente = f"Sentinel-2 L2A (Copernicus/ESA), mediana sin nubes de {N} escenas"
    destino = ancho or W * 2                                                                                  # ×2 suave: a 10 m nativos se ve a bloques al acercarse
    rgb = _estirar(rgb)
    if destino != W: rgb = cv2.resize(rgb, (destino, int(round(H * destino / W))), interpolation=cv2.INTER_CUBIC if destino > W else cv2.INTER_AREA)
    return _nitidez(rgb, 0.35, 1.4), fuente, 10.0


def _satelite_esri(b, trabajo, ancho=8192, max_px=1.6e8):
    """Esri World Imagery (la más nítida: ~1–3 m en RD). Teselas web-mercator → remuestreo al marco UTM. Úsala respetando los términos de Esri."""
    from concurrent.futures import ThreadPoolExecutor
    w, s, e, n = _lonlat(b); lat0 = math.radians((s + n) / 2)
    def mpix(z): return 156543.03392 * math.cos(lat0) / 2 ** z
    Wm = b[2] - b[0]; Hm = b[3] - b[1]
    z = 17
    while z > 12 and (Wm / mpix(z)) * (Hm / mpix(z)) > max_px: z -= 1
    def tx(lon, z): return (lon + 180) / 360 * 2 ** z
    def ty(lat, z): la = math.radians(lat); return (1 - math.log(math.tan(la) + 1 / math.cos(la)) / math.pi) / 2 * 2 ** z
    x0, x1 = int(math.floor(tx(w, z))), int(math.floor(tx(e, z))); y0, y1 = int(math.floor(ty(n, z))), int(math.floor(ty(s, z)))
    tiles = [(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]
    print(f"  satélite Esri: zoom {z} (~{mpix(z):.1f} m/px), {len(tiles)} teselas…")
    mos = np.zeros(((y1 - y0 + 1) * 256, (x1 - x0 + 1) * 256, 3), np.uint8); cli = httpx.Client(timeout=60, headers={"User-Agent": "terreno-papel/1.0"}, limits=httpx.Limits(max_connections=24))
    def baja(t):
        x, y = t; url = f"https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
        for k in range(4):
            try:
                r = cli.get(url); r.raise_for_status(); im = cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_COLOR)
                if im is not None: mos[(y - y0) * 256:(y - y0 + 1) * 256, (x - x0) * 256:(x - x0 + 1) * 256] = im[..., ::-1]; return True
            except Exception: time.sleep(1 + k)
        return False
    with ThreadPoolExecutor(24) as ex: ok = list(ex.map(baja, tiles))
    if sum(ok) < 0.9 * len(tiles): raise RuntimeError(f"solo {sum(ok)}/{len(tiles)} teselas")
    Wp = ancho; Hp = int(round(Hm * Wp / Wm)); cs = Wm / Wp; E = b[0] + (np.arange(Wp) + 0.5) * cs
    T = Transformer.from_crs(UTM, 4326, always_xy=True); fac = (Wm / mpix(z)) / Wp
    if fac > 1.25: mos = cv2.GaussianBlur(mos, (0, 0), 0.45 * fac)                                            # filtro antes de reducir (evita dentado)
    rgb = np.zeros((Hp, Wp, 3), np.uint8)
    for r0 in range(0, Hp, 512):                                                                                # por bandas: poca memoria
        r1 = min(Hp, r0 + 512); N = b[3] - (np.arange(r0, r1) + 0.5) * cs; EE, NN = np.meshgrid(E, N); lon, lat = T.transform(EE, NN); la = np.radians(lat)
        mx = ((lon + 180) / 360 * 2 ** z - x0) * 256; my = ((1 - np.log(np.tan(la) + 1 / np.cos(la)) / math.pi) / 2 * 2 ** z - y0) * 256
        rgb[r0:r1] = cv2.remap(mos, mx.astype(np.float32), my.astype(np.float32), cv2.INTER_LINEAR)
    return rgb, "Esri World Imagery (Esri, Maxar, Earthstar Geographics, comunidad GIS)", cs


def _fusionar(esri, sen):
    """Sustituye en `esri` las nubes y sus sombras por `sen` (Sentinel-2 sin nubes, ya al mismo tamaño), igualando el color con los píxeles sin nube."""
    Hp, Wp = esri.shape[:2]; k = 4; q = (Wp // k, Hp // k)
    pq = cv2.resize(esri, q, interpolation=cv2.INTER_AREA).astype(np.int16); mn = pq.min(2); croma = pq.max(2) - mn
    m = ((mn > 135) & (croma < 42)).astype(np.uint8)                                                            # blanco/gris claro, poco color: nube
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8)); n, lab, st, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    nube = np.zeros_like(m)
    for i in range(1, n):
        if st[i, cv2.CC_STAT_AREA] >= 140: nube[lab == i] = 1                                                   # techos sueltos se quedan; las nubes son manchas grandes
    if nube.sum() == 0: return esri, 0.0
    nube = cv2.dilate(nube, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (19, 19)))
    lum = pq.astype(np.float32).mean(2); loc = cv2.GaussianBlur(lum, (0, 0), 30)                                # sombras: zonas mucho más oscuras que su entorno, cerca de una nube
    sombra = ((lum < 0.62 * loc) & (cv2.dilate(nube, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (61, 61))) > 0)).astype(np.uint8)
    sombra = cv2.morphologyEx(sombra, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)); m2 = cv2.dilate(nube | sombra, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (13, 13)))
    frac = float(m2.mean())
    alfa = cv2.GaussianBlur(cv2.resize(m2.astype(np.float32), (Wp, Hp), interpolation=cv2.INTER_LINEAR), (0, 0), 12)
    w = (m2 == 0).astype(np.float32); sq = cv2.resize(sen, q, interpolation=cv2.INTER_AREA).astype(np.float32); eq = pq.astype(np.float32)
    def local(x, sg):                                                                                           # media del color alrededor del hueco (solo píxeles sin nube)
        return np.dstack([cv2.GaussianBlur(x[..., c] * w, (0, 0), sg) for c in range(3)]) / np.maximum(cv2.GaussianBlur(w, (0, 0), sg)[..., None], 1e-4)
    ganancia = np.ones_like(eq)
    for sg, minw in ((25, 0.04), (90, 0.0)):                                                                    # escala local; si el hueco es grande, una más amplia
        ge, gs = local(eq, sg), local(sq, sg); g = np.clip(ge / np.maximum(gs, 1.0), 0.55, 1.6); ok = (cv2.GaussianBlur(w, (0, 0), sg) > minw)[..., None]
        ganancia = np.where((ganancia == 1) & ok, g, ganancia) if sg == 25 else np.where(ok | (ganancia != 1), ganancia, g)
    aj = sen.astype(np.float32) * cv2.resize(ganancia, (Wp, Hp), interpolation=cv2.INTER_LINEAR)
    out = esri.astype(np.float32) * (1 - alfa[..., None]) + np.clip(aj, 0, 255) * alfa[..., None]
    return np.clip(out, 0, 255).astype(np.uint8), frac


def _satelite_mixta(b, trabajo, ancho=8192):
    """Lo más nítido sin nubes: Esri World Imagery como base y, donde Esri trae nubes y sombras de nube, Sentinel-2 sin nubes con el color igualado."""
    esri, f1, r1 = _satelite_esri(b, trabajo, ancho=ancho); Hp, Wp = esri.shape[:2]
    sen, f2, _ = _satelite_sentinel(b, trabajo, ancho=Wp)
    if sen.shape[:2] != (Hp, Wp): sen = cv2.resize(sen, (Wp, Hp), interpolation=cv2.INTER_CUBIC)
    out, frac = _fusionar(esri, sen)
    if frac == 0: print("  satélite mixto: Esri sin nubes visibles en este marco"); return esri, f1, r1
    print(f"  satélite mixto: {100 * frac:.1f} % del marco (nubes y sombras de Esri) reemplazado con Sentinel-2")
    return out, f"{f1}; nubes sustituidas con {f2}", r1


def capa_satelite(b, trabajo, salida, fuente="sentinel", ancho=None, calidad=86):
    """Imagen satelital sin nubes alineada con la hoja → satelite.jpg. fuente: "mixta" (Esri nítida + Sentinel-2 donde Esri trae nubes), "sentinel" (10 m, mediana sin nubes, datos libres) o "esri" (la más nítida, puede traer nubes)."""
    try:
        f0 = str(fuente).lower()
        if f0.startswith("mix"): rgb, fte, res = _satelite_mixta(b, trabajo, ancho=ancho or 8192)
        elif f0.startswith("esri"): rgb, fte, res = _satelite_esri(b, trabajo, ancho=ancho or 8192)
        else: rgb, fte, res = _satelite_sentinel(b, trabajo, ancho=ancho)
        ruta = os.path.join(salida, "satelite.jpg"); Image.fromarray(rgb).save(ruta, quality=calidad, optimize=True, subsampling=1)
        print(f"  satélite: {rgb.shape[1]}×{rgb.shape[0]} px, {os.path.getsize(ruta) / 1e6:.1f} MB · {fte}")
        return dict(f="satelite.jpg", fuente=fte, res=round(res, 1))
    except Exception as e:
        print("  (satélite no disponible:", repr(e)[:160], ")"); return None
