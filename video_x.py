"""Convierte un video grabado en el visor (MP4 o WebM) en un MP4 listo para X: H.264 (yuv420p), 30 cuadros por segundo fijos,
sin audio, como mucho 1280×720 (o 1920×1080 en «alta») y 2:20, con el índice al principio para que X lo procese rápido.

    from video_x import preparar_para_x
    salida = preparar_para_x("villa_altagracia_vuelo.webm")          # → villa_altagracia_vuelo_para_x.mp4
"""
import os, re, json, subprocess

LIMITE_X = 140.0          # segundos (2:20)
CALIDADES = {"x": dict(caja=(1280, 720), crf=23, maxrate="6M", bufsize="12M"),
             "alta": dict(caja=(1920, 1080), crf=21, maxrate="10M", bufsize="20M")}


def _sondear(ruta):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:format=duration",
                        "-of", "json", ruta], capture_output=True, text=True)
    d = json.loads(r.stdout or "{}")
    st = (d.get("streams") or [{}])[0]; dur = d.get("format", {}).get("duration")
    try: dur = float(dur)
    except (TypeError, ValueError): dur = None
    return st.get("width"), st.get("height"), dur


def _duracion_lenta(ruta):
    """Los WebM de MediaRecorder a veces no dicen cuánto duran: se lee el archivo entero para saberlo."""
    r = subprocess.run(["ffmpeg", "-i", ruta, "-map", "0:v:0", "-c", "copy", "-f", "null", "-"], capture_output=True, text=True)
    t = re.findall(r"time=(\d+):(\d+):([\d.]+)", r.stderr)
    return int(t[-1][0]) * 3600 + int(t[-1][1]) * 60 + float(t[-1][2]) if t else None


def preparar_para_x(ruta, calidad="x", salida=None, ajustar_duracion=True, progreso=None):
    """Devuelve la ruta del MP4 nuevo. Si el video dura más de 2:20 y `ajustar_duracion`, lo acelera lo justo para que quepa
    (si no, lo corta en 2:20). progreso(fraccion, texto) recibe el avance, para la barra del cuaderno."""
    c = CALIDADES.get(calidad, CALIDADES["x"])
    w, h, dur = _sondear(ruta)
    if not w: raise ValueError(f"«{os.path.basename(ruta)}» no parece un video.")
    if not dur: dur = _duracion_lenta(ruta)
    vertical = h > w
    bw, bh = (c["caja"][1], c["caja"][0]) if vertical else c["caja"]
    acel = 1.0
    if dur and dur > LIMITE_X - 1:
        acel = dur / (LIMITE_X - 2) if ajustar_duracion else 1.0
    salida = salida or re.sub(r"\.(mp4|webm|mov|mkv)$", "", ruta, flags=re.I) + "_para_x.mp4"
    filtros = [f"setpts=PTS/{acel:.4f}"] if acel > 1 else []
    filtros += [f"scale=w='min({bw},iw)':h='min({bh},ih)':force_original_aspect_ratio=decrease:flags=lanczos",
                "scale=trunc(iw/2)*2:trunc(ih/2)*2", "fps=30", "format=yuv420p"]
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", ruta, "-map", "0:v:0", "-an", "-vf", ",".join(filtros),
           "-c:v", "libx264", "-preset", "medium", "-profile:v", "high", "-level", "4.1", "-crf", str(c["crf"]),
           "-maxrate", c["maxrate"], "-bufsize", c["bufsize"], "-g", "60", "-movflags", "+faststart",
           "-t", f"{LIMITE_X:.0f}", "-progress", "pipe:1", "-nostats", salida]
    total = min(LIMITE_X, (dur or LIMITE_X) / acel)
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    for linea in p.stdout:
        m = re.match(r"out_time_(?:us|ms)=(\d+)", linea.strip())
        if m and progreso:
            progreso(min(0.99, int(m.group(1)) / 1e6 / total), "Convirtiendo el video…")
    err = p.stderr.read(); p.wait()
    if p.returncode != 0: raise RuntimeError("ffmpeg no pudo convertir el video: " + err.strip()[-300:])
    if progreso: progreso(1.0, "Listo")
    return salida, dict(acelerado=round(acel, 2) if acel > 1 else None, mb=round(os.path.getsize(salida) / 1e6, 1),
                        segundos=round(total, 1), dur_original=round(dur, 1) if dur else None)


def panel_subir(calidad="x"):
    """Celda del cuaderno: sube el video, lo convierte con una barra de progreso y lo descarga."""
    import html
    import ipywidgets as W
    from IPython.display import display
    from google.colab import files
    print("Elige el video que grabaste en el visor (MP4 o WebM)…")
    subidos = files.upload()
    if not subidos: print("No subiste ningún video."); return
    for nombre in subidos:
        barra = W.FloatProgress(value=0, min=0, max=1, bar_style="info", layout=W.Layout(width="440px")); txt = W.HTML()
        display(W.VBox([W.HTML(f"<b>{html.escape(nombre)}</b>"), W.HBox([barra, txt])]))
        def prog(f, t, barra=barra, txt=txt):
            barra.value = f; txt.value = f"<small>{round(f * 100)} % · {html.escape(t)}</small>"
        try:
            ruta, info = preparar_para_x(nombre, calidad=calidad, progreso=prog)
        except Exception as e:
            barra.bar_style = "danger"; txt.value = f"<span style='color:#c0392b'><small>{html.escape(str(e)[:250])}</small></span>"; continue
        barra.bar_style = "success"
        extra = f" · acelerado {str(info['acelerado']).replace('.', ',')}× para que dure 2:18" if info["acelerado"] else ""
        txt.value = f"<small>Listo: {info['mb']:.1f} MB · {info['segundos']:.0f} s{extra}</small>".replace(".", ",", 1)
        files.download(ruta)
