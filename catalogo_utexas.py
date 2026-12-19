"""Catálogo de hojas topográficas 1:50 000 de la República Dominicana (serie E733, NIMA/DMA) de la Biblioteca PCL de la Universidad de Texas.
Lee el índice en línea (con un catálogo incluido como respaldo) y busca hojas por nombre o por código de hoja ("Jarabacoa", "6073 II")."""
import re, json, os, unicodedata, urllib.request
INDICE = "https://maps.lib.utexas.edu/maps/topo/dominican_republic/"
# El sitio filtra navegadores con un reto anti-bots; un cliente tipo curl pasa sin problema.
UA = "curl/8.5.0"
AQUI = os.path.dirname(os.path.abspath(__file__))


def _norm(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _parsear(html):
    out = []
    for m in re.finditer(r'<a href="([^"]+\.pdf)">([^<]+)</a>\s*\(topographic\)\s*Sheet\s*([0-9]{4})\s*([IVX]+),\s*1:50,000\s*\(([\d.]+)MB\)', html, re.I):
        url, nombre, num, rom, mb = m.groups()
        anio = re.search(r"-(\d{4})\.pdf", url)
        out.append(dict(nombre=nombre.strip(), hoja=f"{num} {rom.upper()}", anio=int(anio.group(1)) if anio else None, mb=float(mb),
                        url=url.replace("http://", "https://")))
    return out


def cargar_catalogo(actualizar=True):
    """Devuelve la lista de hojas. Con internet usa el índice vivo; si falla, el catalogo.json incluido."""
    if actualizar:
        try:
            req = urllib.request.Request(INDICE, headers={"User-Agent": UA})
            cat = _parsear(urllib.request.urlopen(req, timeout=30).read().decode("latin-1"))
            if len(cat) > 50:
                return cat
        except Exception as e:
            print("No se pudo leer el índice en línea, uso el catálogo incluido:", e)
    return json.load(open(os.path.join(AQUI, "catalogo.json"), encoding="utf-8"))


def buscar(consulta, catalogo=None, anio=None):
    """Busca por nombre (sin tildes ni mayúsculas, parcial) o por código de hoja ('6073 II'). Devuelve la hoja; si hay varias, avisa y toma la más reciente."""
    cat = catalogo or cargar_catalogo()
    q = _norm(consulta)
    exact = [h for h in cat if _norm(h["nombre"]) == q or _norm(h["hoja"]) == q]
    cand = exact or [h for h in cat if q in _norm(h["nombre"]) or q in _norm(h["hoja"])]
    if anio:
        cand = [h for h in cand if h["anio"] == anio] or cand
    if not cand:
        raise ValueError(f"No hay hojas que coincidan con '{consulta}'. Ejemplos: " + ", ".join(h["nombre"] for h in cat[:8]))
    cand = sorted(cand, key=lambda h: (h["anio"] or 0), reverse=True)
    if len({h["hoja"] for h in cand}) > 1:
        print("Varias coincidencias:", "; ".join(f"{h['nombre']} ({h['hoja']})" for h in cand), "→ uso la primera. Escribe el nombre exacto o el código de hoja.")
    return cand[0]


def descargar(hoja, carpeta="hojas"):
    os.makedirs(carpeta, exist_ok=True)
    dst = os.path.join(carpeta, os.path.basename(hoja["url"]))
    if not os.path.exists(dst) or os.path.getsize(dst) < 1e6:
        req = urllib.request.Request(hoja["url"], headers={"User-Agent": UA})
        datos = urllib.request.urlopen(req, timeout=300).read()
        if not datos.startswith(b"%PDF"):
            raise RuntimeError("El sitio no devolvió un PDF (posible reto anti-bots). Descarga la hoja a mano desde " + INDICE + " y pásala con pdf=...")
        open(dst, "wb").write(datos)
    return dst


SEP = " · "
PROPIO = "Mi propio GeoPDF (pon su nombre en PDF_PROPIO)"


def etiqueta(h):
    """Texto de la hoja en la lista desplegable del cuaderno: 'Bonao · 6172 IV · 1966'."""
    return f"{h['nombre']}{SEP}{h['hoja']}{SEP}{h['anio']}"


def opciones(catalogo=None):
    """Opciones de la lista desplegable, por nombre; la primera es la de subir un GeoPDF propio."""
    cat = catalogo or cargar_catalogo(actualizar=False)
    return [PROPIO] + [etiqueta(h) for h in sorted(cat, key=lambda h: (_norm(h["nombre"]), h["anio"] or 0))]


def desde_opcion(texto, catalogo=None):
    """Convierte la opción elegida ('Bonao · 6172 IV · 1966') en la hoja del catálogo.
    También acepta un nombre o un código escrito a mano ('Jarabacoa', '6073 II'). Devuelve None si es la opción del GeoPDF propio."""
    texto = (texto or "").strip()
    if not texto or texto == PROPIO or texto.lower().startswith("mi propio"):
        return None
    partes = [p.strip() for p in texto.split("·")]
    if len(partes) == 3 and partes[2].isdigit():
        return buscar(partes[1], catalogo, anio=int(partes[2]))
    return buscar(texto, catalogo)
