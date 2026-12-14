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
SEGUNDOS_TRANSICION = 1.8
FUENTE = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
URL_GEMINI = "https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent"
WIKI = "https://commons.wikimedia.org/w/api.php"
CABECERA = {"User-Agent": "NoticieroAutomatizado/1.0 (proyecto personal en GitHub Actions)"}
NEUTRAS_COLOMBIA = ["bogota", "colombia landscape", "medellin city", "cartagena colombia"]
PROHIBIDAS = ["anchor", "presenter", "newsreader", "news reader", "reporter", "journalist",
              "broadcaster", "broadcast", "announcer", "host", "avatar", "studio",
              "television", "tv news", "newsroom", "interview", "speaker", "spokesman",
              "spokeswoman", "talking", "vlog", "vlogger", "webcam", "teleprompter"]
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre"]

usados = set()
cache = {}
sin_cupo = False
creditos = []


def fuente(tamano):
    try:
        return ImageFont.truetype(FUENTE, tamano)
    except Exception:
        return ImageFont.load_default()


def fecha_hoy():
    hoy = datetime.datetime.now(ZoneInfo("America/Bogota"))
    return f"{DIAS[hoy.weekday()].capitalize()} {hoy.day} de {MESES[hoy.month - 1]} de {hoy.year}"


def duracion(archivo):
    salida = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", archivo],
        capture_output=True, text=True)
    return float(salida.stdout.strip())


def limpiar(texto):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", texto or "")).strip()


def es_colombia(pais):
    return "colombia" in (pais or "").lower()


def neutras_del_pais(pais):
    if es_colombia(pais):
        return NEUTRAS_COLOMBIA
    return [f"{pais} city", f"{pais} landscape", f"{pais} street"]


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
        "\"pais\": el país donde ocurre la noticia, en inglés, por ejemplo \"Colombia\", "
        "\"United States\", \"Spain\", \"Ukraine\" (para el saludo, la despedida y toda "
        "noticia nacional, \"Colombia\"); "
        "\"busquedas\": 4 búsquedas en inglés, de 1 a 3 palabras cada una, para encontrar "
        "videos y fotos de stock en Pixabay que muestren EL TEMA de esa noticia. "
        "Las 2 primeras son solo del tema, SIN país, con cosas que se puedan fotografiar, "
        "por ejemplo: salud -> \"hospital doctors\", \"medicine pills\"; deportes -> "
        "\"soccer match\", \"soccer stadium\", \"cycling race\"; política -> "
        "\"government meeting\", \"parliament vote\", \"election ballot\"; economía -> "
        "\"money coins\", \"stock market\"; tecnología -> \"smartphone\", "
        "\"artificial intelligence\"; guerra -> \"soldiers\", \"tanks\"; clima -> "
        "\"flood\", \"heavy rain\". "
        "Las 2 últimas llevan además el país o una ciudad, por ejemplo \"colombia police\", "
        "\"bogota protest\", \"ukraine war\", \"madrid street\". "
        "En estas búsquedas no uses nombres de personas. "
        "\"personajes\": hasta 3 búsquedas para Wikimedia Commons con nombres propios que "
        "estén escritos en el texto de esa parte: personas públicas con nombre y apellido, "
        "instituciones, edificios o lugares conocidos, por ejemplo \"Casa de Nariño\", "
        "\"Universidad Nacional de Colombia\", \"Estadio El Campín\", \"Congreso de Colombia\". "
        "Usa solo nombres que aparezcan escritos en el texto; nunca adivines quién es una "
        "persona si el texto no dice su nombre. Si no hay, deja la lista vacía. "
        "\"neutras\": 2 búsquedas en inglés de tomas generales del mismo país de la noticia "
        "que no cuenten nada equivocado, por ejemplo \"bogota skyline\", "
        "\"colombia landscape\", \"medellin city\". "
        "Para el saludo y la despedida usa paisajes y ciudades de Colombia. "
        "Nunca pidas presentadores, periodistas, reporteros, estudios de televisión, "
        "entrevistas ni personas hablando a cámara. No uses la palabra \"news\". "
        "Entre todas las partes debe quedar el guion completo.\n\n"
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
                        pais = str(p.get("pais") or "Colombia")
                        buenas.append({"titulo": str(p.get("titulo") or "NOTICIERO"),
                                       "texto": str(p["texto"]),
                                       "pais": pais,
                                       "busquedas": [str(b) for b in p["busquedas"]][:4],
                                       "personajes": [str(b) for b in (p.get("personajes") or [])][:3],
                                       "neutras": [str(b) for b in (p.get("neutras") or [])][:2]
                                       or neutras_del_pais(pais)})
                if buenas:
                    return buenas
            print("Gemini respondió", r.status_code, r.text[:300])
        except Exception as error:
            print("Error dividiendo el guion:", error)
        time.sleep(30)
    print("Uso búsquedas generales porque Gemini no respondió")
    return [{"titulo": "NOTICIERO", "texto": guion, "pais": "Colombia",
             "busquedas": ["bogota city", "colombia landscape", "medellin city", "cali colombia"],
             "personajes": [], "neutras": NEUTRAS_COLOMBIA}]


def silencios():
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", "noticiero.mp3", "-af",
                        "silencedetect=noise=-35dB:d=0.25", "-f", "null", "-"],
                       capture_output=True, text=True)
    inicios = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", r.stderr)]
    finales = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    # (punto medio del silencio, cuanto dura)
    return [((a + b) / 2, b - a) for a, b in zip(inicios, finales)]


def puntos_de_corte(partes, total):
    pesos = [max(len(p["texto"]), 1) for p in partes]
    pausas = silencios()
    print("Silencios encontrados en la voz:", len(pausas))
    cortes = [0.0]
    for i in range(len(pesos) - 1):
        # Se calcula desde el ultimo corte real, para que el error no se acumule
        restante = total - cortes[-1]
        estimado = cortes[-1] + restante * pesos[i] / sum(pesos[i:])
        cercanos = [(s, d) for s, d in pausas
                    if abs(s - estimado) <= 8 and s > cortes[-1] + 2]
        if cercanos:
            # La pausa mas larga cerca del estimado: es el final de una noticia,
            # no una coma a mitad de frase
            corte = max(cercanos, key=lambda x: x[1] - 0.04 * abs(x[0] - estimado))[0]
        else:
            corte = estimado
        corte = max(corte, cortes[-1] + 1)
        cortes.append(min(corte, total - 0.5))
    cortes.append(total)
    return cortes


def cortar_audio(inicio, fin, nombre):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", "noticiero.mp3",
                    "-ss", f"{inicio:.3f}", "-to", f"{fin:.3f}",
                    "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", nombre], check=True)
    return duracion(nombre)


def sonido_transicion():
    formula = ("0.22*sin(2*PI*880*t)*exp(-5*t)+0.16*sin(2*PI*1320*t)*exp(-6*t)"
               "+0.12*sin(2*PI*660*(t-0.15))*exp(-5*(t-0.15))*gte(t,0.15)")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"aevalsrc='{formula}':s=44100:d={SEGUNDOS_TRANSICION}",
                    "-ac", "2", "-c:a", "pcm_s16le", "transicion.wav"], check=True)
    return duracion("transicion.wav")


def permitido(etiquetas):
    etiquetas = (etiquetas or "").lower()
    return not any(palabra in etiquetas for palabra in PROHIBIDAS)


def candidatos(tipo, termino):
    clave = (tipo, termino)
    if clave in cache:
        return cache[clave]
    lista = []
    try:
        if tipo == "video":
            r = requests.get("https://pixabay.com/api/videos/",
                             params={"key": PIXABAY, "q": termino, "safesearch": "true",
                                     "per_page": 15}, timeout=30)
            if r.status_code == 200:
                for h in r.json().get("hits", []):
                    if not permitido(h.get("tags")):
                        continue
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
                                     "per_page": 15}, timeout=30)
            if r.status_code == 200:
                for h in r.json().get("hits", []):
                    if not permitido(h.get("tags")):
                        continue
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


def candidatos_wiki(termino):
    clave = ("wiki", termino)
    if clave in cache:
        return cache[clave]
    lista = []
    try:
        r = requests.get(WIKI, headers=CABECERA, timeout=30, params={
            "action": "query", "format": "json", "generator": "search",
            "gsrsearch": f"filetype:bitmap {termino}", "gsrnamespace": 6, "gsrlimit": 8,
            "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1920})
        if r.status_code == 200:
            paginas = r.json().get("query", {}).get("pages", {})
            for p in sorted(paginas.values(), key=lambda x: x.get("index", 99)):
                info = (p.get("imageinfo") or [{}])[0]
                if info.get("mime") not in ("image/jpeg", "image/png"):
                    continue
                if info.get("width", 0) < 800:
                    continue
                grande = info.get("thumburl") or info.get("url")
                if not grande:
                    continue
                meta = info.get("extmetadata", {})
                autor = limpiar(meta.get("Artist", {}).get("value")) or "Autor desconocido"
                licencia = limpiar(meta.get("LicenseShortName", {}).get("value")) or "ver la página"
                titulo = p.get("title", "").removeprefix("File:")
                lista.append({"tipo": "foto", "id": "wiki:" + titulo, "enlace": grande,
                              "mini": grande.replace("/1920px-", "/640px-"), "pequeno": None,
                              "persona": termino,
                              "credito": f"{titulo} - {autor} - {licencia} - "
                                         f"{info.get('descriptionurl', '')}"})
        else:
            print("Wikimedia respondió", r.status_code, r.text[:200])
    except Exception as error:
        print("Error buscando en Wikimedia", termino, error)
    cache[clave] = lista
    return lista


def miniatura(c):
    try:
        if c.get("mini"):
            r = requests.get(c["mini"], headers=CABECERA, timeout=30)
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
    global sin_cupo
    if sin_cupo:
        print("Sin cupo de Gemini, uso las del tema sin revisar:", parte["titulo"])
        return [c for c in lista if not c.get("persona")][:6]
    pais = parte["pais"]
    if es_colombia(pais):
        regla_pais = (
            "Esta es una noticia de COLOMBIA. Sirven imágenes del tema aunque no se vea el "
            "país: un hospital, un estadio, unas monedas, un celular, un aguacero. Descarta solo "
            "las que se vean CLARAMENTE de otro país: la Casa Blanca, el Capitolio de Estados "
            "Unidos, monumentos famosos de otros países, banderas que no sean la de Colombia, "
            "uniformes o carros de policía extranjeros, letreros grandes en otro idioma. ")
    else:
        regla_pais = (
            "Esta noticia ocurre en " + pais + ". Solo sirven imágenes que se vean de ese país "
            "o que encajen sin duda con él. Descarta las que se vean claramente de otro país "
            "(otra arquitectura, otras banderas, monumentos de otro país). ")
    piezas = [{"text": (
        "Eres editor de un noticiero colombiano. Esta es la noticia que se está leyendo:\n\n"
        + parte["texto"] + "\n\n" + regla_pais +
        "Abajo hay imágenes numeradas. Elige las que un televidente vería relacionadas con "
        "el TEMA de esta noticia: el mismo tema, el mismo tipo de lugar o de hecho. "
        "Prefiere una imagen del tema antes que una foto general de una ciudad. "
        "Las marcadas como \"foto de archivo de\" son fotos reales de Wikimedia: apruébalas "
        "solo si muestran de verdad a esa persona, institución o lugar, y si ese nombre "
        "aparece en la noticia. "
        "Descarta las que no tengan relación, las que tengan textos o logos grandes, y las "
        "que puedan confundir o parecer de otra noticia. "
        "Descarta SIEMPRE cualquier imagen de presentadores, periodistas, reporteros, "
        "estudios de televisión, personas sentadas en un escritorio mirando a cámara, "
        "personas hablando a cámara o avatares. "
        "Devuelve solo un JSON así: {\"buenas\": [1, 4]}. Si ninguna sirve: {\"buenas\": []}."
    )}]
    validos = []
    for c in lista:
        datos = miniatura(c)
        if datos:
            validos.append(c)
            marca = f" (foto de archivo de: {c['persona']})" if c.get("persona") else ""
            tipo_imagen = "image/png" if datos[:4] == b"\x89PNG" else "image/jpeg"
            piezas.append({"text": f"Imagen {len(validos)}{marca}:"})
            piezas.append({"inline_data": {"mime_type": tipo_imagen,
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
            if r.status_code == 429:
                sin_cupo = True
                break
        except Exception as error:
            print("Error revisando imágenes:", error)
        time.sleep(60)
    print("No se pudieron revisar las imágenes, uso las del tema sin revisar")
    return [c for c in validos if not c.get("persona")][:6]


def material_de_parte(parte):
    print(f"--- {parte['titulo']} | búsquedas: {parte['busquedas']} | "
          f"personajes: {parte['personajes']}")
    lista = []
    vistos = set()
    for termino in parte["personajes"]:
        agregados = 0
        for c in candidatos_wiki(termino):
            if (c["tipo"], c["id"]) in usados or c["id"] in vistos:
                continue
            lista.append(c)
            vistos.add(c["id"])
            agregados += 1
            if agregados == 2:
                break
    cuantos = 0
    for termino in parte["busquedas"]:
        for tipo in ("video", "foto"):
            agregados = 0
            for c in candidatos(tipo, termino):
                clave = (c["tipo"], c["id"])
                if clave in usados or clave in vistos or cuantos >= 16:
                    continue
                lista.append(c)
                vistos.add(clave)
                agregados += 1
                cuantos += 1
                if agregados == 2:
                    break
    aprobados = revisar_con_gemini(parte, lista)
    time.sleep(5)
    return aprobados


def descargar(enlace, nombre):
    try:
        r = requests.get(enlace, headers=CABECERA, timeout=180)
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
    archivo = descargar(c["enlace"], f"material_{numero:03d}{extension}")
    if archivo and c.get("credito") and c["credito"] not in creditos:
        creditos.append(c["credito"])
    return archivo


def material_de_toma(numero, aprobados, parte, k):
    if k % 2 == 0:
        for c in aprobados:
            if c.get("persona") and (c["tipo"], c["id"]) not in usados:
                archivo = bajar(numero, c)
                if archivo:
                    print(f"Toma {numero}: foto real de '{c['persona']}'")
                    return "foto", archivo
    preferido = "video" if k % 2 == 0 else "foto"
    orden = (preferido, "foto" if preferido == "video" else "video")
    for tipo in orden:
        for c in aprobados:
            if c["tipo"] == tipo and (c["tipo"], c["id"]) not in usados:
                archivo = bajar(numero, c)
                if archivo:
                    print(f"Toma {numero}: {tipo} aprobado")
                    return tipo, archivo
    if aprobados:
        c = aprobados[k % len(aprobados)]
        archivo = bajar(numero, c)
        if archivo:
            print(f"Toma {numero}: {c['tipo']} aprobado repetido")
            return c["tipo"], archivo
    for termino in parte["neutras"] + neutras_del_pais(parte["pais"]):
        for tipo in orden:
            for c in candidatos(tipo, termino):
                if (c["tipo"], c["id"]) not in usados:
                    archivo = bajar(numero, c)
                    if archivo:
                        print(f"Toma {numero}: {tipo} del país de '{termino}'")
                        return tipo, archivo
                    break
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


def cortinilla(titulo, fecha, nombre):
    img = Image.new("RGB", (ANCHO, ALTO), (10, 36, 90))
    d = ImageDraw.Draw(img)
    for y in range(ALTO):
        tono = int(30 * y / ALTO)
        d.line([(0, y), (ANCHO, y)], fill=(10 + tono // 3, 36 + tono // 2, 90 + tono))
    d.rectangle([0, ALTO // 2 + 150, ANCHO, ALTO // 2 + 160], fill=(200, 20, 40))
    etiqueta = fuente(40)
    ancho_etiqueta = d.textlength("NOTICIERO", font=etiqueta)
    caja = [(ANCHO - ancho_etiqueta) / 2 - 30, 250, (ANCHO + ancho_etiqueta) / 2 + 30, 320]
    d.rectangle(caja, fill=(200, 20, 40))
    d.text(((ANCHO - ancho_etiqueta) / 2, 262), "NOTICIERO", font=etiqueta, fill="white")
    texto = "GRACIAS POR ACOMPAÑARNOS" if titulo.upper() == "NOTICIERO" else titulo.upper()
    letra = fuente(84)
    lineas = []
    actual = ""
    for palabra in texto.split():
        prueba = (actual + " " + palabra).strip()
        if d.textlength(prueba, font=letra) <= ANCHO - 240:
            actual = prueba
        else:
            if actual:
                lineas.append(actual)
            actual = palabra
    if actual:
        lineas.append(actual)
    y = ALTO // 2 - 60 * len(lineas) + 40
    for linea in lineas:
        ancho_linea = d.textlength(linea, font=letra)
        d.text(((ANCHO - ancho_linea) / 2, y), linea, font=letra, fill="white")
        y += 110
    letra_fecha = fuente(32)
    ancho_fecha = d.textlength(fecha, font=letra_fecha)
    d.text(((ANCHO - ancho_fecha) / 2, ALTO // 2 + 190), fecha, font=letra_fecha,
           fill=(210, 210, 225))
    img.save(nombre)


def hacer_cortinilla(numero, imagen, cuadros):
    salida = f"toma_{numero:03d}.mp4"
    f = max(1, min(10, cuadros // 3))
    filtro = (f"[0:v]scale={ANCHO}:{ALTO},setsar=1,format=yuv420p,"
              f"fade=t=in:s=0:n={f},fade=t=out:s={max(0, cuadros - f)}:n={f}[v]")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1",
                    "-framerate", str(FPS), "-i", imagen, "-filter_complex", filtro,
                    "-map", "[v]", "-an", "-frames:v", str(cuadros), "-r", str(FPS),
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", salida],
                   check=True)
    return salida


def hacer_toma(numero, tipo, archivo, cuadros, capa, entra_suave=False, sale_suave=False):
    salida = f"toma_{numero:03d}.mp4"
    n = max(1, min(12, cuadros // 3))
    fundidos = ""
    if entra_suave:
        fundidos += f",fade=t=in:s=0:n={n}"
    if sale_suave:
        fundidos += f",fade=t=out:s={max(0, cuadros - n)}:n={n}"
    final = "[b][1:v]overlay=0:0,format=yuv420p" + fundidos + "[v]"
    if tipo == "video":
        entrada = ["-stream_loop", "-1", "-i", archivo]
        filtro = (f"[0:v]scale={ANCHO}:{ALTO}:force_original_aspect_ratio=increase,"
                  f"crop={ANCHO}:{ALTO},fps={FPS},setsar=1[b];" + final)
    elif tipo == "foto":
        entrada = ["-loop", "1", "-framerate", str(FPS), "-i", archivo]
        filtro = (f"[0:v]scale=2400:1350:force_original_aspect_ratio=increase,"
                  f"crop=2400:1350:(iw-2400)/2:(ih-1350)/4,"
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
            return hacer_toma(numero, "color", None, cuadros, capa, entra_suave, sale_suave)
        raise SystemExit("No se pudo crear la toma " + str(numero))
    return salida


def guardar_creditos():
    if not creditos:
        return
    with open("guion.txt", "a", encoding="utf-8") as archivo:
        archivo.write("\n\n----------------------------------------\n")
        archivo.write("CRÉDITOS DE IMÁGENES (copiar en la descripción de YouTube)\n")
        archivo.write("Fotos de Wikimedia Commons:\n")
        for credito in creditos:
            archivo.write("- " + credito + "\n")
        archivo.write("Videos y fotos de stock: Pixabay\n")
    print("Créditos guardados:", len(creditos))


def principal():
    with open("guion.txt", encoding="utf-8") as archivo:
        guion = archivo.read()
    total_voz = duracion("noticiero.mp3")
    fecha = fecha_hoy()
    partes = dividir_guion(guion)
    cortes = puntos_de_corte(partes, total_voz)
    voces = []
    for i in range(len(partes)):
        nombre = f"voz_{i:02d}.wav"
        voces.append((nombre, cortar_audio(cortes[i], cortes[i + 1], nombre)))
    duracion_transicion = sonido_transicion()
    tomas = []
    audios = []
    numero = 0
    tiempo = 0.0
    ultima = len(partes) - 1
    for indice, parte in enumerate(partes):
        if indice > 0:
            imagen = f"cortinilla_{indice:02d}.png"
            cortinilla(parte["titulo"], fecha, imagen)
            inicio = round(tiempo * FPS)
            tiempo += duracion_transicion
            cuadros = max(1, round(tiempo * FPS) - inicio)
            tomas.append(hacer_cortinilla(numero, imagen, cuadros))
            audios.append("transicion.wav")
            numero += 1
        capa = f"rotulo_{indice:02d}.png"
        rotulo(parte["titulo"], fecha, capa)
        aprobados = material_de_parte(parte)
        nombre_voz, largo = voces[indice]
        audios.append(nombre_voz)
        cantidad = max(1, round(largo / SEGUNDOS_POR_TOMA))
        for k in range(cantidad):
            inicio = round(tiempo * FPS)
            tiempo += largo / cantidad
            cuadros = max(1, round(tiempo * FPS) - inicio)
            tipo, archivo = material_de_toma(numero, aprobados, parte, k)
            tomas.append(hacer_toma(numero, tipo, archivo, cuadros, capa,
                                    entra_suave=(k == 0 and indice > 0),
                                    sale_suave=(k == cantidad - 1 and indice < ultima)))
            numero += 1
    with open("lista.txt", "w") as lista:
        for toma in tomas:
            lista.write(f"file '{toma}'\n")
    with open("lista_audio.txt", "w") as lista:
        for audio in audios:
            lista.write(f"file '{audio}'\n")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error",
                    "-f", "concat", "-safe", "0", "-i", "lista.txt",
                    "-f", "concat", "-safe", "0", "-i", "lista_audio.txt",
                    "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                    "-c:a", "aac", "-b:a", "160k", "-shortest", "noticiero.mp4"], check=True)
    guardar_creditos()
    print("Video listo con", len(tomas), "tomas y", len(partes) - 1, "transiciones")


principal()
