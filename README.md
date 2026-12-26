# Terreno de papel: cualquier hoja topo 1:50 000 → 3D interactivo
Funciona con las **121 hojas** de la República Dominicana (serie E733, NIMA/DMA) de la Biblioteca PCL (Universidad de Texas), o con otro GeoPDF tuyo.

![Jarabacoa](docs/vista_jarabacoa.png)

## En Google Colab
[![Abrir en Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/Eliu0731/hojatopo_3d/blob/main/terreno_papel_colab.ipynb)

Abre el notebook con el botón y ejecuta las celdas de arriba abajo. La última muestra un **panel**: eliges la hoja en la lista desplegable (nombre · número de hoja · año; la primera opción es para tu propio GeoPDF), marcas qué nombres quieres (**pueblos, picos, montañas, ríos**), el relieve y las capas, y pulsas **Generar 3D**. Una barra de llenado muestra el porcentaje y la etapa; se pone verde al terminar y salen la vista previa y los botones de descarga. El propio notebook descarga el código de este repositorio (no hay que subir ningún zip).

## Qué hace cada archivo
- `pipeline.py` → `preparar(hoja)`: descarga y georreferencia la hoja (GeoPDF/LGIDict, NAD27→WGS84), recorta el marco, baja el relieve (GEM-15 de Google, 15 m, CC BY 4.0; si no responde, AWS Terrarium),
  crea la imagen «actual» (tinte por altura + sombras + curvas), elige cumbres con GeoNames, trae **pueblos y ríos principales** (OpenStreetMap vía Overpass + GeoNames) y escribe la carpeta del visor.
- `plantilla/index.html` → visor three.js (control de edición 1988↔actual, color por altura, relieve, notas con nombre y altura, ríos dibujados sobre el relieve, pueblos, botones Cumbres/Pueblos/Ríos, vuelo guiado).
- Visor: **reproductor** inferior (▶/❚❚, inicio, línea de tiempo con un punto por lugar, velocidad 0,5×–2×), controles laterales (brújula, **2D/3D**, zoom +/−) y un vuelo que en cada lugar hace una toma amplia y una **macro** con profundidad de campo. Con `res_dem=15` (en `preparar` o `RES_DEM` en el cuaderno) se usan los 15 m completos de GEM-15, más fino pero con malla 4× más pesada.
- Satélite (en `capas.py`): `preparar(..., satelite="mixta"|"sentinel"|"esri", ancho_satelite=8192)` monta una imagen satelital sin nubes sobre el relieve (botón **Satélite** con opacidad, o `?satelite=1`). `sentinel`: mediana sin nubes de Sentinel-2 L2A (10 m, Earth Search/AWS, máscara SCL, datos libres). `esri`: Esri World Imagery (~2–3 m con el ancho por defecto; puede traer nubes). `mixta`: Esri como base y Sentinel-2 donde Esri trae nubes y sombras de nube (la zona sustituida es más borrosa, de 10 m). Esri y la mixta requieren respetar los términos de uso de Esri World Imagery. El resto de capas:
- `capas.py` → capas que se encienden y apagan en el visor: **Geología** (unidades de la hoja geológica 1:50 000 del SGN, leída del PDF con `geologia_hoja.py`; el mapa de hojas está en `geo_sgn50.json`) y **Huella construida** (edificios de Overture Maps leídos con duckdb; respaldo: OpenStreetMap). `preparar(..., geologia=True, construida=True)`; en el visor, botones **Geología** (con leyenda y opacidad) y **Huella construida**, o `?geologia=1&huella=1` en la dirección.
- `panel_terreno.py` → `mostrar()`: el panel del cuaderno (hoja, GeoPDF propio, nombres, relieve, capas, botón «Generar 3D», barra de progreso y descargas).
- `visor_local.py` → `previsualizar(visor)`: vista previa del visor dentro de Colab.
- `html_unico.py` → `html_unico(visor)`: convierte el visor en UN solo `.html` (datos, imágenes y three.js incrustados) que se abre con doble clic, sin conexión, con botón/tecla F de pantalla completa.
- En el visor, la barra de controles se oculta con **▾ Ocultar** (o la tecla **H**) y vuelve con **▴ Controles**.
- **● Grabar video** (en la barra): reproduce el vuelo guiado desde el inicio y lo graba con títulos, nombres, la leyenda de cada lugar y los créditos; al terminar el vuelo (o con **■ Detener y guardar**) se descarga. En Chrome y Edge sale en MP4; en otros navegadores, en WebM. La velocidad del reproductor (0,5×–2×) cambia la duración del video. Al lado, **Para X (720p, liviano)** —por defecto: 1280×720 como mucho, ~5 Mbps y, si el vuelo pasa de 2:20, lo acelera lo justo— o **Alta (1080p)**, ~9 Mbps. Desde el marco de Colab la descarga puede bloquearse: usa el `.html` de `html_unico` abierto en Chrome.
- `gem15.py` → celdas y URLs del DTM GEM-15 en el bucket público de Google (se lee solo la ventana de la hoja; por defecto se promedia a 30 m para que el visor no pese; `res_dem=15` da la resolución completa pero 4 veces más vértices).
- `catalogo_utexas.py`, `georef_hoja.py`: catálogo de hojas y georreferenciación.

## Notas
- Las alturas de las cumbres vienen del modelo de elevación (GEM-15, ortométricas EGM96; con `fuente_dem="terrarium"`, SRTM); la hoja impresa puede traer cotas distintas. Para fijar nombre/altura leídos de la hoja usa `EXTRAS` (con `"s": "hoja"`).
- Las hojas llevan la leyenda *Limited distribution*: verifica los términos antes de publicar.
- **Rutas al Pico Duarte** (`rutas/pico_duarte_rutas.geojson`, solo en la hoja de Manabao, 6073 III): La Ciénaga – Pico Duarte – Sabaneta (juanfrias), Mata Grande – Pico Duarte – Ciénaga de Manabao (David Pineda) y Presa de Sabaneta – Pico Duarte – Mata Grande (Cristom), de Wikiloc, las mismas de zona3D. Se recortan a lo que entra en la hoja y se dibujan sobre el relieve en rojo, amarillo y morado. En el visor, el botón **Rutas** abre una casilla por ruta, «Encender/Apagar todas», el grosor y el **Perfil topográfico** (alturas del modelo de elevación de la hoja, no del GPS; al pasar el ratón, un punto blanco marca el lugar en el 3D). Otra hoja puede tener rutas añadiendo `"rutas": ["rutas/archivo.geojson"]` a su entrada en `correcciones_hojas.json`.
- `correcciones_hojas.json`: lo verificado en la hoja impresa por hoja (cotas, cumbres, pueblos que sí figuran, nombres). Se aplica solo al elegir esa hoja.
