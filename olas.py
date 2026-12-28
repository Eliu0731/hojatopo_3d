"""Máscara del mar para el efecto de olas del visor (solo NumPy y Pillow).

mascara_mar() decide qué es mar dentro de la hoja con tres pistas: celdas sin dato en GEM-15 (el DTM no cubre el agua), alturas por
debajo del nivel del mar (Terrarium trae batimetría) y el azul con que la hoja impresa pinta el agua, solo donde el relieve está
casi a nivel del mar. Se queda con el agua que toca el borde de la hoja (el mar abierto), no con lagunas sueltas ni ríos.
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


def mascara_mar(dem, tex=None, sin_dato=None, z_azul=3.0, area_min=0.003):
    """dem: alturas (m) de la hoja; tex: imagen RGB de la hoja impresa; sin_dato: celdas sin dato del DTM. Devuelve bool (h, w) o None si no hay mar."""
    h, w = dem.shape
    cand = dem <= -0.5
    if sin_dato is not None and sin_dato.shape == dem.shape: cand |= sin_dato
    if tex is not None:
        t = np.asarray(Image.fromarray(np.asarray(tex, np.uint8)).resize((w, h), Image.BOX)).astype(np.int16)
        azul = (t[..., 2] - t[..., 0] > 18) & (t[..., 2] >= t[..., 1] - 6)
        cand |= azul & (dem <= z_azul)
    cand = _dilatar(_erosionar(cand, 1), 1)                                   # quita motas: letras azules, ríos finos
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
