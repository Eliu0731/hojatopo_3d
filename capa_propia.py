"""Capas propias sobre la hoja: KML, KMZ, GPX, GeoJSON y, si está geopandas, Shapefile (.zip o .shp) y GeoPackage.

leer_capa(ruta) devuelve los elementos del archivo en lon/lat (WGS84). capa_en_hoja(...) los recorta a la hoja y prepara lo que
dibuja el visor:
- líneas → cintas de color sobre el relieve (como las rutas), en coordenadas u, v de la hoja;
- polígonos → un PNG alineado con la hoja (relleno semitransparente y borde), que el visor mezcla sobre la textura;
- puntos → rótulos con su nombre.
Los colores del archivo (estilos de KML, «stroke»/«fill» de GeoJSON) se respetan; si no trae, se usa el color elegido en el panel.
"""
import os, io, re, json, zipfile
import xml.etree.ElementTree as ET
import numpy as np

UTM = 32619
EXTENSIONES = (".kml", ".kmz", ".gpx", ".geojson", ".json", ".zip", ".shp", ".gpkg")
PALETA = ["#ff2d95", "#00b8d9", "#7ac70c", "#ff8a1f", "#8e5cff"]
MAX_PUNTOS = 300


# ----------------------------------------------------------------------------- lectura
def _hex_kml(c):
    """Color de KML (aabbggrr) → '#rrggbb'."""
    c = (c or "").strip().lstrip("#")
    if len(c) != 8: return None
    return "#" + c[6:8] + c[4:6] + c[2:4]


def _coords(texto):
    out = []
    for t in (texto or "").replace("\n", " ").split():
        p = t.split(",")
        if len(p) >= 2:
            try: out.append((float(p[0]), float(p[1])))
            except ValueError: pass
    return out


def _leer_kml(datos):
    raiz = ET.fromstring(datos)
    for el in raiz.iter():                                                    # sin espacios de nombres (kml, gx…)
        if isinstance(el.tag, str) and "}" in el.tag: el.tag = el.tag.split("}", 1)[1]
    txt = lambda el, tag: ((el.find(tag).text or "").strip() if el is not None and el.find(tag) is not None and el.find(tag).text else "")

    def estilo(st):
        if st is None: return {}
        e = {}
        ls, ps, ic = st.find("LineStyle"), st.find("PolyStyle"), st.find("IconStyle")
        if ls is not None and _hex_kml(txt(ls, "color")): e["linea"] = _hex_kml(txt(ls, "color"))
        if ps is not None:
            if _hex_kml(txt(ps, "color")): e["relleno"] = _hex_kml(txt(ps, "color"))
            if txt(ps, "fill") == "0": e["sin_relleno"] = True
        if ic is not None and _hex_kml(txt(ic, "color")): e["punto"] = _hex_kml(txt(ic, "color"))
        return e
    estilos = {st.get("id"): estilo(st) for st in raiz.iter("Style") if st.get("id")}
    for sm in raiz.iter("StyleMap"):                                          # StyleMap: se usa el estilo «normal»
        for par in sm.findall("Pair"):
            if txt(par, "key") == "normal" and sm.get("id"):
                estilos[sm.get("id")] = estilos.get(txt(par, "styleUrl").lstrip("#"), estilo(par.find("Style")))

    feats = []
    for pm in raiz.iter("Placemark"):
        nombre = txt(pm, "name")
        e = dict(estilos.get(txt(pm, "styleUrl").lstrip("#"), {})); e.update(estilo(pm.find("Style")))
        for pt in pm.iter("Point"):
            c = _coords(txt(pt, "coordinates"))
            if c: feats.append(dict(t="punto", c=c[0], n=nombre, color=e.get("punto")))
        for ls in pm.iter("LineString"):
            c = _coords(txt(ls, "coordinates"))
            if len(c) > 1: feats.append(dict(t="linea", c=c, n=nombre, color=e.get("linea")))
        for tr in pm.iter("Track"):                                           # gx:Track
            c = []
            for co in tr.iter("coord"):
                p = (co.text or "").split()
                if len(p) >= 2: c.append((float(p[0]), float(p[1])))
            if len(c) > 1: feats.append(dict(t="linea", c=c, n=nombre, color=e.get("linea")))
        for pg in pm.iter("Polygon"):
            ob = pg.find("outerBoundaryIs")
            ext = _coords(txt(ob.find("LinearRing"), "coordinates")) if ob is not None and ob.find("LinearRing") is not None else []
            huecos = [_coords(txt(ib.find("LinearRing"), "coordinates")) for ib in pg.findall("innerBoundaryIs") if ib.find("LinearRing") is not None]
            if len(ext) > 2:
                feats.append(dict(t="poligono", c=[ext] + [h for h in huecos if len(h) > 2], n=nombre,
                                  color=e.get("linea") or e.get("relleno"), relleno=False if e.get("sin_relleno") else (e.get("relleno") or e.get("linea"))))
    return feats


def _leer_gpx(datos):
    raiz = ET.fromstring(datos)
    for el in raiz.iter():
        if isinstance(el.tag, str) and "}" in el.tag: el.tag = el.tag.split("}", 1)[1]
    nom = lambda el: ((el.find("name").text or "").strip() if el.find("name") is not None and el.find("name").text else "")
    feats = []
    for trk in raiz.iter("trk"):
        for seg in trk.findall("trkseg"):
            c = [(float(p.get("lon")), float(p.get("lat"))) for p in seg.iter("trkpt")]
            if len(c) > 1: feats.append(dict(t="linea", c=c, n=nom(trk), color=None))
    for rte in raiz.iter("rte"):
        c = [(float(p.get("lon")), float(p.get("lat"))) for p in rte.iter("rtept")]
        if len(c) > 1: feats.append(dict(t="linea", c=c, n=nom(rte), color=None))
    for w in raiz.iter("wpt"):
        feats.append(dict(t="punto", c=(float(w.get("lon")), float(w.get("lat"))), n=nom(w), color=None))
    return feats


def _nombre_props(pr):
    for k in ("nombre", "name", "Nombre", "NOMBRE", "Name", "NAME", "toponimo", "TOPONIMO", "title", "label"):
        if pr.get(k) not in (None, ""): return str(pr[k])
    return ""


def _leer_geojson(gj):
    feats = []
    lista = gj.get("features") if gj.get("type") == "FeatureCollection" else [gj if gj.get("type") == "Feature" else {"type": "Feature", "geometry": gj, "properties": {}}]
    for f in lista or []:
        g = f.get("geometry") or {}; pr = f.get("properties") or {}
        n = _nombre_props(pr); cl = pr.get("stroke") or pr.get("color") or pr.get("marker-color"); fl = pr.get("fill")
        tipo, cs = g.get("type"), g.get("coordinates") or []
        if tipo == "GeometryCollection":
            feats += _leer_geojson({"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": x, "properties": pr} for x in g.get("geometries", [])]}); continue
        if tipo == "Point": cs, tipo = [cs], "MultiPoint"
        if tipo == "LineString": cs, tipo = [cs], "MultiLineString"
        if tipo == "Polygon": cs, tipo = [cs], "MultiPolygon"
        if tipo == "MultiPoint":
            feats += [dict(t="punto", c=(float(p[0]), float(p[1])), n=n, color=cl) for p in cs if len(p) >= 2]
        elif tipo == "MultiLineString":
            feats += [dict(t="linea", c=[(float(p[0]), float(p[1])) for p in l], n=n, color=cl) for l in cs if len(l) > 1]
        elif tipo == "MultiPolygon":
            for pg in cs:
                anillos = [[(float(p[0]), float(p[1])) for p in r] for r in pg if len(r) > 2]
                if anillos: feats.append(dict(t="poligono", c=anillos, n=n, color=cl, relleno=fl or cl))
    return feats


def _leer_geopandas(ruta):
    import geopandas as gpd
    if ruta.lower().endswith(".zip"): ruta = "zip://" + os.path.abspath(ruta)
    g = gpd.read_file(ruta)
    if g.crs is not None: g = g.to_crs(4326)
    return _leer_geojson(json.loads(g.to_json()))


def leer_capa(ruta):
    """Lista de elementos: dict(t='punto'|'linea'|'poligono', c=coordenadas lon/lat, n=nombre, color=#rrggbb o None[, relleno])."""
    ext = os.path.splitext(ruta)[1].lower()
    if ext not in EXTENSIONES: raise ValueError(f"No sé leer «{os.path.basename(ruta)}». Usa KML, KMZ, GPX, GeoJSON, Shapefile (.zip) o GeoPackage.")
    if ext == ".kmz":
        with zipfile.ZipFile(ruta) as z:
            kmls = [n for n in z.namelist() if n.lower().endswith(".kml")]
            if not kmls: raise ValueError("El KMZ no trae ningún KML dentro.")
            return _leer_kml(z.read("doc.kml" if "doc.kml" in kmls else kmls[0]))
    if ext == ".kml": return _leer_kml(open(ruta, "rb").read())
    if ext == ".gpx": return _leer_gpx(open(ruta, "rb").read())
    if ext in (".geojson", ".json"): return _leer_geojson(json.load(open(ruta, encoding="utf-8")))
    return _leer_geopandas(ruta)


# ----------------------------------------------------------------------------- recorte a la hoja
def _color(c, defecto):
    c = (c or "").strip()
    return c if re.fullmatch(r"#[0-9a-fA-F]{6}", c) else defecto


def capa_en_hoja(ruta, b, salida, indice=1, nombre=None, color=None, usar_colores=True, ancho=4096, Transformer=None):
    """Recorta la capa a la hoja b (UTM 19N) y escribe propia_<indice>.png si hay polígonos. Devuelve el bloque de datos.json o None."""
    from PIL import Image, ImageDraw
    from pipeline import _recortar, _simplificar
    if Transformer is None: from pyproj import Transformer
    feats = leer_capa(ruta)
    nombre = nombre or os.path.splitext(os.path.basename(ruta))[0].replace("_", " ")
    color = _color(color, PALETA[(indice - 1) % len(PALETA)])
    col = (lambda f, k="color": _color(f.get(k), color)) if usar_colores else (lambda f, k="color": color)
    T = Transformer.from_crs(4326, UTM, always_xy=True); W_m, H_m = b[2] - b[0], b[3] - b[1]
    uv = lambda cs: [((x - b[0]) / W_m, (b[3] - y) / H_m) for x, y in zip(*T.transform([c[0] for c in cs], [c[1] for c in cs]))]

    lineas, puntos, n_pol = [], [], 0
    for f in feats:
        if f["t"] != "linea": continue
        q = uv(f["c"]); runs, cur = [], []
        for i in range(len(q) - 1):
            r = _recortar(q[i], q[i + 1])
            if r is None:
                if len(cur) > 1: runs.append(cur)
                cur = []; continue
            a, c2 = r
            if not cur: cur = [a]
            cur.append(c2)
            if c2 != q[i + 1]:
                if len(cur) > 1: runs.append(cur)
                cur = []
        if len(cur) > 1: runs.append(cur)
        runs = [[[round(r[k][0], 5), round(r[k][1], 5)] for k in _simplificar([(u * W_m, v * H_m) for u, v in r], 3.0)] for r in runs]
        runs = [r for r in runs if len(r) > 1]
        if runs: lineas.append(dict(n=f["n"], c=col(f), p=runs))
    for f in feats:
        if f["t"] != "punto" or len(puntos) >= MAX_PUNTOS: continue
        (u, v), = uv([f["c"]])
        if 0 <= u <= 1 and 0 <= v <= 1: puntos.append(dict(n=f["n"], u=round(float(u), 5), v=round(float(v), 5), c=col(f)))
    polis = [f for f in feats if f["t"] == "poligono"]
    archivo = None
    if polis:                                                                   # relleno (alfa 120) y borde (alfa 255) en un PNG alineado con la hoja
        Wp = int(ancho); Hp = int(round(Wp * H_m / W_m)); S = 2                   # dibujado al doble y reducido: bordes suaves
        img = Image.new("RGBA", (Wp * S, Hp * S), (0, 0, 0, 0))
        for f in polis:
            anillos = [[(u * Wp * S, v * Hp * S) for u, v in uv(r)] for r in f["c"]]
            xs = [p[0] for p in anillos[0]]; ys = [p[1] for p in anillos[0]]
            if max(xs) < 0 or min(xs) > Wp * S or max(ys) < 0 or min(ys) > Hp * S: continue
            n_pol += 1
            if f.get("relleno") is not False or not usar_colores:
                capa = Image.new("L", img.size, 0); d = ImageDraw.Draw(capa); d.polygon(anillos[0], fill=120)
                for h in anillos[1:]: d.polygon(h, fill=0)
                rgb = _color(f.get("relleno"), color) if usar_colores else color
                img.paste(Image.new("RGBA", img.size, tuple(int(rgb[i:i + 2], 16) for i in (1, 3, 5)) + (255,)), (0, 0), capa)
            d = ImageDraw.Draw(img); cb = tuple(int(col(f)[i:i + 2], 16) for i in (1, 3, 5)) + (255,)
            for r in anillos: d.line(r + [r[0]], fill=cb, width=3 * S, joint="curve")
        if n_pol:
            archivo = f"propia_{indice}.png"
            img.resize((Wp, Hp), Image.LANCZOS).save(os.path.join(salida, archivo), optimize=True)
    if not (lineas or puntos or archivo):
        print(f"  capa «{nombre}»: no tiene nada dentro de esta hoja ({len(feats)} elementos en el archivo)"); return None
    print(f"  capa «{nombre}»: {sum(len(l['p']) for l in lineas)} tramos de línea, {n_pol} polígonos, {len(puntos)} puntos dentro de la hoja")
    return dict(n=nombre, c=color, l=lineas, pts=puntos, f=archivo, n_pol=n_pol)
