import os
import re
import json
import time
import base64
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
URL_GEMINI = "https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent"
NEUTRAS_GENERALES = ["newspaper", "news microphone", "city skyline night"]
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


def leer_json(r):
    texto = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
    texto = texto.removeprefix("```json").removeprefix("```").removesuffix("```")
    return json.loads(texto)


def dividir_guion(guion):
    prompt = (
        "Este es el guion de un noticiero colombiano. Divídelo en partes, en el mismo orden: "
        "una para el saludo, una por cada noticia y una para la despedida. "
        "Devuelve solo un JSON: una lista de objetos con estas claves: "
        "\"titulo\": titular corto en español, de máximo 7 palabras "
        "(para el saludo y la despedida pon \"NOTICIERO\"); "
        "\"texto\": el texto exacto de esa parte, copiado del guion; "
        "\"busquedas\": 4 búsquedas en inglés, de 1 a 3 palabras cada una, para encontrar "
        "videos y fotos de stock en Pixabay que muestren la escena concreta de esa noticia: "
        "el lugar, el tipo de hecho y lo que se vería en cámara. "
        "Ejemplos: \"police checkpoint\", \"university campus\", \"courtroom\", "
        "\"soccer stadium\", \"hospital emergency\", \"bogota city\", \"flood street\". "
        "\"neutras\": 2 búsquedas en inglés de tomas generales que sirvan para esa sección "
        "sin contar nada equivocado, por ejemplo \"newspaper\", \"news microphone\", "
        "\"colombia city\", \"world globe\", \"stadium lights\". "
        "No uses nombres de personas. Entre todas las partes debe quedar el guion completo.\n\n"
        "GUION:\n" + guion
    )
    cuerpo = {"contents": [{"parts": [{"text": prompt}]}],
              "generationConfig": {"responseMimeType": "application/json"}}
    for intento in range(4):
        try:
            r = requests.post(URL_GEMINI, params={"key": GEMINI}, json=cuerpo, timeout=180)
            if r.status_code == 200:
                buenas = []
                for p in leer_json(r):
                    if p.get("texto") and p.get("busquedas"):
                        buenas.append({"titulo": str(p.get("titulo") or "NOTICIERO"),
                                       "texto": str(p["texto"]),
                                       "busquedas": [str(b) for b in p["busquedas"]][:4],
                                       "neutras": [str(b) for b in (p.get("neutras") or [])][:2]
                                       or NEUTRAS_GENERALES})
                if buenas:
                    return buenas
            print("Gemini respondió", r.status_code, r.text[:300])
        except Exception as error:
            print("Error dividiendo el guion:", error)
        time.sleep(30)
    print("Uso búsquedas generales porque Gemini no respondió")
    return [{"titulo": "NOTICIERO", "texto": guion,
             "busquedas": ["news", "city", "world map", "people street"],
             "neutras": NEUTRAS_GENERALES}]


usados = set()
cache = {}


def candidatos(tipo, termino):
    clave = (tipo, termino)
    if clave in cache:
        return cache[clave]
    lista = []
    try:
        if tipo == "video":
            r = requests.get("https://pixabay.com/api/videos/",
                             params={"key": PIXABAY, "q": termino, "safesearch": "true",
                                     "per_page": 10}, timeout=30)
            if r.status_code == 200:
                for h in r.json().get("hits", []):
                    v = h.get("videos", {})
                    medio = v.get("medium") or {}
                    chico = v.get("small") or {}
                    mini = v.get("tiny") or {}
                    enlace = medio.get("url") or chico.get("url")
                    if enlace:
                        lista.append({"tipo": "video", "id": h["id"], "enlace": enlace,
                                      "mini": mini.get("thumbnail") or chico.get("thumbnail")
                                      or medio.get("thumbnail"),
                                      "pequeno": mini.get("url") or chico.get("url") or enlace})
            else:
                print("Pixabay videos respondió", r.status_code, r.text[:200])
        else:
            r = requests.get("https://pixabay.com/api/",
                             params={"key": PIXABAY, "q": termino, "image_type": "photo",
                                     "orientation": "horizontal", "safesearch": "true",
                                     "per_page": 10}, timeout=30)
            if r.status_code == 200:
                for h in r.json().get("hits", []):
                    if h.get("largeImageURL"):
                        lista.append({"tipo": "foto", "id": h["id"],
                                      "enlace": h["largeImageURL"],
                                      "mini": h.get("webformatURL") or h.get("previewURL"),
                                      "pequeno": None})
            else:
                print("Pixabay fotos respondió", r.status_code, r.text[:200])
    except Exception as error:
        print("Error buscando", termino, error)
    cache[clave] = lista
    return lista


def miniatura(c):
    try:
        if c.get("mini"):
            r = requests.get(c["mini"], timeout=30)
            if r.status_code == 200 and len(r.content) > 500:
                return r.content
        if c["tipo"] == "video" and c.get("pequeno"):
            salida = subprocess.run(
                ["ffmpeg", "-loglevel", "error", "-ss", "1", "-i", c["pequeno"],
                 "-frames:v", "1", "-vf", "scale=480:-1", "-f", "image2",
                 "-c:v", "mjpeg", "pipe:1"], capture_output=True, timeout=60)
            if salida.returncode == 0 and len(salida.stdout) > 500:
                return salida.stdout
    except Exception as error:
        print("Error con la miniatura:", error)
    return None


def revisar_con_gemini(parte, lista):
    piezas = [{"text": (
        "Eres editor de un noticiero colombiano. Esta es la noticia que se está leyendo:\n\n"
        + parte["texto"] + "\n\n"
        "Abajo hay imágenes numeradas de un banco de imágenes. Elige solo las que un "
        "televidente vería claramente relacionadas con esta noticia: el mismo tema, "
        "el mismo tipo de lugar o de hecho. Descarta las que no tengan relación, las que "
        "muestren banderas o símbolos de un país que no corresponde, las que tengan textos "
        "o logos grandes, y las que puedan confundir o parecer de otra noticia. "
        "Devuelve solo un JSON así: {\"buenas\": [1, 4]}. Si ninguna sirve: {\"buenas\": []}."
    )}]
    validos = []
    for c in lista:
        datos = miniatura(c)
        if datos:
            validos.append(c)
            piezas.append({"text": f"Imagen {len(validos)}:"})
            piezas.append({"inline_data": {"mime_type": "image/jpeg",
                                           "data": base64.b64encode(datos).decode()}})
    if not validos:
        return []
    cuerpo = {"contents": [{"parts": piezas}],
              "generationConfig": {"responseMimeType": "application/json"}}
    for intento in range(3):
        try:
            r = requests.post(URL_GEMINI, params={"key": GEMINI}, json=cuerpo, timeout=180)
            if r.status_code == 200:
                numeros = leer_json(r).get("buenas", [])
                elegidas = [validos[int(n) - 1] for n in numeros
                            if str(n).isdigit() and 1 <= int(n) <= len(validos)]
                print(f"Gemini aprobó {len(elegidas)} de {len(validos)} para: {parte['titulo']}")
                return elegidas
            print("Gemini revisando respondió", r.status_code, r.text[:300])
        except Exception as error:
            print("Error revisando imágenes:", error)
        time.sleep(30)
    print("No se pudieron revisar las imágenes, uso todas")
    return validos


def material_de_parte(parte):
    lista = []
    vistos = set()
    for termino in parte["busquedas"]:
        for tipo in ("video", "foto"):
            agregados = 0
            for c in candidatos(tipo, termino):
                clave = (c["tipo"], c["id"])
                if clave in usados or clave in vistos:
                    continue
                lista.append(c)
                vistos.add(clave)
                agregados += 1
                if agregados == 2:
                    break
    aprobados = revisar_con_gemini(parte, lista[:16])
    time.sleep(5)
    return aprobados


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


def bajar(numero, c):
    usados.add((c["tipo"], c["id"]))
    extension = ".mp4" if c["tipo"] == "video" else ".jpg"
    return descargar(c["enlace"], f"material_{numero:03d}{extension}")


def material_de_toma(numero, aprobados, neutras, k):
    preferido = "video" if k % 2 == 0 else "foto"
    orden = (preferido, "foto" if preferido == "video" else "video")
    for tipo in orden:
        for c in aprobados:
            if c["tipo"] == tipo and (c["tipo"], c["id"]) not in usados:
                archivo = bajar(numero, c)
                if archivo:
                    print(f"Toma {numero}: {tipo} aprobado")
                    return tipo, archivo
    for termino in neutras + NEUTRAS_GENERALES:
        for tipo in orden:
            for c in candidatos(tipo, termino):
                if (c["tipo"], c["id"]) not in usados:
                    archivo = bajar(numero, c)
                    if archivo:
                        print(f"Toma {numero}: {tipo} neutro de '{termino}'")
                        return tipo, archivo
                    break
    if aprobados:
        c = aprobados[k % len(aprobados)]
        archivo = bajar(numero, c)
        if archivo:
            print(f"Toma {numero}: {c['tipo']} aprobado repetido")
            return c["tipo"], archivo
    print(f"Toma {numero}: sin material, va fondo azul")
    return "color", None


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
        aprobados = material_de_parte(parte)
        duracion = total * pesos[indice] / suma
        cantidad = max(1, round(duracion / SEGUNDOS_POR_TOMA))
        for k in range(cantidad):
            inicio = round(tiempo * FPS)
            tiempo += duracion / cantidad
            cuadros = max(1, round(tiempo * FPS) - inicio)
            tipo, archivo = material_de_toma(numero, aprobados, parte["neutras"], k)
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
