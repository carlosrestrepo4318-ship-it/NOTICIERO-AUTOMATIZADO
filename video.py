import os
import re
import json
import time
import datetime
import subprocess
from zoneinfo import ZoneInfo
import requests
from PIL import Image, ImageDraw, ImageFont

GEMINI = os.environ["GEMINI_API_KEY"].strip()
CLAVE_PIXABAY = os.environ["PIXABAY_API_KEY"]
ENCONTRADAS = re.findall(r"\d+-[0-9a-fA-F]{20,}", CLAVE_PIXABAY)
PIXABAY = ENCONTRADAS[0] if ENCONTRADAS else CLAVE_PIXABAY.strip()
ANCHO, ALTO, FPS = 1920, 1080, 30
SEGUNDOS_POR_TOMA = 5
FUENTE = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre"]


def fuente(tamano):
    try:
        return ImageFont.truetype(FUENTE, tamano)
    except Exception:
        return ImageFont.load_default()


def fecha_hoy():
    hoy = datetime.datetime.now(ZoneInfo("America/Bogota"))
    return f"{DIAS[hoy.weekday()].capitalize()} {hoy.day} de {MESES[hoy.month - 1]} de {hoy.year}"


def duracion_audio():
    salida = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", "noticiero.mp3"],
        capture_output=True, text=True)
    return float(salida.stdout.strip())


def dividir_guion(guion):
    prompt = (
        "Este es el guion de un noticiero colombiano. Divídelo en partes, en el mismo orden: "
        "una para el saludo, una por cada noticia y una para la despedida. "
        "Devuelve solo un JSON: una lista de objetos con estas claves: "
        "\"titulo\": titular corto en español, de máximo 7 palabras "
        "(para el saludo y la despedida pon \"NOTICIERO\"); "
        "\"texto\": el texto exacto de esa parte, copiado del guion; "
        "\"busquedas\": 4 búsquedas en inglés, de 1 a 3 palabras cada una, para encontrar "
        "videos y fotos de stock en Pixabay que muestren lo que cuenta esa parte. "
        "Usa cosas visibles y concretas, por ejemplo: \"soccer stadium\", \"hospital doctor\", "
        "\"bogota city\", \"police car\", \"parliament\", \"smartphone\". "
        "No uses nombres de personas. Entre todas las partes debe quedar el guion completo.\n\n"
        "GUION:\n" + guion
    )
    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent"
    cuerpo = {"contents": [{"parts": [{"text": prompt}]}],
              "generationConfig": {"responseMimeType": "application/json"}}
    for intento in range(4):
        try:
            r = requests.post(url, params={"key": GEMINI}, json=cuerpo, timeout=180)
            if r.status_code == 200:
                texto = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
                texto = texto.removeprefix("```json").removeprefix("```").removesuffix("```")
                partes = json.loads(texto)
                buenas = []
                for p in partes:
                    if p.get("texto") and p.get("busquedas"):
                        buenas.append({"titulo": str(p.get("titulo") or "NOTICIERO"),
                                       "texto": str(p["texto"]),
                                       "busquedas": [str(b) for b in p["busquedas"]][:4]})
                if buenas:
                    return buenas
            print("Gemini respondió", r.status_code, r.text[:300])
        except Exception as error:
            print("Error dividiendo el guion:", error)
        time.sleep(30)
    print("Uso búsquedas generales porque Gemini no respondió")
    return [{"titulo": "NOTICIERO", "texto": guion,
             "busquedas": ["news", "city", "world map", "people street"]}]


usados = set()
resultados = {}


def buscar(tipo, termino):
    clave = (tipo, termino)
    if clave not in resultados:
        lista = []
        try:
            if tipo == "video":
                r = requests.get("https://pixabay.com/api/videos/",
                                 params={"key": PIXABAY, "q": termino, "safesearch": "true",
                                         "per_page": 15}, timeout=30)
                if r.status_code == 200:
                    for h in r.json().get("hits", []):
                        v = h.get("videos", {})
                        enlace = (v.get("medium") or {}).get("url") or (v.get("small") or {}).get("url")
                        if enlace:
                            lista.append((h["id"], enlace))
                else:
                    print("Pixabay videos respondió", r.status_code, r.text[:200])
            else:
                r = requests.get("https://pixabay.com/api/",
                                 params={"key": PIXABAY, "q": termino, "image_type": "photo",
                                         "orientation": "horizontal", "safesearch": "true",
                                         "per_page": 15}, timeout=30)
                if r.status_code == 200:
                    for h in r.json().get("hits", []):
                        if h.get("largeImageURL"):
                            lista.append((h["id"], h["largeImageURL"]))
                else:
                    print("Pixabay fotos respondió", r.status_code, r.text[:200])
        except Exception as error:
            print("Error buscando", termino, error)
        resultados[clave] = lista
    for identificador, enlace in resultados[clave]:
        if (tipo, identificador) not in usados:
            usados.add((tipo, identificador))
            return enlace
    return None


def descargar(enlace, nombre):
    try:
        r = requests.get(enlace, timeout=180)
        if r.status_code == 200 and len(r.content) > 1000:
            with open(nombre, "wb") as archivo:
                archivo.write(r.content)
            return nombre
    except Exception as error:
        print("Error descargando:", error)
    return None


def rotulo(titulo, fecha, nombre):
    img = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rectangle([0, ALTO - 190, ANCHO, ALTO], fill=(10, 36, 90, 230))
    d.rectangle([0, ALTO - 190, ANCHO, ALTO - 182], fill=(200, 20, 40, 255))
    d.rectangle([60, ALTO - 170, 330, ALTO - 120], fill=(200, 20, 40, 255))
    d.text((80, ALTO - 165), "NOTICIERO", font=fuente(34), fill="white")
    d.text((360, ALTO - 163), fecha, font=fuente(30), fill=(225, 225, 225))
    texto = titulo.upper()
    tamano = 56
    letra = fuente(tamano)
    while d.textlength(texto, font=letra) > ANCHO - 120 and tamano > 26:
        tamano -= 2
        letra = fuente(tamano)
    d.text((60, ALTO - 105), texto, font=letra, fill="white")
    img.save(nombre)


def hacer_toma(numero, tipo, archivo, cuadros, capa):
    salida = f"toma_{numero:03d}.mp4"
    final = "[b][1:v]overlay=0:0,format=yuv420p[v]"
    if tipo == "video":
        entrada = ["-stream_loop", "-1", "-i", archivo]
        filtro = (f"[0:v]scale={ANCHO}:{ALTO}:force_original_aspect_ratio=increase,"
                  f"crop={ANCHO}:{ALTO},fps={FPS},setsar=1[b];" + final)
    elif tipo == "foto":
        entrada = ["-loop", "1", "-framerate", str(FPS), "-i", archivo]
        filtro = (f"[0:v]scale=2400:1350:force_original_aspect_ratio=increase,crop=2400:1350,"
                  f"zoompan=z='1+0.12*on/{cuadros}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
                  f":d=1:s={ANCHO}x{ALTO}:fps={FPS},setsar=1[b];" + final)
    else:
        entrada = ["-f", "lavfi", "-i", f"color=c=0x0b2447:s={ANCHO}x{ALTO}:r={FPS}"]
        filtro = "[0:v]setsar=1[b];" + final
    comando = (["ffmpeg", "-y", "-loglevel", "error"] + entrada +
               ["-i", capa, "-filter_complex", filtro, "-map", "[v]", "-an",
                "-frames:v", str(cuadros), "-r", str(FPS),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", salida])
    resultado = subprocess.run(comando, capture_output=True, text=True)
    if resultado.returncode != 0:
        print("Falló la toma", numero, tipo, resultado.stderr[-300:])
        if tipo != "color":
            return hacer_toma(numero, "color", None, cuadros, capa)
        raise SystemExit("No se pudo crear la toma " + str(numero))
    return salida


def conseguir_material(numero, busquedas, k):
    preferido = "video" if k % 2 == 0 else "foto"
    otro = "foto" if preferido == "video" else "video"
    for i in range(len(busquedas)):
        termino = busquedas[(k + i) % len(busquedas)]
        for tipo in (preferido, otro):
            enlace = buscar(tipo, termino)
            if enlace:
                extension = ".mp4" if tipo == "video" else ".jpg"
                archivo = descargar(enlace, f"material_{numero:03d}{extension}")
                if archivo:
                    print(f"Toma {numero}: {tipo} de '{termino}'")
                    return tipo, archivo
    print(f"Toma {numero}: sin material, va fondo azul")
    return "color", None


def principal():
    print("Clave de Pixabay: empieza con", PIXABAY[:4], "y tiene", len(PIXABAY), "caracteres")
    with open("guion.txt", encoding="utf-8") as archivo:
        guion = archivo.read()
    total = duracion_audio() + 0.5
    fecha = fecha_hoy()
    partes = dividir_guion(guion)
    pesos = [max(len(p["texto"]), 1) for p in partes]
    suma = sum(pesos)
    tomas = []
    numero = 0
    tiempo = 0.0
    for indice, parte in enumerate(partes):
        capa = f"rotulo_{indice:02d}.png"
        rotulo(parte["titulo"], fecha, capa)
        duracion = total * pesos[indice] / suma
        cantidad = max(1, round(duracion / SEGUNDOS_POR_TOMA))
        for k in range(cantidad):
            inicio = round(tiempo * FPS)
            tiempo += duracion / cantidad
            cuadros = max(1, round(tiempo * FPS) - inicio)
            tipo, archivo = conseguir_material(numero, parte["busquedas"], k)
            tomas.append(hacer_toma(numero, tipo, archivo, cuadros, capa))
            numero += 1
    with open("lista.txt", "w") as lista:
        for toma in tomas:
            lista.write(f"file '{toma}'\n")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
                    "-i", "lista.txt", "-i", "noticiero.mp3", "-c:v", "copy",
                    "-c:a", "aac", "-b:a", "128k", "-shortest", "noticiero.mp4"], check=True)
    print("Video listo con", len(tomas), "tomas")


principal()
