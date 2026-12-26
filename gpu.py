"""Detecta si la sesión de Colab tiene GPU NVIDIA, solo para avisarlo en el panel. Terreno de papel no la necesita:
la hoja se prepara en la CPU (NumPy, OpenCV, rasterio) y el 3D lo dibuja la tarjeta gráfica de tu computadora, en el navegador (WebGL)."""
import os, glob, shutil, subprocess

_cache = {}


def _nvidia_smi():
    for c in (shutil.which("nvidia-smi"), "/usr/bin/nvidia-smi", "/opt/bin/nvidia-smi", "/usr/local/nvidia/bin/nvidia-smi"):
        if c and os.path.exists(c): return c
    return None


def _detectar():
    smi = _nvidia_smi()
    if smi:
        for args in (["--query-gpu=name", "--format=csv,noheader"], ["-L"]):
            try:
                r = subprocess.run([smi] + args, capture_output=True, text=True, timeout=20)
                lin = r.stdout.strip().splitlines() if r.returncode == 0 else []
            except Exception:
                lin = []
            if lin and lin[0].strip():
                l = lin[0].strip()
                return l.split(":", 1)[1].split("(UUID")[0].strip() if l.startswith("GPU ") and ":" in l else l
    try:                                                                  # controlador cargado aunque nvidia-smi no responda
        for f in glob.glob("/proc/driver/nvidia/gpus/*/information"):
            for l in open(f):
                if l.startswith("Model:"): return l.split(":", 1)[1].strip()
    except Exception:
        pass
    return None


def nombre_gpu(redetectar=False):
    """Nombre de la GPU (p. ej. «Tesla T4») o None si la sesión no tiene."""
    if redetectar or "nombre" not in _cache:
        _cache["nombre"] = _detectar()
    return _cache["nombre"]
