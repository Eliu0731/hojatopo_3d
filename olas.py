"""Máscara del mar para el efecto de olas del visor (solo NumPy y Pillow).

mascara_mar() decide qué es mar dentro de la hoja con tres pistas: celdas sin dato en GEM-15 (el DTM no cubre el agua), alturas por
debajo del nivel del mar (Terrarium trae batimetría) y el azul con que la hoja impresa pinta el agua, solo donde el relieve está
casi a nivel del mar. Se queda con el agua unida al océano de oceano_rd.png (máscara de todo el país, ~200 m, hecha con la batimetría de AWS Terrarium:
agua bajo el nivel del mar unida al mar abierto), así que no pone olas en el lago Enriquillo, lagunas interiores, salinas ni ríos.
hoja_costera() dice si una hoja del catálogo toca el mar (lo usan el panel y preparar() para ofrecer y activar las olas).
guardar_mar() escribe mar.png: rojo = mar (borde suave), verde = distancia a la costa (0 en la orilla, 255 a 1,5 km o más).
"""
import os
import numpy as np
from PIL import Image, ImageFilter


def _vecinos(m, f):
    """Dilatación (f=np.logical_or) o erosión (f=np.logical_and) 3×3."""
    p = np.pad(m, 1, mode="edge"); out = m.copy()
    for dy in (0, 1, 2):
        for dx in (0, 1, 2):
            out = f(out, p[dy:dy + m.shape[0], dx:dx + m.shape[1]])
    return out


def _dilatar(m, n=1):
    for _ in range(n): m = _vecinos(m, np.logical_or)
    return m


def _erosionar(m, n=1):
    for _ in range(n): m = _vecinos(m, np.logical_and)
    return m


def _reconstruir(semilla, mascara, max_iter=5000):
    """Lo de `mascara` conectado con `semilla` (dilatación geodésica hasta que no cambie)."""
    m = semilla & mascara; antes = -1
    for i in range(max_iter):
        m = _vecinos(m, np.logical_or) & mascara
        if i % 8 == 0:
            s = int(m.sum())
            if s == antes: return m
            antes = s
    return m


# ---- océano de todo el país (oceano_rd.png): blanco = mar abierto; rejilla lon/lat de 0,002° desde (-72,15, 20,15) ----
OC_O, OC_N, OC_RES = -72.15, 20.15, 0.002
_OC = {}


def oceano():
    if "m" not in _OC:
        try: _OC["m"] = np.asarray(Image.open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "oceano_rd.png")).convert("L")) > 127
        except Exception: _OC["m"] = None
    return _OC["m"]


def caja_hoja(codigo):
    """Límites (oeste, sur, este, norte) en grados de una hoja 1:50 000 como «6073 III»: columnas de 30', filas de 20',
    cuadrantes de 15' × 10' (I noreste, II sureste, III suroeste, IV noroeste)."""
    import re
    m = re.match(r"\s*(\d\d)(\d\d)\s*(IV|III|II|I)\s*$", str(codigo or ""))
    if not m: return None
    col, fila, q = int(m[1]), int(m[2]), m[3]
    o = -101 + 0.5 * col + (0.25 if q in ("I", "II") else 0); s = -16 / 3 + fila / 3 + (1 / 6 if q in ("I", "IV") else 0)
    return o, s, o + 0.25, s + 1 / 6


def fraccion_oceano(o, s, e, n):
    oc = oceano()
    if oc is None: return None
    j0, j1 = int((o - OC_O) / OC_RES), int(np.ceil((e - OC_O) / OC_RES)); i0, i1 = int((OC_N - n) / OC_RES), int(np.ceil((OC_N - s) / OC_RES))
    j0, i0 = max(j0, 0), max(i0, 0); j1, i1 = min(j1, oc.shape[1]), min(i1, oc.shape[0])
    if j1 <= j0 or i1 <= i0: return None
    return float(oc[i0:i1, j0:j1].mean())


def hoja_costera(codigo, minimo=0.003):
    c = caja_hoja(codigo)
    f = fraccion_oceano(*c) if c else None
    return bool(f is not None and f > minimo)


def utm_a_lonlat(x, y, zona=19):
    """UTM norte (WGS 84) a grados, con las fórmulas de Snyder (precisión de centímetros; sin pyproj)."""
    a, f, k0 = 6378137.0, 1 / 298.257223563, 0.9996; e2 = f * (2 - f); ep2 = e2 / (1 - e2)
    x = np.asarray(x, float) - 500000.0; M = np.asarray(y, float) / k0
    mu = M / (a * (1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256)); e1 = (1 - np.sqrt(1 - e2)) / (1 + np.sqrt(1 - e2))
    p1 = mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * np.sin(2 * mu) + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32) * np.sin(4 * mu) + (151 * e1 ** 3 / 96) * np.sin(6 * mu) + (1097 * e1 ** 4 / 512) * np.sin(8 * mu)
    C1 = ep2 * np.cos(p1) ** 2; T1 = np.tan(p1) ** 2; N1 = a / np.sqrt(1 - e2 * np.sin(p1) ** 2); R1 = a * (1 - e2) / (1 - e2 * np.sin(p1) ** 2) ** 1.5; D = x / (N1 * k0)
    lat = p1 - (N1 * np.tan(p1) / R1) * (D ** 2 / 2 - (5 + 3 * T1 + 10 * C1 - 4 * C1 ** 2 - 9 * ep2) * D ** 4 / 24 + (61 + 90 * T1 + 298 * C1 + 45 * T1 ** 2 - 252 * ep2 - 3 * C1 ** 2) * D ** 6 / 720)
    lon = (D - (1 + 2 * T1 + C1) * D ** 3 / 6 + (5 - 2 * C1 + 28 * T1 - 3 * C1 ** 2 + 8 * ep2 + 24 * T1 ** 2) * D ** 5 / 120) / np.cos(p1)
    return np.degrees(lon) + (zona * 6 - 183), np.degrees(lat)


def oceano_en_hoja(b, forma, zona=19):
    """El océano del país en la rejilla (h, w) de la hoja; b = (oeste, sur, este, norte) en metros UTM. None si la hoja cae fuera."""
    oc = oceano()
    if oc is None: return None
    h, w = forma
    xs = b[0] + (np.arange(w) + 0.5) * (b[2] - b[0]) / w; ys = b[3] - (np.arange(h) + 0.5) * (b[3] - b[1]) / h
    X, Y = np.meshgrid(xs, ys); lon, lat = utm_a_lonlat(X, Y, zona)
    j = np.floor((lon - OC_O) / OC_RES).astype(int); i = np.floor((OC_N - lat) / OC_RES).astype(int)
    dentro = (i >= 0) & (j >= 0) & (i < oc.shape[0]) & (j < oc.shape[1])
    if not dentro.any(): return None
    out = np.zeros((h, w), bool); out[dentro] = oc[i[dentro], j[dentro]]
    return out


def costera_utm(b, minimo=0.003, zona=19):
    m = oceano_en_hoja(b, (60, 60), zona)
    return bool(m is not None and m.mean() > minimo)


def mascara_mar(dem, tex=None, sin_dato=None, z_azul=3.0, area_min=0.003, oceano_hoja=None, res=30.0):
    """dem: alturas (m) de la hoja; tex: imagen RGB de la hoja impresa; sin_dato: celdas sin dato del DTM; oceano_hoja: océano del país
    en la misma rejilla (oceano_en_hoja); res: metros por celda. Devuelve bool (h, w) o None si no hay mar."""
    h, w = dem.shape
    cand = dem <= -0.5
    if sin_dato is not None and sin_dato.shape == dem.shape: cand |= sin_dato
    if tex is not None:
        t = np.asarray(Image.fromarray(np.asarray(tex, np.uint8)).resize((w, h), Image.BOX)).astype(np.int16)
        azul = (t[..., 2] - t[..., 0] > 18) & (t[..., 2] >= t[..., 1] - 6)
        cand |= azul & (dem <= z_azul)
    cand = _dilatar(_erosionar(cand, 1), 1)                                   # quita motas: letras azules, ríos finos
    if oceano_hoja is not None and oceano_hoja.shape == dem.shape:
        if not oceano_hoja.any(): return None
        k = max(1, int(round(400 / res)))                                    # la máscara del país es gruesa (~200 m): se siembra lejos de su orilla
        semilla = _erosionar(oceano_hoja, k)
        if not semilla.any(): semilla = oceano_hoja
        mar = _reconstruir(semilla, cand) & _dilatar(oceano_hoja, max(1, int(round(1200 / res))))   # nada de agua tierra adentro (lagunas, salinas)
    else:                                                                     # fuera del país: el agua que toca el borde de la hoja
        semilla = np.zeros_like(cand); semilla[0, :] = semilla[-1, :] = True; semilla[:, 0] = semilla[:, -1] = True
        mar = _reconstruir(semilla, cand)
    if mar.sum() < area_min * h * w: return None
    return _erosionar(_dilatar(mar, 2), 2)                                    # cierra huecos pequeños (islotes de 1 píxel, muelles)


def guardar_mar(mar, res, salida, ancho=2048, dist_max=1500.0):
    """Escribe mar.png a `ancho` píxeles. res = metros por celda de `mar`. Devuelve el bloque para datos.json."""
    h, w = mar.shape
    k = max(1, int(np.ceil(dist_max / res))); dist = np.zeros((h, w), np.float32); m = mar.copy()
    for i in range(k):                                                         # distancia a la costa por erosiones sucesivas
        m = _erosionar(m, 1); dist += m
        if not m.any(): break
    alto = int(round(ancho * h / w))
    r = Image.fromarray((mar * 255).astype(np.uint8)).resize((ancho, alto), Image.BILINEAR).filter(ImageFilter.GaussianBlur(1.5))
    g = Image.fromarray(np.clip(dist / k * 255, 0, 255).astype(np.uint8)).resize((ancho, alto), Image.BILINEAR).filter(ImageFilter.GaussianBlur(2))
    Image.merge("RGB", (r, g, Image.new("L", (ancho, alto), 0))).save(os.path.join(salida, "mar.png"), optimize=True)
    return dict(f="mar.png", pct=round(float(mar.mean()) * 100, 1))
