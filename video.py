import os
import sys
import re
import json
import time
import math
import base64
import hashlib
import io
import datetime
import subprocess
import unicodedata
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
MODELOS_GEMINI = ["gemini-flash-latest", "gemini-flash-lite-latest", "gemini-pro-latest"]


# ---------- Límite de esperas: para que el noticiero nunca se demore horas ----------
MINUTOS_MAX_IA = 25          # pasado este tiempo ya no se le pregunta más a la IA
INICIO = time.time()
agotados = set()             # modelos que ya no tienen cupo hoy: no se vuelven a llamar


def queda_tiempo():
    return time.time() - INICIO < MINUTOS_MAX_IA * 60


def preguntar_gemini(piezas, vueltas=1, espera_max=180):
    # Prueba los modelos de Gemini uno por uno (cada uno tiene su propio cupo gratis).
    # Devuelve el JSON que responde, o None si ninguno pudo
    cuerpo = {"contents": [{"parts": piezas}],
              "generationConfig": {"responseMimeType": "application/json"}}
    for vuelta in range(vueltas):
        pausa = 0
        for modelo in MODELOS_GEMINI:
            if modelo in agotados or not queda_tiempo():
                continue
            try:
                r = requests.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent",
                    params={"key": GEMINI}, json=cuerpo, timeout=espera_max)
                if r.status_code == 200:
                    return leer_json(r)
                print(f"Gemini ({modelo}) respondió", r.status_code, r.text[:200].replace("\n", " "))
                if r.status_code == 429:
                    pide = re.search(r'"retryDelay":\s*"([\d.]+)', r.text)
                    segundos = float(pide.group(1)) if pide else 30
                    if "PerDay" in r.text or segundos > 90:
                        print(f"{modelo} ya no tiene cupo hoy; no lo llamo más")
                        agotados.add(modelo)
                    else:
                        pausa = max(pausa, segundos + 1)
                elif r.status_code in (400, 401, 403, 404):
                    agotados.add(modelo)
                else:
                    pausa = max(pausa, 20)
            except Exception as error:
                # Sin mostrar la dirección, porque trae la clave
                print(f"Error con Gemini ({modelo}):", type(error).__name__)
                pausa = max(pausa, 10)
        if vuelta < vueltas - 1 and pausa and queda_tiempo():
            print(f"Espero {pausa:.0f} segundos y pruebo Gemini otra vez")
            time.sleep(pausa)
    return None


# ---------- Groq: respaldo gratis cuando Gemini está saturado ----------
GROQ = os.environ.get("GROQ_API_KEY", "").strip()
URL_GROQ = "https://api.groq.com/openai/v1"
MODELOS_GROQ_TEXTO = ["openai/gpt-oss-120b", "llama-3.3-70b-versatile", "qwen/qwen3.8-27b"]
MODELOS_GROQ_VISTA = ["qwen/qwen3.8-27b", "meta-models/muse-spark-open", "qwen/qwen3.6-27b",
                      "meta-llama/llama-4-scout-17b-16e-instruct"]
modelos_groq = None


def disponibles_groq():
    global modelos_groq
    if modelos_groq is None:
        try:
            r = requests.get(URL_GROQ + "/models", headers={"Authorization": "Bearer " + GROQ}, timeout=30)
            modelos_groq = [m["id"] for m in r.json().get("data", [])] if r.status_code == 200 else []
        except Exception:
            modelos_groq = []
    return modelos_groq


def orden_groq(preferidos, vista):
    # Modelos que Groq tiene hoy: primero los preferidos, luego otros parecidos
    hay = disponibles_groq()
    lista = [m for m in preferidos if m in hay]
    claves = ("vision", "scout", "maverick", "-vl", "llava", "qwen") if vista else ("gpt-oss", "llama-3.3", "70b")
    lista += [m for m in hay if m not in lista and any(c in m.lower() for c in claves)]
    return lista or list(preferidos)


def elegir_groq(preferidos):
    return orden_groq(preferidos, preferidos is MODELOS_GROQ_VISTA)[0]


def preguntar_groq(contenido, vista=False):
    # Devuelve el JSON que responde Groq, o None si no se pudo
    if not GROQ:
        return None
    orden = orden_groq(MODELOS_GROQ_VISTA if vista else MODELOS_GROQ_TEXTO, vista)
    sin_pensar = vista
    for intento in range(3):
        orden = [m for m in orden if m not in agotados]
        if not orden or not queda_tiempo():
            return None
        modelo = orden[0]
        # Groq cuenta también lo que uno reserva para la respuesta: se pide solo lo necesario
        cuerpo = {"model": modelo, "messages": [{"role": "user", "content": contenido}],
                  "temperature": 0.2, "max_tokens": 900 if vista else 4500}
        if sin_pensar and "qwen" in modelo:
            cuerpo["reasoning_effort"] = "none"
        elif "gpt-oss" in modelo:
            cuerpo["reasoning_effort"] = "low"
        try:
            r = requests.post(URL_GROQ + "/chat/completions", headers={"Authorization": "Bearer " + GROQ},
                              json=cuerpo, timeout=90)
            if r.status_code == 200:
                texto = r.json()["choices"][0]["message"]["content"] or ""
                texto = re.sub(r"<think>.*?</think>", "", texto, flags=re.S)
                texto = texto.replace("```json", "").replace("```", "")
                inicio = min([i for i in (texto.find("{"), texto.find("[")) if i >= 0] or [-1])
                fin = max(texto.rfind("}"), texto.rfind("]"))
                if inicio >= 0 and fin > inicio:
                    try:
                        datos = json.loads(texto[inicio:fin + 1])
                        return {"partes": datos} if isinstance(datos, list) else datos
                    except Exception as error:
                        print("Groq mandó un JSON mal hecho, pruebo otra vez:", error)
                time.sleep(5)
                continue
            print(f"Groq ({modelo}) respondió", r.status_code, r.text[:200])
            if r.status_code in (401, 403) and "model" not in r.text.lower():
                agotados.update(orden)
                return None
            if r.status_code == 429:
                try:
                    espera = float(r.headers.get("retry-after", 20)) + 2
                except ValueError:
                    espera = 22
                if espera > 90:
                    # Si pide esperar mucho, es que se acabó el cupo del día: esperar no sirve
                    print(f"{modelo} ya no tiene cupo hoy; no lo llamo más")
                    agotados.add(modelo)
                    continue
                print(f"Groq pide esperar; espero {espera:.0f} segundos")
                time.sleep(espera)
            elif r.status_code == 400 and "reasoning_effort" in cuerpo:
                sin_pensar = False
            elif 400 <= r.status_code < 500:
                agotados.add(modelo)
            else:
                time.sleep(10)
        except Exception as error:
            print("Error con Groq:", type(error).__name__)
            time.sleep(10)
    return None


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
        "una para el saludo (con los titulares que vienen en ese mismo párrafo), una por cada "
        "noticia y una para la despedida. "
        "Devuelve solo un JSON: una lista de objetos con estas claves: "
        "\"titulo\": titular corto en español, de máximo 7 palabras "
        "(para el saludo y la despedida pon \"NOTICIERO\"); "
        "\"texto\": el texto exacto de esa parte, copiado del guion; "
        "\"seccion\": una de estas palabras: \"saludo\", \"nacional\", \"internacional\", "
        "\"deportes_nacional\", \"deportes_internacional\", \"salud\", \"tecnologia\", \"farandula\", \"despedida\"; "
        "\"pais\": el país donde ocurre la noticia, en inglés, por ejemplo \"Colombia\", "
        "\"United States\", \"Spain\", \"Ukraine\" (para el saludo, la despedida y toda "
        "noticia nacional, \"Colombia\"); "
        "\"titulares\": solo para el saludo, la lista de los titulares que se anuncian en ese "
        "párrafo, en el mismo orden, de máximo 8 palabras cada uno (en las demás partes, []); "
        "\"descripcion\": una frase corta en inglés que describa la foto ideal de esa noticia, con cosas "
        "que se ven, por ejemplo \"soldiers patrolling a street\" o \"flooded houses after heavy rain\"; "
        "\"busquedas\": 6 búsquedas en inglés, de 1 a 3 palabras cada una, para encontrar "
        "videos y fotos de stock en Pixabay que muestren EL TEMA de esa noticia. "
        "Las 4 primeras son solo del tema, SIN país, con cosas que se puedan fotografiar, "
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
        "\"oficio\": 2 palabras en español que distingan a esas personas de otras con el mismo "
        "nombre, por ejemplo \"entrenador fútbol\", \"presidente Colombia\"; "
        "\"neutras\": 2 búsquedas en inglés de tomas generales del mismo país de la noticia "
        "que no cuenten nada equivocado, por ejemplo \"bogota skyline\", "
        "\"colombia landscape\", \"medellin city\". "
        "Para el saludo y la despedida usa paisajes y ciudades de Colombia. "
        "Nunca pidas presentadores, periodistas, reporteros, estudios de televisión, "
        "entrevistas ni personas hablando a cámara. No uses la palabra \"news\". "
        "Entre todas las partes debe quedar el guion completo.\n\n"
        "GUION:\n" + guion
    )
    def armar(lista):
        buenas = []
        for p in lista:
            if p.get("texto") and p.get("busquedas"):
                pais = str(p.get("pais") or "Colombia")
                buenas.append({"titulo": str(p.get("titulo") or "NOTICIERO"),
                               "texto": str(p["texto"]),
                               "pais": pais,
                               "seccion": str(p.get("seccion") or ""),
                               "busquedas": [str(b) for b in p["busquedas"]][:6],
                               "busquedas_es": str(p.get("oficio") or ""),
                               "descripcion": str(p.get("descripcion") or ""),
                               "titulares": [str(b) for b in (p.get("titulares") or [])][:5],
                               "personajes": [str(b) for b in (p.get("personajes") or [])][:3],
                               "neutras": [str(b) for b in (p.get("neutras") or [])][:2]
                               or neutras_del_pais(pais)})

        return buenas

    datos = preguntar_gemini([{"text": prompt}], vueltas=3)
    if datos:
        try:
            buenas = armar(datos.get("partes", []) if isinstance(datos, dict) else datos)
            if buenas:
                return buenas
        except Exception as error:
            print("Error dividiendo el guion:", error)
    if GROQ:
        print("Gemini no respondió; divido el guion con Groq")
        datos = preguntar_groq(prompt + "\n\nDevuelve un objeto JSON así: {\"partes\": [ ...las partes... ]}")
        if datos:
            lista = datos.get("partes") if isinstance(datos, dict) else datos
            buenas = armar(lista or [])
            if buenas:
                print("Groq dividió el guion en", len(buenas), "partes")
                return buenas
    print("Uso búsquedas generales porque Gemini no respondió")
    return [{"titulo": "NOTICIERO", "texto": guion, "pais": "Colombia",
             "busquedas": ["bogota city", "colombia landscape", "medellin city", "cali colombia"], "busquedas_es": "",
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


ultima_wiki = 0.0


def pedir_wiki(direccion, parametros):
    # Wikimedia y Wikipedia frenan si se les pregunta muy seguido: una pregunta cada 2 segundos
    global ultima_wiki
    for intento in range(3):
        time.sleep(max(0, ultima_wiki + 2 - time.time()))
        r = requests.get(direccion, headers=CABECERA, timeout=30, params=parametros)
        ultima_wiki = time.time()
        if r.status_code != 429:
            break
        time.sleep(10 * (intento + 1))
    return r


def candidatos_wiki(termino):
    clave = ("wiki", termino)
    if clave in cache:
        return cache[clave]
    lista = []
    try:
        r = pedir_wiki(WIKI, {
            "action": "query", "format": "json", "generator": "search",
            "gsrsearch": f"filetype:bitmap {termino}", "gsrnamespace": 6, "gsrlimit": 25,
            "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1920})
        if r.status_code == 200:
            paginas = r.json().get("query", {}).get("pages", {})
            for p in sorted(paginas.values(), key=lambda x: x.get("index", 99)):
                info = (p.get("imageinfo") or [{}])[0]
                if info.get("mime") not in ("image/jpeg", "image/png"):
                    continue
                if info.get("width", 0) < 500:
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


openverse_bloqueos = 0


def candidatos_openverse(termino):
    global openverse_bloqueos
    # Openverse: buscador gratis y sin clave de fotos libres (Flickr, museos y otros)
    clave = ("openverse", termino)
    if clave in cache:
        return cache[clave]
    lista = []
    if openverse_bloqueos >= 2:
        return lista  # hoy no está dejando buscar: no se insiste
    try:
        time.sleep(3)  # sin clave deja hacer pocas búsquedas por minuto
        r = requests.get("https://api.openverse.org/v1/images/", headers=CABECERA, timeout=30,
                         params={"q": termino, "license_type": "commercial,modification",
                                 "category": "photograph", "page_size": 12, "mature": "false"})
        if r.status_code == 200:
            for h in r.json().get("results", []):
                nombres = " ".join(str(t.get("name", "")) for t in h.get("tags") or [])
                if not h.get("url") or (h.get("width") or 0) < 1000 or not permitido(nombres):
                    continue
                if (h.get("height") or 0) > (h.get("width") or 0):
                    continue
                lista.append({"tipo": "foto", "id": "openverse:" + str(h.get("id")), "enlace": h["url"],
                              "mini": h.get("thumbnail") or h["url"], "pequeno": None,
                              "credito": f"{h.get('title') or 'Sin título'} - {h.get('creator') or 'Autor desconocido'} - "
                                         f"CC {str(h.get('license', '')).upper()} {h.get('license_version') or ''} - "
                                         f"{h.get('foreign_landing_url', '')}"})
        else:
            print("Openverse respondió", r.status_code, r.text[:120])
            if r.status_code == 429:
                openverse_bloqueos += 1
    except Exception as error:
        print("Error buscando en Openverse:", type(error).__name__)
    cache[clave] = lista
    return lista


def foto_de_wikipedia(nombre, tema=""):
    # La foto principal del artículo de Wikipedia de esa persona o lugar: es la más segura
    clave = ("wikipedia", nombre)
    if clave in cache:
        return cache[clave]
    lista = []
    comun = {"action": "query", "format": "json", "redirects": 1, "prop": "pageimages|pageprops",
             "piprop": "original|name", "ppprop": "disambiguation"}
    try:
        for extra in ({"titles": nombre},
                      {"generator": "search", "gsrsearch": f'intitle:"{nombre}" {tema}', "gsrlimit": 10}):
            r = pedir_wiki("https://es.wikipedia.org/w/api.php", {**comun, **extra})
            if r.status_code != 200:
                print("Wikipedia respondió", r.status_code)
                break
            paginas = r.json().get("query", {}).get("pages", {})
            if "generator" in extra:
                # El artículo tiene que llamarse como la persona. Si hay varias con el mismo
                # nombre, mejor ninguna foto que la de otra persona
                paginas = {k: p for k, p in paginas.items()
                           if sin_tildes(p.get("title", "")).startswith(sin_tildes(nombre))
                           and "disambiguation" not in p.get("pageprops", {})}
                if len(paginas) != 1:
                    break
            for p in sorted(paginas.values(), key=lambda x: x.get("index", 0)):
                foto = p.get("original") or {}
                if "disambiguation" in p.get("pageprops", {}) or not foto.get("source"):
                    continue
                archivo = p.get("pageimage", "")
                if foto.get("width", 0) < 400 or not foto["source"].lower().endswith((".jpg", ".jpeg", ".png")):
                    continue
                lista.append({"tipo": "foto", "id": "wiki:" + archivo.replace("_", " "), "enlace": foto["source"],
                              "mini": None, "pequeno": None, "persona": nombre,
                              "credito": f"{archivo.replace('_', ' ')} - autor y licencia en "
                                         f"https://commons.wikimedia.org/wiki/File:{archivo}"})
                break
            if lista:
                break
    except Exception as error:
        print("Error buscando en Wikipedia", nombre, type(error).__name__)
    cache[clave] = lista
    return lista


def candidatos_wiki_tema(termino):
    # Wikimedia también sirve para temas y lugares, no solo para personas
    return [{k: v for k, v in c.items() if k != "persona"} for c in candidatos_wiki(termino)]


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


# ---------- CLIP: revisor de fotos gratis, sin claves y sin cupo (corre en el mismo GitHub) ----------
PESOS_CLIP = ("https://github.com/mlfoundations/open_clip/releases/download/v0.2-weights/"
              "vit_b_32-quickgelu-laion400m_e32-46683a32.pt")
HUELLA_CLIP = "46683a32721d5c68911153698992361285d20ca690bb4f317c11e45c03d798fa"
SIRVEN_MINIMO = 0.23        # parecido mínimo entre la foto y el tema de la noticia
# Lo que nunca debe salir: si una foto se parece más a esto que a la noticia, se descarta
DESCARTAR = ["a tv news anchor sitting at a desk in a studio", "a journalist holding a microphone",
             "a person talking to the camera", "a company logo", "a page full of text", "a poster with big letters",
             "a cartoon drawing", "a map", "an abstract background", "a blurry photo of nothing",
             "a mountain landscape", "a flower", "a cat or a dog", "a plate of food", "a priest", "a wedding",
             "a woman posing for a portrait", "a beach at sunset", "a sports ball on the grass",
             "an office desk with a laptop"]
_clip = None


def cargar_clip():
    # Devuelve (torch, modelo, preparar, tokens) o False si no se pudo instalar
    global _clip
    if _clip is not None:
        return _clip
    try:
        try:
            import torch
            import open_clip
        except ImportError:
            print("Instalando CLIP, el revisor de fotos...")
            pip = [sys.executable, "-m", "pip", "install", "-q"]
            if subprocess.run(pip + ["torch", "torchvision", "--index-url",
                                     "https://download.pytorch.org/whl/cpu"]).returncode != 0:
                subprocess.run(pip + ["torch", "torchvision"], check=True)
            subprocess.run(pip + ["open_clip_torch"], check=True)
            import importlib
            importlib.invalidate_caches()
            import torch
            import open_clip
        if not os.path.exists("clip.pt"):
            with requests.get(PESOS_CLIP, stream=True, timeout=120) as r:
                r.raise_for_status()
                with open("clip_parcial.pt", "wb") as archivo:
                    for trozo in r.iter_content(1 << 20):
                        archivo.write(trozo)
            os.replace("clip_parcial.pt", "clip.pt")
        # Se comprueba que el archivo sea exactamente el original antes de abrirlo
        with open("clip.pt", "rb") as archivo:
            if hashlib.file_digest(archivo, "sha256").hexdigest() != HUELLA_CLIP:
                raise ValueError("el archivo de CLIP llegó dañado")
        modelo, _, preparar = open_clip.create_model_and_transforms("ViT-B-32-quickgelu", pretrained=None)
        pesos = torch.load("clip.pt", map_location="cpu", weights_only=False)
        pesos = pesos.get("state_dict", pesos)
        modelo.load_state_dict({k.removeprefix("module."): v for k, v in pesos.items()})
        modelo.eval()
        _clip = (torch, modelo, preparar, open_clip.get_tokenizer("ViT-B-32-quickgelu"))
        print("CLIP listo para revisar fotos")
    except Exception as error:
        print("CLIP no se pudo usar, sigo sin él:", type(error).__name__, str(error)[:200])
        _clip = False
    return _clip


def filtrar_con_clip(parte, validos, miniaturas, maximo=9):
    # Compara cada foto con el tema de la noticia y deja las mejores, de mejor a peor.
    # Devuelve los números de las que sirven, o None si CLIP no está
    clip = cargar_clip()
    if not clip:
        return None
    torch, modelo, preparar, tokens = clip
    try:
        temas = [b for b in [parte.get("descripcion")] + parte["busquedas"] if b]
        evitar = [e for e in DESCARTAR if not any(p in " ".join(temas).lower()
                  for p in e.replace("a ", " ").split() if len(p) > 4)]
        with torch.no_grad():
            t = modelo.encode_text(tokens([f"a photo of {x}" for x in temas + evitar]))
            t = t / t.norm(dim=-1, keepdim=True)
            fotos, cuales = [], []
            for i, datos in enumerate(miniaturas):
                try:
                    fotos.append(preparar(Image.open(io.BytesIO(datos)).convert("RGB")))
                    cuales.append(i)
                except Exception:
                    pass
            if not fotos:
                return []
            f = modelo.encode_image(torch.stack(fotos))
            f = f / f.norm(dim=-1, keepdim=True)
            parecido = f @ t.T
            bueno = parecido[:, :len(temas)].max(dim=1).values
            malo = parecido[:, len(temas):].max(dim=1).values
        notas = [(float(b), i) for b, m, i in zip(bueno, malo, cuales) if b >= SIRVEN_MINIMO and b > m]
        notas.sort(reverse=True)
        print(f"CLIP dejó {len(notas)} de {len(validos)} para: {parte['titulo']}")
        return [i for _, i in notas[:maximo]]
    except Exception as error:
        print("Error con CLIP:", type(error).__name__, str(error)[:200])
        return None


def numeros_buenos(datos, validos):
    # Convierte la respuesta {"buenas": [1, 4]} en la lista de imágenes, sin repetir
    if isinstance(datos, dict):
        datos = datos.get("buenas") or datos.get("partes") or []
    elegidas = []
    for n in datos if isinstance(datos, list) else []:
        if str(n).isdigit() and 1 <= int(n) <= len(validos) and validos[int(n) - 1] not in elegidas:
            elegidas.append(validos[int(n) - 1])
    return elegidas


def mosaico(imagenes):
    # Junta todas las fotos numeradas en una sola imagen: una consulta a Groq en vez de seis
    columnas = 5 if len(imagenes) > 16 else 4 if len(imagenes) > 9 else 3
    filas = math.ceil(len(imagenes) / columnas)
    w, h = 400, 300
    hoja = Image.new("RGB", (columnas * w, filas * h), (0, 0, 0))
    d = ImageDraw.Draw(hoja)
    f = fuente(34)
    for i, datos in enumerate(imagenes):
        x, y = (i % columnas) * w, (i // columnas) * h
        try:
            foto = Image.open(io.BytesIO(datos)).convert("RGB")
            foto.thumbnail((w - 6, h - 6))
            hoja.paste(foto, (x + (w - foto.width) // 2, y + (h - foto.height) // 2))
        except Exception:
            pass
        d.rectangle([x + 3, y + 3, x + 60, y + 47], fill=(225, 6, 44))
        d.text((x + 9, y + 5), str(i + 1), font=f, fill=(255, 255, 255))
    salida = io.BytesIO()
    hoja.save(salida, "JPEG", quality=85)
    return salida.getvalue()


def revisar_fotos(parte, lista):
    # 1. CLIP descarta las que no son del tema.  2. Groq da el visto bueno final.
    # Gemini no se usa aquí: su cupo se guarda para el guion y la voz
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
    instrucciones = (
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
    )
    validos, miniaturas = [], []
    for c in lista:
        datos = miniatura(c)
        if datos:
            validos.append(c)
            miniaturas.append(datos)
    if not validos:
        return []
    mejores = filtrar_con_clip(parte, validos, miniaturas)
    if mejores is not None:
        validos = [validos[i] for i in mejores]
        miniaturas = [miniaturas[i] for i in mejores]
        if not validos:
            return []
    else:
        validos, miniaturas = validos[:16], miniaturas[:16]
    if GROQ:
        hoja = base64.b64encode(mosaico(miniaturas)).decode()
        datos = preguntar_groq([
            {"type": "text", "text": instrucciones + (
                f"\n\nLas {len(validos)} imágenes vienen juntas en una sola hoja; cada una tiene su "
                "número en un cuadro rojo, arriba a la izquierda. Usa esos números.")},
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + hoja}}], vista=True)
        if datos is not None:
            elegidas = numeros_buenos(datos, validos)
            print(f"Groq aprobó {len(elegidas)} de {len(validos)} para: {parte['titulo']}")
            return elegidas
    if mejores is not None:
        print("Groq no pudo; uso las que aprobó CLIP:", parte["titulo"])
        return validos[:7]
    print("OJO: fotos SIN REVISAR en:", parte["titulo"])
    return validos[:6]


def sin_tildes(texto):
    texto = unicodedata.normalize("NFC", texto)
    return (texto.lower().replace("á", "a").replace("é", "e").replace("í", "i")
            .replace("ó", "o").replace("ú", "u").replace("ñ", "n"))


def es_de_la_persona(c):
    # La foto de Wikimedia sirve si su nombre de archivo trae el apellido de la persona
    palabras = [p for p in sin_tildes(c.get("persona", "")).split() if len(p) > 3]
    titulo = sin_tildes(c["id"])
    return bool(palabras) and palabras[-1] in titulo


MAX_POR_NOTICIA = 64


def buscar_fotos(terminos, vistos, por_fuente):
    lista = []
    for termino in terminos:
        for tipo in ("video", "foto", "wiki", "openverse"):
            opciones = (candidatos_openverse(termino) if tipo == "openverse" else
                        candidatos_wiki_tema(termino) if tipo == "wiki" else candidatos(tipo, termino))
            agregados = 0
            for c in opciones:
                clave = (c["tipo"], c["id"])
                if clave in usados or clave in vistos:
                    continue
                lista.append(c)
                vistos.add(clave)
                agregados += 1
                if agregados == por_fuente:
                    break
    return lista[:MAX_POR_NOTICIA]


def material_de_parte(parte, segundos=30):
    print(f"--- {parte['titulo']} | búsquedas: {parte['busquedas']} | "
          f"personajes: {parte['personajes']}")
    seguras, dudosas, vistos = [], [], set()
    # Fotos de personas y lugares con su nombre en el archivo: entran directo, sin gastar cupo
    for termino in parte["personajes"]:
        agregados = 0
        principal = foto_de_wikipedia(termino, parte["busquedas_es"] or parte["titulo"])
        for c in principal + [x for x in candidatos_wiki(termino) if es_de_la_persona(x)]:
            clave = (c["tipo"], c["id"])
            if clave in usados or clave in vistos:
                continue
            # Con una sola palabra (Pitbull) puede salir otra cosa (un perro): esas se revisan
            (seguras if len(termino.split()) > 1 else dudosas).append(c)
            vistos.add(clave)
            agregados += 1
            if agregados == 3:
                break
    print(f"Fotos de personas encontradas para '{parte['titulo']}':", [c["persona"] for c in seguras])
    aprobados = seguras + revisar_fotos(parte, dudosas + buscar_fotos(parte["busquedas"][:4], vistos, 4))
    # Si no alcanza para cambiar de imagen, se busca otra vez en lugar de repetir
    if len(aprobados) < math.ceil(segundos / 9) and parte["busquedas"][4:]:
        print("Pocas imágenes: busco más con", parte["busquedas"][4:])
        aprobados += revisar_fotos(parte, buscar_fotos(parte["busquedas"][4:], vistos, 4))
    time.sleep(3)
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
    for termino in parte["neutras"] + neutras_del_pais(parte["pais"]):
        for tipo in orden:
            for c in candidatos(tipo, termino):
                if (c["tipo"], c["id"]) not in usados:
                    archivo = bajar(numero, c)
                    if archivo:
                        print(f"Toma {numero}: {tipo} del país de '{termino}'")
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


# ---------------- GRÁFICA DEL NOTICIERO ----------------
from PIL import ImageFilter

ROJO = (225, 6, 44)
ROJO_OSCURO = (150, 0, 24)
AZUL_NOCHE = (6, 12, 26)
AZUL_TINTA = (10, 22, 48)
BLANCO = (255, 255, 255)
GRIS_CLARO = (196, 206, 224)
ESCALA = 2  # se dibuja al doble y se reduce: bordes más finos

FUENTES_WEB = {
    "titular": "https://cdn.jsdelivr.net/npm/@fontsource/montserrat@5/files/montserrat-latin-800-normal.woff",
    "marca": "https://cdn.jsdelivr.net/npm/@fontsource/montserrat@5/files/montserrat-latin-700-normal.woff",
    "texto": "https://cdn.jsdelivr.net/npm/@fontsource/inter@5/files/inter-latin-600-normal.woff",
}
RESPALDO = {
    "titular": "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf",
    "marca": "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "texto": "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
}
_rutas_fuentes = {}


def ruta_fuente(tipo):
    if tipo in _rutas_fuentes:
        return _rutas_fuentes[tipo]
    ruta = f"fuente_{tipo}.woff"
    if not os.path.exists(ruta):
        try:
            r = requests.get(FUENTES_WEB[tipo], timeout=30)
            if r.status_code == 200 and len(r.content) > 5000:
                with open(ruta, "wb") as archivo:
                    archivo.write(r.content)
        except Exception as error:
            print("No se pudo bajar la fuente", tipo, error)
    if not os.path.exists(ruta):
        ruta = RESPALDO[tipo]
    _rutas_fuentes[tipo] = ruta
    return ruta


def letra(tipo, tamano):
    try:
        return ImageFont.truetype(ruta_fuente(tipo), int(tamano * ESCALA))
    except Exception:
        return ImageFont.truetype(RESPALDO[tipo], int(tamano * ESCALA))


def S(v):
    return int(round(v * ESCALA))


def ancho_espaciado(d, texto, f, espacio):
    return sum(d.textlength(c, font=f) for c in texto) + S(espacio) * (len(texto) - 1)


def texto_espaciado(d, xy, texto, f, relleno, espacio):
    x, y = xy
    for c in texto:
        d.text((x, y), c, font=f, fill=relleno)
        x += d.textlength(c, font=f) + S(espacio)


def sombra(base, caja, radio, opacidad):
    capa = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(capa).rectangle(caja, fill=(0, 0, 0, opacidad))
    base.alpha_composite(capa.filter(ImageFilter.GaussianBlur(S(radio))))


def degradado_h(ancho, alto, c1, c2):
    g = Image.new("RGBA", (ancho, alto))
    d = ImageDraw.Draw(g)
    for x in range(ancho):
        t = x / max(1, ancho - 1)
        d.line([(x, 0), (x, alto)], fill=tuple(int(a + (b - a) * t) for a, b in zip(c1, c2)))
    return g


def partir(d, texto, f, ancho_max, max_lineas):
    lineas, actual = [], ""
    for palabra in texto.split():
        prueba = (actual + " " + palabra).strip()
        if d.textlength(prueba, font=f) <= ancho_max:
            actual = prueba
        else:
            if actual:
                lineas.append(actual)
            actual = palabra
    if actual:
        lineas.append(actual)
    return lineas[:max_lineas]


def rotulo(titulo, fecha, nombre, marca="NOTICIERO", logo=True):
    W, H = S(ANCHO), S(ALTO)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    # Oscurecer suave la parte de abajo para que se lea sobre cualquier foto
    capa = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dc = ImageDraw.Draw(capa)
    alto_sombra = S(430)
    for i in range(alto_sombra):
        a = int(185 * (i / alto_sombra) ** 1.8)
        dc.line([(0, H - alto_sombra + i), (W, H - alto_sombra + i)], fill=(2, 6, 16, a))
    img.alpha_composite(capa)
    d = ImageDraw.Draw(img)

    # Logo arriba a la derecha
    if logo:
        fm = letra("titular", 34)
        fs = letra("texto", 15)
        ancho_marca = d.textlength("NOTICIERO", font=fm)
        xm = W - S(72) - ancho_marca
        d.rectangle([xm - S(20), S(58), xm - S(12), S(100)], fill=ROJO)
        d.text((xm + S(2), S(60)), "NOTICIERO", font=fm, fill=(255, 255, 255, 240))
        texto_espaciado(d, (xm + S(4), S(104)), "COLOMBIA", fs, (255, 255, 255, 190), 6)

    # Titular
    x0, y0, alto_barra = S(96), H - S(262), S(112)
    texto = titulo.upper()
    tam = 54
    ft = letra("titular", tam)
    ancho_marca_bloque = S(250)
    ancho_max = W - x0 - ancho_marca_bloque - S(200)
    while d.textlength(texto, font=ft) > ancho_max and tam > 30:
        tam -= 2
        ft = letra("titular", tam)
    ancho_texto = d.textlength(texto, font=ft)
    x_panel = x0 + ancho_marca_bloque - S(30)
    x_fin = x_panel + S(100) + ancho_texto + S(60)

    sombra(img, [x0, y0 + S(10), x_fin, y0 + alto_barra + S(56)], 18, 150)
    d = ImageDraw.Draw(img)
    # Panel blanco con un leve degradado
    panel = degradado_h(int(x_fin - x_panel), alto_barra, (255, 255, 255), (232, 236, 244))
    img.alpha_composite(panel, (int(x_panel), int(y0)))
    d = ImageDraw.Draw(img)
    d.rectangle([x_panel, y0, x_fin, y0 + S(4)], fill=ROJO)
    d.text((x_panel + S(100), y0 + (alto_barra - S(tam)) / 2 - S(6)), texto, font=ft, fill=AZUL_TINTA)

    # Bloque rojo de la marca, con borde inclinado
    bloque = degradado_h(ancho_marca_bloque + S(40), alto_barra, ROJO, ROJO_OSCURO)
    mascara = Image.new("L", bloque.size, 0)
    ImageDraw.Draw(mascara).polygon(
        [(0, 0), (ancho_marca_bloque + S(40), 0), (ancho_marca_bloque, alto_barra), (0, alto_barra)], fill=255)
    img.paste(bloque, (int(x0), int(y0)), mascara)
    d = ImageDraw.Draw(img)
    fb = letra("marca", 26)
    wb = ancho_espaciado(d, marca, fb, 3)
    texto_espaciado(d, (x0 + (ancho_marca_bloque - wb) / 2, y0 + (alto_barra - S(26)) / 2 - S(4)),
                    marca, fb, BLANCO, 3)

    # Franja inferior con la fecha
    ff = letra("texto", 21)
    fecha_txt = fecha.upper()
    wf = ancho_espaciado(d, fecha_txt, ff, 3)
    y_f = y0 + alto_barra
    d.rectangle([x0, y_f, x0 + S(70) + wf + S(40), y_f + S(50)], fill=(*AZUL_NOCHE, 235))
    d.rectangle([x0 + S(30), y_f + S(19), x0 + S(42), y_f + S(31)], fill=ROJO)
    texto_espaciado(d, (x0 + S(62), y_f + S(12)), fecha_txt, ff, GRIS_CLARO, 3)

    img.resize((ANCHO, ALTO), Image.LANCZOS).save(nombre)


def cortinilla(titulo, fecha, nombre, seccion="general"):
    W, H = S(ANCHO), S(ALTO)
    con_video = fondo_de(seccion) is not None
    if con_video:
        # Velo oscuro a la izquierda para que el texto se lea sobre el video
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        velo = degradado_h(W, H, (4, 10, 24), (4, 10, 24))
        alfa = Image.linear_gradient("L").rotate(90).resize((W, H)).point(lambda a: 235 - a * 150 // 255)
        velo.putalpha(alfa)
        img.alpha_composite(velo)
    else:
        # Fondo: degradado radial azul profundo
        pequeno = Image.new("RGB", (192, 108))
        pp = pequeno.load()
        for y in range(108):
            for x in range(192):
                dx, dy = (x - 60) / 192, (y - 40) / 108
                t = min(1.0, (dx * dx * 1.4 + dy * dy) ** 0.5 * 1.5)
                pp[x, y] = tuple(int(a + (b - a) * t) for a, b in zip((20, 44, 92), AZUL_NOCHE))
        img = pequeno.resize((W, H), Image.BICUBIC).convert("RGBA")

        # Luces desenfocadas
        luces = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        dl = ImageDraw.Draw(luces)
        for cx, cy, r, color in [(1500, 260, 220, (60, 120, 255, 70)), (1720, 760, 160, (225, 6, 44, 60)),
                                 (1180, 900, 120, (90, 160, 255, 45)), (300, 150, 180, (60, 110, 230, 35))]:
            dl.ellipse([S(cx - r), S(cy - r), S(cx + r), S(cy + r)], fill=color)
        img.alpha_composite(luces.filter(ImageFilter.GaussianBlur(S(70))))
    d = ImageDraw.Draw(img)
    x = S(150)
    # Etiqueta
    fb = letra("marca", 28)
    marca = ETIQUETAS.get(seccion, "NOTICIERO")
    wb = ancho_espaciado(d, marca, fb, 4)
    etiqueta = degradado_h(int(wb + S(70)), S(58), ROJO, ROJO_OSCURO)
    mascara = Image.new("L", etiqueta.size, 0)
    ImageDraw.Draw(mascara).polygon([(0, 0), (etiqueta.width, 0), (etiqueta.width - S(18), S(58)), (0, S(58))], fill=255)
    img.paste(etiqueta, (x, S(330)), mascara)
    d = ImageDraw.Draw(img)
    texto_espaciado(d, (x + S(26), S(342)), marca, fb, BLANCO, 4)

    texto = "GRACIAS POR ACOMPAÑARNOS" if titulo.upper() == "NOTICIERO" else titulo.upper()
    tam = 92
    ft = letra("titular", tam)
    lineas = partir(d, texto, ft, S(960), 3)
    while len(partir(d, texto, ft, S(960), 9)) > 3 and tam > 60:
        tam -= 4
        ft = letra("titular", tam)
        lineas = partir(d, texto, ft, S(960), 3)
    y = S(420)
    for linea in lineas:
        sombra_txt = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(sombra_txt).text((x, y + S(4)), linea, font=ft, fill=(0, 0, 0, 120))
        img.alpha_composite(sombra_txt.filter(ImageFilter.GaussianBlur(S(6))))
        d = ImageDraw.Draw(img)
        d.text((x, y), linea, font=ft, fill=BLANCO)
        y += S(tam * 1.12)
    linea_roja = degradado_h(S(320), S(6), ROJO, AZUL_NOCHE)
    img.alpha_composite(linea_roja, (x, int(y + S(28))))
    ff = letra("texto", 26)
    texto_espaciado(d, (x, y + S(62)), fecha.upper(), ff, GRIS_CLARO, 4)

    if con_video:
        img.resize((ANCHO, ALTO), Image.LANCZOS).save(nombre)
    else:
        img.convert("RGB").resize((ANCHO, ALTO), Image.LANCZOS).save(nombre)


# ---------------- ÍCONOS ANIMADOS DE LA CORTINILLA ----------------
import math

ETIQUETAS = {"nacional": "NACIONAL", "internacional": "INTERNACIONAL", "deportes": "DEPORTES",
             "deportes_nacional": "DEPORTES", "deportes_internacional": "DEPORTES",
             "salud": "SALUD", "tecnologia": "TECNOLOGÍA", "farandula": "FARÁNDULA"}
PALABRAS_DEPORTE = ["soccer", "football", "stadium", "cycling", "tennis", "sport", "athlete",
                    "boxing", "basketball", "baseball", "race", "olympic", "goal", "futbol"]
# Si en el proyecto existe uno de estos videos, se usa de fondo en esa cortinilla
FONDOS_VIDEO = {"tecnologia": "fondos/tecnologia.mp4"}
# Si no hay video propio, se busca esta foto en Pixabay para el fondo
FONDOS_FOTO = {"tecnologia": "robot hand human hand"}
_fondos = {}


def fondo_de(seccion):
    # Devuelve ("video", ruta), ("foto", ruta) o None
    if seccion in _fondos:
        return _fondos[seccion]
    resultado = None
    if os.path.exists(FONDOS_VIDEO.get(seccion, "")):
        resultado = ("video", FONDOS_VIDEO[seccion])
    elif seccion in FONDOS_FOTO:
        for c in candidatos("foto", FONDOS_FOTO[seccion])[:3]:
            archivo = descargar(c["enlace"], f"fondo_{seccion}.jpg")
            if archivo:
                resultado = ("foto", archivo)
                break
    _fondos[seccion] = resultado
    return resultado
CENTRO_ICONO = (1560, 540)
RADIO_ICONO = 270
_balon = None


def seccion_de(parte):
    s = (parte.get("seccion") or "").lower().strip()
    s = s.replace("í", "i").replace("á", "a").replace("é", "e").replace("ó", "o")
    if s in ETIQUETAS and s != "deportes":
        return s
    if s == "deportes" or any(p in " ".join(parte.get("busquedas", [])).lower() for p in PALABRAS_DEPORTE):
        return "deportes_nacional" if es_colombia(parte.get("pais")) else "deportes_internacional"
    return "general"


def _numpy():
    try:
        import numpy
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "numpy"], check=False)
        import numpy
    return numpy


_centros_balon = None


def _centros(np):
    global _centros_balon
    if _centros_balon is None:
        f = (1 + 5 ** 0.5) / 2
        ico = []
        for a in (-1, 1):
            for b in (-f, f):
                ico += [(0, a, b), (a, b, 0), (b, 0, a)]
        import itertools
        v = np.array(ico, float)
        lado = min(np.linalg.norm(v[i] - v[j]) for i in range(12) for j in range(i + 1, 12))
        dode = []
        for i, j, k in itertools.combinations(range(12), 3):
            if all(abs(np.linalg.norm(v[a] - v[b]) - lado) < 1e-6 for a, b in ((i, j), (j, k), (i, k))):
                dode.append(tuple((v[i] + v[j] + v[k]) / 3))
        p = np.array(ico, float)
        h = np.array(dode, float)
        p /= np.linalg.norm(p, axis=1)[:, None]
        h /= np.linalg.norm(h, axis=1)[:, None]
        _centros_balon = (p, h)
    return _centros_balon


def balon_3d(tam, angulo):
    # Balón de verdad en 3D: cada punto de la esfera se pinta según el parche más cercano
    np = _numpy()
    pent, hexa = _centros(np)
    n = tam * 2
    eje = np.linspace(-1, 1, n)
    x, y = np.meshgrid(eje, eje)
    r2 = x * x + y * y
    dentro = r2 <= 1
    z = np.sqrt(np.clip(1 - r2, 0, 1))
    pts = np.stack([x, -y, z], axis=-1)
    # Giro alrededor de un eje inclinado
    k = np.array([0.35, 1.0, 0.2])
    k /= np.linalg.norm(k)
    c, s = np.cos(-angulo), np.sin(-angulo)
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    R = np.eye(3) + s * K + (1 - c) * K @ K
    q = pts @ R.T
    dp = (q @ pent.T).max(axis=-1)
    dh_todos = q @ hexa.T
    dh = dh_todos.max(axis=-1)
    dh2 = np.sort(dh_todos, axis=-1)[..., -2]
    sesgo = -0.015
    es_pent = dp + sesgo > dh
    costura = np.where(es_pent, np.abs(dp + sesgo - dh), np.minimum(np.abs(dh - dp - sesgo), dh - dh2)) < 0.006
    color = np.where(es_pent[..., None], np.array([22, 26, 38]), np.array([246, 247, 250])).astype(float)
    color = np.where(costura[..., None], np.array([120, 126, 140]), color)
    luz = np.array([-0.45, 0.55, 0.7])
    luz /= np.linalg.norm(luz)
    difusa = np.clip(pts @ luz, 0, 1)
    brillo = np.clip(pts @ (luz + np.array([0, 0, 1])) / np.linalg.norm(luz + np.array([0, 0, 1])), 0, 1) ** 40
    borde = 1 - 0.35 * (1 - z) ** 2
    color = color * (0.28 + 0.72 * difusa)[..., None] * borde[..., None] + 255 * 0.45 * brillo[..., None]
    rgba = np.zeros((n, n, 4), np.uint8)
    rgba[..., :3] = np.clip(color, 0, 255).astype(np.uint8)
    rgba[..., 3] = np.where(dentro, 255, 0)
    return Image.fromarray(rgba, "RGBA").resize((tam, tam), Image.LANCZOS)


def icono_balon(t, centro=None, radio=None, halo_color=(70, 130, 255, 60)):
    radio = radio or RADIO_ICONO
    cx, cy = centro or CENTRO_ICONO
    girado = balon_3d(radio * 2, t * 2.4)
    capa = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
    halo = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
    ImageDraw.Draw(halo).ellipse([cx - radio - 40, cy - radio - 40,
                                  cx + radio + 40, cy + radio + 40], fill=halo_color)
    capa.alpha_composite(halo.filter(ImageFilter.GaussianBlur(50)))
    # Sombra del balón
    sombra_b = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
    ImageDraw.Draw(sombra_b).ellipse([cx - radio + 20, cy - radio + 40, cx + radio + 30, cy + radio + 50],
                                     fill=(0, 0, 0, 110))
    capa.alpha_composite(sombra_b.filter(ImageFilter.GaussianBlur(28)))
    capa.alpha_composite(girado, (cx - radio, cy - radio))
    return capa


def icono_globo(t):
    k = 2
    cx, cy, R = CENTRO_ICONO[0] * k, CENTRO_ICONO[1] * k, (RADIO_ICONO + 60) * k
    capa = Image.new("RGBA", (ANCHO * k, ALTO * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(capa)
    d.ellipse([cx - R, cy - R, cx + R, cy + R], outline=(255, 255, 255, 60), width=3 * k)
    for lat in (-60, -30, 0, 30, 60):
        yy = cy + R * math.sin(math.radians(lat))
        rx = R * math.cos(math.radians(lat))
        ry = rx * 0.12
        d.ellipse([cx - rx, yy - ry, cx + rx, yy + ry], outline=(255, 255, 255, 30), width=2 * k)
    giro = t * 60
    for lon in range(0, 180, 30):
        rx = abs(R * math.sin(math.radians(lon + giro)))
        if rx > 2:
            d.ellipse([cx - rx, cy - R, cx + rx, cy + R], outline=(255, 255, 255, 34), width=2 * k)
    a0 = 200 + t * 120
    d.arc([cx - R, cy - R, cx + R, cy + R], a0, a0 + 65, fill=(*ROJO, 230), width=6 * k)
    return capa.resize((ANCHO, ALTO), Image.LANCZOS)


def icono_bandera(t):
    # Bandera de Colombia ondeando: amarillo, azul y rojo
    np = _numpy()
    k = 2
    ancho, alto = 600 * k, 400 * k
    lienzo_alto = alto + 120 * k
    x = np.arange(ancho)[None, :].astype(float)
    y = np.arange(lienzo_alto)[:, None].astype(float)
    u = x / ancho
    fase = 2 * np.pi * (u * 1.4 - t * 1.1)
    onda = 26 * k * np.sin(fase) * (0.25 + 0.75 * u)
    v = (y - 60 * k - onda) / alto
    dentro = (v >= 0) & (v <= 1)
    color = np.where((v < 0.5)[..., None], np.array([252, 209, 22]),
                     np.where((v < 0.75)[..., None], np.array([0, 56, 147]), np.array([206, 17, 38])))
    luz = 0.82 + 0.22 * np.cos(fase - 0.6)
    color = np.clip(color * luz[..., None], 0, 255)
    rgba = np.zeros((lienzo_alto, ancho, 4), np.uint8)
    rgba[..., :3] = color.astype(np.uint8)
    rgba[..., 3] = np.where(dentro, 255, 0)
    imagen = Image.fromarray(rgba, "RGBA").resize((ancho // k, lienzo_alto // k), Image.LANCZOS)
    capa = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
    cx, cy = CENTRO_ICONO
    halo = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
    ImageDraw.Draw(halo).ellipse([cx - 360, cy - 260, cx + 360, cy + 260], fill=(70, 130, 255, 55))
    capa.alpha_composite(halo.filter(ImageFilter.GaussianBlur(60)))
    sombra_b = Image.new("RGBA", imagen.size, (0, 0, 0, 0))
    sombra_b.putalpha(imagen.getchannel("A").point(lambda a: a * 90 // 255))
    capa.alpha_composite(sombra_b.filter(ImageFilter.GaussianBlur(18)), (cx - 300 + 14, cy - 260 + 22))
    capa.alpha_composite(imagen, (cx - 300, cy - 260))
    return capa


def icono(seccion, t):
    if seccion == "nacional":
        return icono_bandera(t)
    if seccion == "deportes_nacional":
        # Balón girando delante de la bandera de Colombia ondeando
        capa = icono_bandera(t)
        capa.alpha_composite(icono_balon(t, (CENTRO_ICONO[0] + 150, CENTRO_ICONO[1] + 150), 170,
                                         (255, 210, 60, 45)))
        return capa
    if seccion in ("deportes", "deportes_internacional"):
        # Balón girando dentro de la red de la Tierra: las dos cosas juntas
        capa = icono_balon(t)
        capa.alpha_composite(icono_globo(t))
        return capa
    return icono_globo(t)


def hacer_cortinilla(numero, imagen, cuadros, seccion="general"):
    salida = f"toma_{numero:03d}.mp4"
    fondo = fondo_de(seccion)
    if fondo:
        f = max(1, min(10, cuadros // 3))
        if fondo[0] == "video":
            entrada = ["-stream_loop", "-1", "-i", fondo[1]]
            base = (f"[0:v]scale={ANCHO}:{ALTO}:force_original_aspect_ratio=increase,crop={ANCHO}:{ALTO},"
                    f"fps={FPS},setsar=1[b];")
        else:
            entrada = ["-loop", "1", "-framerate", str(FPS), "-i", fondo[1]]
            base = (f"[0:v]scale=2400:1350:force_original_aspect_ratio=increase,crop=2400:1350,"
                    f"zoompan=z='1+0.08*on/{cuadros}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
                    f":d=1:s={ANCHO}x{ALTO}:fps={FPS},setsar=1[b];")
        filtro = (base + f"[b][1:v]overlay=0:0,format=yuv420p,"
                  f"fade=t=in:s=0:n={f},fade=t=out:s={max(0, cuadros - f)}:n={f}[v]")
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error"] + entrada + ["-i", imagen, "-filter_complex", filtro, "-map", "[v]", "-an",
                            "-frames:v", str(cuadros), "-r", str(FPS),
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", salida])
        if r.returncode == 0:
            return salida
        print("Falló el fondo de video, uso la cortinilla normal")
    fondo = Image.open(imagen).convert("RGBA")
    carpeta = f"cuadros_{numero:03d}"
    os.makedirs(carpeta, exist_ok=True)
    for i in range(cuadros):
        cuadro = fondo.copy()
        cuadro.alpha_composite(icono(seccion, i / FPS))
        cuadro.convert("RGB").save(f"{carpeta}/{i:04d}.jpg", quality=92)
    f = max(1, min(10, cuadros // 3))
    filtro = (f"[0:v]scale={ANCHO}:{ALTO},setsar=1,format=yuv420p,"
              f"fade=t=in:s=0:n={f},fade=t=out:s={max(0, cuadros - f)}:n={f}[v]")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS),
                    "-i", f"{carpeta}/%04d.jpg", "-filter_complex", filtro,
                    "-map", "[v]", "-an", "-frames:v", str(cuadros), "-r", str(FPS),
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", salida], check=True)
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
        # Se agranda mucho antes del acercamiento para que el movimiento sea suave y no vibre
        filtro = (f"[0:v]scale=4800:2700:force_original_aspect_ratio=increase:flags=bicubic,"
                  f"crop=4800:2700:(iw-4800)/2:(ih-2700)/4,"
                  f"zoompan=z='1+0.08*on/{cuadros}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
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


# La presentadora está apagada por ahora. Para volver a usarla: cambiar False por True
USAR_PRESENTADORA = False


def video_cabezote():
    if not USAR_PRESENTADORA:
        return None
    # cabezote.mp4 sirve todos los días. Si hay varios (cabezote1.mp4, cabezote2.mp4...) se turnan
    varios = [f"cabezote{n}.mp4" for n in range(1, 32) if os.path.exists(f"cabezote{n}.mp4")]
    if varios:
        return varios[datetime.datetime.now(ZoneInfo("America/Bogota")).toordinal() % len(varios)]
    return "cabezote.mp4" if os.path.exists("cabezote.mp4") else None


def tiempos_titulares(texto, cuantos, segundos):
    # En qué segundo se empieza a leer cada titular (son las últimas frases del saludo)
    frases = [f for f in re.split(r"(?<=[.!?])\s+", texto.strip()) if f]
    if len(frases) <= cuantos:
        return [segundos * (0.3 + 0.7 * i / cuantos) for i in range(cuantos)]
    total = sum(len(f) for f in frases)
    primero = len(frases) - cuantos
    return [segundos * sum(len(f) for f in frases[:primero + i]) / total for i in range(cuantos)]


def hacer_cabezote(numero, base, parte, titulares, fecha, cuadros):
    # La presentadora al fondo y los titulares del día cambiando abajo, al ritmo de la voz
    salida = f"toma_{numero:03d}.mp4"
    segundos = cuadros / FPS
    inicios = [0.0] + tiempos_titulares(parte["texto"], len(titulares), segundos)
    textos = ["Búho Noticias"] + titulares
    # El video va y vuelve, para que al repetirse no se note el salto
    ida_y_vuelta = subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-t", "15", "-i", base, "-filter_complex",
         f"[0:v]fps={FPS},scale={ANCHO}:{ALTO}:force_original_aspect_ratio=increase:flags=lanczos,"
         f"crop={ANCHO}:{ALTO},setsar=1,format=yuv420p,split[x][y];[y]reverse[z];[x][z]concat=n=2:v=1[v]",
         "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "cabezote_base.mp4"])
    if ida_y_vuelta.returncode == 0:
        base = "cabezote_base.mp4"
    entradas, filtro, previo = ["-stream_loop", "-1", "-i", base], "", "b"
    filtro += (f"[0:v]fps={FPS},scale={ANCHO}:{ALTO}:force_original_aspect_ratio=increase,"
               f"crop={ANCHO}:{ALTO},setsar=1[b];")
    for i, texto in enumerate(textos):
        capa = f"cabezote_{i}.png"
        rotulo(texto, fecha, capa, marca="TITULARES" if i else "NACIONAL", logo=False)
        entradas += ["-i", capa]
        fin = inicios[i + 1] if i + 1 < len(inicios) else segundos + 1
        filtro += (f"[{previo}][{i + 1}:v]overlay=0:0:enable='gte(t,{inicios[i]:.2f})*lt(t,{fin:.2f})'[c{i}];")
        previo = f"c{i}"
    filtro += f"[{previo}]format=yuv420p,fade=t=out:s={max(0, cuadros - 10)}:n=10[v]"
    r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error"] + entradas +
                       ["-filter_complex", filtro, "-map", "[v]", "-an", "-frames:v", str(cuadros),
                        "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", salida],
                       capture_output=True, text=True)
    if r.returncode != 0:
        print("Falló el cabezote, sigo con imágenes normales:", r.stderr[-300:])
        return None
    print("Cabezote listo con los titulares:", titulares)
    return salida


def guardar_creditos():
    if not creditos:
        return
    with open("guion.txt", "a", encoding="utf-8") as archivo:
        archivo.write("\n\n----------------------------------------\n")
        archivo.write("CRÉDITOS DE IMÁGENES (copiar en la descripción de YouTube)\n")
        archivo.write("Fotos de Wikimedia Commons y Openverse:\n")
        for credito in creditos:
            archivo.write("- " + credito + "\n")
        archivo.write("Videos y fotos de stock: Pixabay\n")
    print("Créditos guardados:", len(creditos))



def poner_intro(ruta_intro, comando="ffmpeg", ruta_cierre=None):
    # Pone la entrada del búho al comienzo y el cierre (búho guiñando) al final, si existen
    piezas = [r for r in (ruta_intro,) if r and os.path.exists(r)]
    cierre = ruta_cierre if ruta_cierre and os.path.exists(ruta_cierre) else None
    if not piezas and not cierre:
        print("No encontré la entrada ni el cierre - el noticiero sale sin ellos")
        return
    print("Poniendo la entrada y el cierre del búho...")
    os.replace("noticiero.mp4", "noticiero_sin_intro.mp4")
    archivos = piezas + ["noticiero_sin_intro.mp4"] + ([cierre] if cierre else [])
    entradas, filtro, uniones = [], "", ""
    for k, a in enumerate(archivos):
        entradas += ["-i", a]
        filtro += (f"[{k}:v]scale=1920:1080,fps=30,setsar=1,format=yuv420p[v{k}];"
                   f"[{k}:a]aresample=44100,aformat=channel_layouts=stereo[a{k}];")
        uniones += f"[v{k}][a{k}]"
    filtro += f"{uniones}concat=n={len(archivos)}:v=1:a=1[v][a]"
    r = subprocess.run([comando, "-y", "-loglevel", "error"] + entradas +
                       ["-filter_complex", filtro, "-map", "[v]", "-map", "[a]",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                        "-c:a", "aac", "-b:a", "160k", "noticiero.mp4"])
    if r.returncode != 0:
        print("No pude poner la entrada y el cierre; dejo el noticiero sin ellos")
        os.replace("noticiero_sin_intro.mp4", "noticiero.mp4")


def principal():
    with open("guion.txt", encoding="utf-8") as archivo:
        guion = archivo.read()
    # En "solo_video" el guion trae al final los créditos del video anterior: se quitan
    guion = guion.split("\n----------------------------------------")[0].strip() + "\n"
    with open("guion.txt", "w", encoding="utf-8") as archivo:
        archivo.write(guion)
    total_voz = duracion("noticiero.mp3")
    fecha = fecha_hoy()
    partes = dividir_guion(guion)
    # La despedida va pegada a la última noticia: sin cortinilla ni letrero aparte
    if len(partes) > 2:
        ultima_parte = partes[-1]
        if (ultima_parte.get("seccion") == "despedida" or "despedida" in ultima_parte["titulo"].lower()
                or ("hasta mañana" in ultima_parte["texto"].lower() and len(ultima_parte["texto"]) < 300)):
            partes[-2]["texto"] += " " + ultima_parte["texto"]
            partes.pop()
            print("La despedida quedó unida a la última noticia")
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
            seccion = seccion_de(parte)
            cortinilla(parte["titulo"], fecha, imagen, seccion)
            inicio = round(tiempo * FPS)
            tiempo += duracion_transicion
            cuadros = max(1, round(tiempo * FPS) - inicio)
            tomas.append(hacer_cortinilla(numero, imagen, cuadros, seccion))
            audios.append("transicion.wav")
            numero += 1
        if indice == 0 and ultima > 0 and video_cabezote():
            titulares = parte.get("titulares") or [p["titulo"] for p in partes[1:4]]
            cuadros = max(1, round(voces[0][1] * FPS))
            toma = hacer_cabezote(numero, video_cabezote(), parte, titulares, fecha, cuadros)
            if toma:
                tomas.append(toma)
                audios.append(voces[0][0])
                tiempo += voces[0][1]
                numero += 1
                continue
        capa = f"rotulo_{indice:02d}.png"
        rotulo(parte["titulo"], fecha, capa)
        nombre_voz, largo = voces[indice]
        aprobados = material_de_parte(parte, largo)
        audios.append(nombre_voz)
        cantidad = max(1, round(largo / SEGUNDOS_POR_TOMA))
        # Si hay poco material, menos tomas y más largas (máximo 14 s cada una) en vez de repetir
        cantidad = max(1, min(cantidad, max(len(aprobados), math.ceil(largo / 14))))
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
    poner_intro("intro.mp4", ruta_cierre="cierre.mp4")
    guardar_creditos()
    print(f"Tiempo total: {(time.time() - INICIO) / 60:.0f} minutos")
    print("Video listo con", len(tomas), "tomas y", len(partes) - 1, "transiciones")


principal()