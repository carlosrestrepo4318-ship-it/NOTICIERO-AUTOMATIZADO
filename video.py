import os
import io
import json
import datetime
import subprocess
import requests
from PIL import Image, ImageDraw, ImageFont

GEMINI = os.environ["GEMINI_API_KEY"].strip()
PIXABAY = os.environ["PIXABAY_API_KEY"].strip()
ANCHO, ALTO = 1920, 1080
NOMBRE = "NOTICIERO"
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre"]

with open("guion.txt", encoding="utf-8") as f:
    guion = f.read()

def pedir_palabras():
    prompt = ("Lee este guion de noticiero y devuelve SOLO una lista JSON de 8 terminos "
              "de busqueda en ingles, de 1 a 3 palabras cada uno, para buscar fotos "
              "que ilustren las noticias en el mismo orden en que aparecen. "
              "No uses nombres de personas.\n\n" + guion)
    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent"
    try:
        r = requests.post(url, headers={"x-goog-api-key": GEMINI}, timeout=120, json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json"},
        })
        r.raise_for_status()
        texto = r.json()["candidates"][0]["content"]["parts"][0]["text"]
        palabras = json.loads(texto)
        if isinstance(palabras, list) and palabras:
            return [str(p) for p in palabras][:8]
    except Exception as e:
        print("No se pudieron sacar palabras:", e)
    return ["colombia city", "world news", "government", "economy",
            "soccer", "stadium", "technology", "health"]

def buscar_foto(palabra, usadas):
    try:
        r = requests.get("https://pixabay.com/api/", timeout=60, params={
            "key": PIXABAY, "q": palabra, "image_type": "photo",
            "orientation": "horizontal", "safesearch": "true", "per_page": 10,
        })
        r.raise_for_status()
        for hit in r.json().get("hits", []):
            enlace = hit.get("largeImageURL")
            if enlace and enlace not in usadas:
                return enlace
    except Exception as e:
        print("Error buscando foto de", palabra, ":", e)
    return None

def fuente(tam):
    ruta = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    if os.path.exists(ruta):
        return ImageFont.truetype(ruta, tam)
    return ImageFont.load_default()

hoy = datetime.datetime.utcnow() - datetime.timedelta(hours=5)
fecha = f"{hoy.day} de {MESES[hoy.month - 1]} de {hoy.year}"

def preparar(img):
    img = img.convert("RGB")
    escala = max(ANCHO / img.width, ALTO / img.height)
    img = img.resize((int(img.width * escala) + 1, int(img.height * escala) + 1))
    x = (img.width - ANCHO) // 2
    y = (img.height - ALTO) // 2
    img = img.crop((x, y, x + ANCHO, y + ALTO))
    capa = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
    d = ImageDraw.Draw(capa)
    d.rectangle([0, ALTO - 150, ANCHO, ALTO], fill=(10, 20, 60, 210))
    d.rectangle([0, ALTO - 150, 25, ALTO], fill=(220, 30, 40, 255))
    d.text((60, ALTO - 130), NOMBRE, font=fuente(60), fill="white")
    d.text((62, ALTO - 60), fecha, font=fuente(34), fill=(220, 220, 220))
    return Image.alpha_composite(img.convert("RGBA"), capa).convert("RGB")

fotos, usadas = [], []
for i, palabra in enumerate(pedir_palabras()):
    enlace = buscar_foto(palabra, usadas)
    if enlace:
        usadas.append(enlace)
        img = Image.open(io.BytesIO(requests.get(enlace, timeout=60).content))
    else:
        img = Image.new("RGB", (ANCHO, ALTO), (15, 30, 80))
    nombre = f"foto{i}.jpg"
    preparar(img).save(nombre, quality=90)
    fotos.append(nombre)
    print("Foto", i, "lista:", palabra)

duracion = float(subprocess.run(
    ["ffprobe", "-v", "error", "-show_entries", "format=duration",
     "-of", "default=nw=1:nk=1", "noticiero.mp3"],
    capture_output=True, text=True, check=True).stdout.strip())

cada = duracion / len(fotos)
with open("lista.txt", "w") as f:
    for nombre in fotos:
        f.write(f"file '{nombre}'\nduration {cada:.2f}\n")
    f.write(f"file '{fotos[-1]}'\n")

subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "lista.txt",
                "-i", "noticiero.mp3", "-vf", "fps=25,format=yuv420p",
                "-c:v", "libx264", "-preset", "veryfast",
                "-c:a", "aac", "-b:a", "128k", "-shortest", "noticiero.mp4"], check=True)
print("Video listo")
