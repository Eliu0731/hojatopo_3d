"""Panel de Colab de «Terreno de papel»: eliges la hoja y las opciones, pulsas «Generar 3D» y una barra muestra el avance.

    import panel_terreno as pt
    pt.mostrar()                       # o pt.mostrar(extras=EXTRAS, excluir=EXCLUIR, ...) con tus correcciones
"""
import os, re, json, html, shutil, traceback

import catalogo_utexas as cat

SATELITES = [("Mixta: Esri nítida + Sentinel-2 donde hay nubes", "mixta"),
             ("Sentinel-2 sin nubes (10 m, libre)", "sentinel"),
             ("Esri World Imagery (la más nítida, puede traer nubes)", "esri"),
             ("Ninguna", None)]
EXT_CAPAS = (".kml", ".kmz", ".gpx", ".geojson", ".json", ".zip", ".gpkg")
DEMS = [("GEM-15 de Google (15 m)", "gem15"), ("AWS Terrarium (SRTM, 30 m)", "terrarium")]
ULTIMO = {}                     # la última escena generada: {"visor": carpeta, "titulo": ..., "slug": ...}


AZUL = "#1a73e8"


def aviso_gpu(nombre):
    """Recuadro azul si la sesión tiene GPU (mismo estilo que Mapas Atlas y mapas geológicos); si no, un aviso gris de que no hace falta."""
    if nombre:
        return (f"<div style='font:13px sans-serif;color:#0b57d0;background:#e8f0fe;border-left:4px solid {AZUL};padding:6px 10px;width:480px'>"
                f"<b>GPU activa:</b> {html.escape(nombre)}. Terreno de papel no la necesita: la hoja se prepara en la CPU y el 3D lo dibuja "
                "la tarjeta gráfica de tu computadora, en el navegador.</div>")
    return ("<div style='font:13px sans-serif;color:#444;background:#f1f3f4;border-left:4px solid #9aa0a6;padding:6px 10px;width:480px'>"
            "<b>Sin GPU en esta sesión.</b> No hace falta: este cuaderno funciona igual con la CPU, y el 3D lo dibuja tu navegador.</div>")


def _en_colab():
    try:
        import google.colab  # noqa: F401
        return True
    except ImportError:
        return False


def _slug(texto):
    return re.sub(r"[^a-z0-9]+", "_", cat._norm(texto)).strip("_") or "hoja"


def mostrar(hoja_inicial="Bonao", extras=None, excluir=(), pueblos_extra=None, excluir_pueblos=(), excluir_rios=(), trabajo="trabajo"):
    """Muestra el panel. Las correcciones (EXTRAS, EXCLUIR, PUEBLOS_EXTRA, EXCLUIR_PUEBLOS, EXCLUIR_RIOS) vienen de la celda del cuaderno."""
    import importlib
    import ipywidgets as W
    from IPython.display import display, HTML
    importlib.reload(cat)                                               # usa la versión recién descargada
    try:
        import pipeline; importlib.reload(pipeline)
    except ImportError as e:
        print("Falta instalar algo (corre la celda 1):", e)
    colab = _en_colab()
    est = {"description_width": "130px"}
    lay = W.Layout(width="480px")
    corto = W.Layout(width="235px")

    # ---------------- hoja
    ops = cat.opciones(cat.cargar_catalogo(actualizar=False))
    inicial = next((o for o in ops if o.startswith(hoja_inicial + cat.SEP)), ops[1])
    hoja = W.Dropdown(options=ops, value=inicial, description="Hoja", style=est, layout=lay)
    hoja_txt = W.HTML("<small>121 hojas 1:50 000 (nombre · número de hoja · año). La primera opción es para tu propio GeoPDF.</small>")
    sube = W.FileUpload(accept=".pdf", multiple=False, description="Subir GeoPDF")
    ruta_pdf = W.Text(description="o archivo en Colab", placeholder="mi_hoja.pdf o /content/drive/…", style=est, layout=lay)
    titulo = W.Text(description="Título", placeholder="(si lo dejas vacío, el nombre del archivo)", style=est, layout=lay)
    propio_txt = W.HTML("<small>Para archivos grandes, súbelo a la carpeta de Colab (o a Drive) y escribe su nombre o ruta.</small>")
    caja_propio = W.VBox([sube, ruta_pdf, titulo, propio_txt])
    autor = W.Text(description="Firma (créditos)", placeholder="@usuario", style=est, layout=lay)

    def al_hoja(_=None):
        caja_propio.layout.display = "" if hoja.value == cat.PROPIO else "none"
    hoja.observe(al_hoja, names="value"); al_hoja()

    # ---------------- nombres
    c_pueblos = W.Checkbox(value=True, description="Pueblos", indent=False, layout=W.Layout(width="110px"))
    c_picos = W.Checkbox(value=True, description="Picos", indent=False, layout=W.Layout(width="110px"))
    c_montanas = W.Checkbox(value=True, description="Montañas", indent=False, layout=W.Layout(width="110px"))
    c_rios = W.Checkbox(value=True, description="Ríos", indent=False, layout=W.Layout(width="110px"))
    n_picos = W.IntSlider(value=18, min=1, max=40, description="Cumbres", style=est, layout=lay)
    sep_km = W.FloatSlider(value=1.7, min=0.5, max=5.0, step=0.1, description="Separación (km)", style=est, layout=lay)
    n_pueblos = W.IntSlider(value=10, min=1, max=30, description="Pueblos", style=est, layout=lay)
    n_rios = W.IntSlider(value=7, min=1, max=20, description="Ríos", style=est, layout=lay)
    c_rutas = W.Checkbox(value=True, description="Rutas al Pico Duarte (La Ciénaga, Mata Grande y Sabaneta)", indent=False, layout=W.Layout(width="480px"))
    c_olas = W.Checkbox(value=True, description="Olas animadas en el mar (hojas con costa)", indent=False, layout=W.Layout(width="480px"))
    c_lluvia = W.Checkbox(value=False, description="Lluvia animada (se enciende y apaga en el visor con «Lluvia»)", indent=False, layout=W.Layout(width="480px"))
    try: _corr = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "correcciones_hojas.json"), encoding="utf-8"))
    except Exception: _corr = {}
    con_rutas = {k for k, v in _corr.items() if v.get("rutas")}; con_olas = {k for k, v in _corr.items() if v.get("olas")}
    try: import olas as _olas; _costera = _olas.hoja_costera
    except Exception: _costera = lambda codigo: False

    def al_rutas(_=None):
        try: h = cat.desde_opcion(hoja.value, cat.cargar_catalogo(actualizar=False))
        except Exception: h = None
        c_rutas.layout.display = "" if h and h["hoja"] in con_rutas else "none"
        c_olas.layout.display = "" if (h is None and hoja.value == cat.PROPIO) or (h and (h["hoja"] in con_olas or _costera(h["hoja"]))) else "none"
    hoja.observe(al_rutas, names="value"); al_rutas()
    nombres_txt = W.HTML("<small>Picos y montañas salen de GeoNames con la altura del relieve; pueblos y ríos, de OpenStreetMap y GeoNames. "
                         "En el visor se encienden y apagan con sus botones. Las rutas solo salen en la hoja de Manabao.</small>")

    def al_nombres(_=None):
        n_picos.disabled = sep_km.disabled = not (c_picos.value or c_montanas.value)
        n_pueblos.disabled = not c_pueblos.value; n_rios.disabled = not c_rios.value
    for c in (c_pueblos, c_picos, c_montanas, c_rios): c.observe(al_nombres, names="value")
    al_nombres()

    # ---------------- relieve y capas
    dem = W.Dropdown(options=DEMS, value="gem15", description="Relieve", style=est, layout=lay)
    res_dem = W.Dropdown(options=[("30 m (ligero, recomendado)", 30), ("20 m", 20), ("15 m (más fino, 4× más pesado)", 15)], value=30,
                         description="Malla", style=est, layout=lay)
    satelite = W.Dropdown(options=SATELITES, value="mixta", description="Satélite", style=est, layout=lay)
    res_sat = W.Dropdown(options=[4096, 6144, 8192, 12288], value=8192, description="Ancho satélite (px)", style=est, layout=lay)
    geologia = W.Checkbox(value=True, description="Geología (hoja 1:50 000 del SGN)", indent=False, layout=corto)
    construida = W.Checkbox(value=True, description="Huella construida", indent=False, layout=corto)
    capas_info = W.HTML("<small>Esri y la mixta usan teselas de Esri World Imagery: revisa sus términos antes de publicar. "
                       "No todas las hojas tienen geología del SGN; si falta, sigue sin esa capa.</small>")
    res_sat.layout.display = ""
    satelite.observe(lambda _: setattr(res_sat.layout, "display", "none" if satelite.value is None else ""), names="value")

    # ---------------- mis capas (opcional): KML, KMZ, GPX, GeoJSON, Shapefile (.zip) o GeoPackage montados sobre la hoja
    sube_capa = W.FileUpload(accept=",".join(EXT_CAPAS), multiple=True, description="Subir capa")
    ruta_capa = W.Text(description="o archivo en Colab", placeholder="mi_capa.kmz; /content/drive/MyDrive/…", style=est, layout=lay)
    color_capa = W.ColorPicker(value="#ff2d95", description="Color", concise=False, style=est, layout=W.Layout(width="260px"))
    colores_archivo = W.Checkbox(value=True, description="Usar los colores del archivo (si los trae)", indent=False, layout=W.Layout(width="320px"))
    b_quitar = W.Button(description="Quitar capas", icon="times", layout=W.Layout(width="140px"))
    capas_txt = W.HTML("<small>Opcional: hasta 3 archivos. Líneas y polígonos se dibujan sobre el relieve y los puntos salen con su nombre; "
                       "en el visor se encienden con «Mis capas». Se recortan a la hoja que elijas. No hace falta subir nada para generar.</small>")

    def _archivos_capa():
        v = sube_capa.value
        lista = [(n, d["content"]) for n, d in v.items()] if isinstance(v, dict) else [(d["name"], d["content"]) for d in v]
        rutas = []
        if lista:
            os.makedirs(os.path.join(trabajo, "capas_propias"), exist_ok=True)
            for n, contenido in lista:
                dst = os.path.join(trabajo, "capas_propias", os.path.basename(n)); open(dst, "wb").write(bytes(contenido)); rutas.append(dst)
        for r in [x.strip() for x in ruta_capa.value.split(";") if x.strip()]:
            if not os.path.exists(r) and os.path.exists(os.path.join("/content", r)): r = os.path.join("/content", r)
            if not os.path.exists(r): raise FileNotFoundError(f"No encuentro la capa «{r}». Súbela a la carpeta de Colab o escribe su ruta completa.")
            rutas.append(r)
        return rutas[:3]

    def al_subir_capa(_=None):
        try: n = [d["name"] for d in sube_capa.value] if not isinstance(sube_capa.value, dict) else list(sube_capa.value)
        except Exception: n = []
        if n: capas_txt.value = "<small>Lista para montar: " + html.escape(", ".join(n[:3])) + (" (solo se usan las 3 primeras)" if len(n) > 3 else "") + ". Pulsa «Generar 3D».</small>"
    sube_capa.observe(al_subir_capa, names="value")

    def quitar(_=None):
        try: sube_capa.value = ()                                       # ipywidgets 8
        except Exception:
            try: sube_capa.value.clear(); sube_capa._counter = 0         # ipywidgets 7
            except Exception: pass
        ruta_capa.value = ""; capas_txt.value = "<small>Sin capas propias.</small>"
    b_quitar.on_click(quitar)

    # ---------------- generar
    b_gen = W.Button(description="Generar 3D", button_style="primary", icon="cube", layout=W.Layout(width="200px", height="38px"))
    barra = W.FloatProgress(value=0, min=0, max=1, bar_style="info", layout=W.Layout(width="480px"))
    txt = W.HTML()
    registro = W.Output(layout=W.Layout(max_height="260px", overflow="auto"))
    caja_reg = W.Accordion(children=[registro]); caja_reg.set_title(0, "Registro (detalles del proceso)"); caja_reg.selected_index = None
    salida = W.Output()

    def _prog(f, t):
        barra.value = max(0.0, min(1.0, f)); txt.value = f"<small>{round(barra.value * 100)} % · {html.escape(t)}</small>"

    def _pdf_propio():
        v = sube.value
        archivos = [(n, d["content"]) for n, d in v.items()] if isinstance(v, dict) else [(d["name"], d["content"]) for d in v]
        if archivos:
            n, contenido = archivos[0]
            os.makedirs(os.path.join(trabajo, "propios"), exist_ok=True)
            dst = os.path.join(trabajo, "propios", os.path.basename(n))
            open(dst, "wb").write(bytes(contenido)); return dst, os.path.splitext(os.path.basename(n))[0]
        r = ruta_pdf.value.strip()
        if r:
            if not os.path.exists(r) and os.path.exists(os.path.join("/content", r)): r = os.path.join("/content", r)
            if not os.path.exists(r): raise FileNotFoundError(f"No encuentro el archivo «{r}». Súbelo a la carpeta de Colab o escribe su ruta completa.")
            return r, os.path.splitext(os.path.basename(r))[0]
        raise ValueError("Elegiste «Mi propio GeoPDF»: súbelo con el botón o escribe el nombre del archivo.")

    def generar(_=None):
        from pipeline import preparar
        b_gen.disabled = True; barra.value = 0; barra.bar_style = "info"; txt.value = "<small>Empezando…</small>"
        registro.clear_output(); salida.clear_output()
        try:
            info = cat.desde_opcion(hoja.value, cat.cargar_catalogo(actualizar=False))
            pdf = None
            if info is None:
                pdf, nombre_archivo = _pdf_propio(); tit = titulo.value.strip() or nombre_archivo
            else:
                tit = info["nombre"]
            slug = _slug(tit)
            propias = [dict(ruta=r, color=color_capa.value, usar_colores=colores_archivo.value) for r in _archivos_capa()]
            with registro:
                visor = preparar(hoja=info["hoja"] if info else None, anio=info["anio"] if info else None, pdf=pdf,
                                 titulo=tit if pdf else None, salida=f"visor_{slug}", autor=autor.value.strip(), trabajo=trabajo,
                                 n_picos=n_picos.value, sep_km=sep_km.value, extras=extras, excluir=excluir,
                                 n_pueblos=n_pueblos.value, n_rios=n_rios.value, osm=c_pueblos.value or c_rios.value,
                                 pueblos_extra=pueblos_extra, excluir_pueblos=excluir_pueblos, excluir_rios=excluir_rios,
                                 capa_picos=c_picos.value, capa_montanas=c_montanas.value, capa_pueblos=c_pueblos.value, capa_rios=c_rios.value,
                                 capa_rutas=c_rutas.value, olas=None if c_olas.value else False, lluvia=c_lluvia.value,
                                 fuente_dem=dem.value, res_dem=float(res_dem.value),
                                 geologia=geologia.value, construida=construida.value,
                                 satelite=satelite.value, ancho_satelite=int(res_sat.value), progreso=_prog,
                                 capas_propias=propias)
            ULTIMO.update(visor=visor, titulo=tit, slug=slug)
            extra = ""
            if propias:                                                 # dice qué quedó de tus capas dentro de la hoja
                try: montadas = json.load(open(os.path.join(visor, "datos.json"), encoding="utf-8")).get("propias") or []
                except Exception: montadas = []
                def _cuenta(m):
                    d = [(len(m.get("pts") or []), "punto", "puntos"), (len(m.get("l") or []), "línea", "líneas"), (m.get("n_pol") or 0, "polígono", "polígonos")]
                    return ", ".join(f"{k} {a if k == 1 else b}" for k, a, b in d if k)
                extra = (" · Mis capas: " + "; ".join(f"{m['n']} ({_cuenta(m)})" for m in montadas)) if montadas else \
                        " · tu capa no tiene nada dentro de esta hoja (mira el Registro)"
            _prog(1, f"Listo: {tit}{extra}"); barra.bar_style = "success"
            with salida:
                _mostrar_resultado(visor, slug, colab)
        except Exception as e:
            barra.bar_style = "danger"; txt.value = f"<span style='color:#c0392b'><small>Error: {html.escape(str(e)[:300])}</small></span>"
            with registro: traceback.print_exc()
            caja_reg.selected_index = 0
        finally:
            b_gen.disabled = False
    b_gen.on_click(generar)

    try:
        import gpu as gpu_mod; nombre_gpu = gpu_mod.nombre_gpu()
    except Exception:
        nombre_gpu = None
    ui = W.VBox([
        W.HTML("<h3 style='margin:4px 0'>Terreno de papel · hoja topográfica 1:50 000 → 3D interactivo</h3>"),
        W.HTML(aviso_gpu(nombre_gpu)),
        W.HTML("<b>Hoja</b>"), hoja, hoja_txt, caja_propio, autor,
        W.HTML("<b>Nombres en el mapa</b>"), W.HBox([c_pueblos, c_picos, c_montanas, c_rios]), c_rutas, c_olas, n_picos, sep_km, n_pueblos, n_rios, nombres_txt,
        W.HTML("<b>Relieve</b>"), dem, res_dem,
        W.HTML("<b>Capas del visor</b>"), satelite, res_sat, W.HBox([geologia, construida]), c_lluvia, capas_info,
        W.HTML("<b>Mis capas (opcional): KML, KMZ, GPX, GeoJSON, Shapefile .zip o GeoPackage</b>"), W.HBox([sube_capa, b_quitar]), ruta_capa, W.HBox([color_capa, colores_archivo]), capas_txt,
        b_gen, barra, txt, caja_reg, salida,
    ])
    display(ui)


def _mostrar_resultado(visor, slug, colab):
    """Vista previa del visor y botones para descargarlo."""
    import ipywidgets as W
    from IPython.display import display, HTML
    if colab:
        from visor_local import previsualizar
        previsualizar(visor)
    else:
        display(HTML(f"<small>Visor listo en <code>{html.escape(visor)}</code>.</small>"))
    b_html = W.Button(description="Descargar un solo .html", icon="download", layout=W.Layout(width="230px"))
    b_zip = W.Button(description="Descargar carpeta (.zip)", icon="download", layout=W.Layout(width="230px"))
    estado = W.HTML()

    def bajar_html(_):
        try:
            from html_unico import html_unico
            estado.value = "<small>Armando el .html…</small>"
            ruta = html_unico(visor, f"{slug}.html")
            estado.value = f"<small><code>{html.escape(ruta)}</code> se abre con doble clic, sin conexión (tecla F: pantalla completa).</small>"
            if colab:
                from google.colab import files; files.download(ruta)
        except Exception as e:
            estado.value = f"<span style='color:#c0392b'><small>{html.escape(str(e)[:200])}</small></span>"

    def bajar_zip(_):
        try:
            ruta = shutil.make_archive(visor, "zip", visor)
            estado.value = f"<small><code>{html.escape(ruta)}</code>: la carpeta del visor, lista para GitHub Pages.</small>"
            if colab:
                from google.colab import files; files.download(ruta)
        except Exception as e:
            estado.value = f"<span style='color:#c0392b'><small>{html.escape(str(e)[:200])}</small></span>"
    b_html.on_click(bajar_html); b_zip.on_click(bajar_zip)
    display(W.HBox([b_html, b_zip]), estado)
