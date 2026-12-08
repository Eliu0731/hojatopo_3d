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
