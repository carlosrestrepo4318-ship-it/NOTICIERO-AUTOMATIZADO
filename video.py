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
from concurrent.futures import ThreadPoolExecutor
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
SEGUNDOS_POR_TOMA = 2.7
SEGUNDOS_TRANSICION = 1.8
FUENTE = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
_correr_original = subprocess.run


def _correr_con_limite(*argumentos, **opciones):
    # Ningún paso puede quedarse congelado para siempre: máximo 15 minutos cada uno
    opciones.setdefault("timeout", 900)
    opciones.setdefault("stdin", subprocess.DEVNULL)
    return _correr_original(*argumentos, **opciones)


subprocess.run = _correr_con_limite
URL_GEMINI = "https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent"
MODELOS_GEMINI = ["gemini-flash-latest", "gemini-flash-lite-latest", "gemini-pro-latest"]


# ---------- Límite de esperas: para que el noticiero nunca se demore horas ----------
MINUTOS_MAX_IA = 50          # pasado este tiempo ya no se le pregunta más a la IA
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


groq_ritmo = {}      # modelo -> (cuándo, tokens gastados en el último minuto, tokens por minuto, lo que cuesta un pedido)
LIMITE_GROQ = 7000   # tokens de entrada por minuto que deja Groq gratis; si cambia, se aprende del aviso de Groq


def esperar_turno_groq(modelo, vista):
    # Se espera lo justo ANTES de preguntar, en vez de chocar con el límite y perder el turno
    if modelo not in groq_ritmo or not vista:
        return
    cuando, gastado, limite, cuesta = groq_ritmo[modelo]
    gastado = max(0, gastado - limite * (time.time() - cuando) / 60)
    sobra = gastado + min(cuesta * 1.05, limite * 0.95) - limite * 0.97
    if sobra > 0:
        time.sleep(min(60, sobra / limite * 60 + 1))


def anotar_ritmo_groq(modelo, r):
    cuando, gastado, limite, cuesta = groq_ritmo.get(modelo, (time.time(), 0, LIMITE_GROQ, 0))
    gastado = max(0, gastado - limite * (time.time() - cuando) / 60)
    try:
        if r.status_code == 429:
            # "Limit 7000, Used 5659, Requested 3100": Groq mismo dice cuánto deja, cuánto va y cuánto cuesta el pedido
            dice = {k.lower(): float(v) for k, v in re.findall(r"(Limit|Used|Requested) (\d+)", r.text)}
            if "per minute" not in r.text or not dice.get("limit"):
                return
            limite, gastado, cuesta = dice["limit"], dice.get("used", gastado), max(cuesta, dice.get("requested", 0))
        else:
            uso = r.json().get("usage") or {}
            este = float(uso.get("prompt_tokens") or uso.get("total_tokens") or 3500)
            gastado, cuesta = gastado + este, max(cuesta, este)
        groq_ritmo[modelo] = (time.time(), gastado, limite, cuesta)
    except (ValueError, TypeError, AttributeError):
        pass


def preguntar_groq(contenido, vista=False):
    # Devuelve el JSON que responde Groq, o None si no se pudo
    if not GROQ:
        return None
    orden = orden_groq(MODELOS_GROQ_VISTA if vista else MODELOS_GROQ_TEXTO, vista)
    sin_pensar = vista
    for intento in range(5 if vista else 3):
        orden = [m for m in orden if m not in agotados]
        if not orden or not queda_tiempo():
            return None
        modelo = orden[0]
        # Groq cuenta también lo que uno reserva para la respuesta: se pide solo lo necesario
        cuerpo = {"model": modelo, "messages": [{"role": "user", "content": contenido}],
                  "temperature": 0.2, "max_tokens": 300 if vista else 4500}
        if sin_pensar and "qwen" in modelo:
            cuerpo["reasoning_effort"] = "none"
        elif "gpt-oss" in modelo:
            cuerpo["reasoning_effort"] = "low"
        try:
            esperar_turno_groq(modelo, vista)
            r = requests.post(URL_GROQ + "/chat/completions", headers={"Authorization": "Bearer " + GROQ},
                              json=cuerpo, timeout=90)
            if r.status_code == 200:
                if vista:
                    anotar_ritmo_groq(modelo, r)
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
            print(f"Groq ({modelo}) respondió", r.status_code, r.text[:330])
            if vista and r.status_code == 429:
                anotar_ritmo_groq(modelo, r)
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
CABECERA = {"User-Agent": "BuhoNoticias/2.0 (https://github.com/carlosrestrepo4318-ship-it/NOTICIERO-AUTOMATIZADO) requests"}
NEUTRAS_COLOMBIA = ["bogota", "colombia landscape", "medellin city", "cartagena colombia"]
PROHIBIDAS = ["anchor", "presenter", "newsreader", "news reader", "reporter", "journalist",
              "broadcaster", "broadcast", "announcer", "host", "avatar", "studio",
              "television", "tv news", "newsroom", "interview", "speaker", "spokesman",
              "spokeswoman", "talking", "toy", "toys", "lego", "foosball", "table soccer", "table football", "tabletop", "kicker table",
              "american football", "nfl", "super bowl", "us army", "u.s. army", "usa flag", "american flag", "nypd", "figurine", "figurines", "miniature", "action figure", "doll",
              "cartoon", "illustration", "clipart", "3d render", "videogame", "video game", "cosplay", "vlog", "vlogger", "webcam", "teleprompter"]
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
    try:
        return float(salida.stdout.strip())
    except ValueError:
        return 0.0  # hay videos que no dicen cuánto duran


def video_sirve(archivo):
    # Saca un cuadro de prueba: si no se puede, ese video está dañado y no se usa
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", archivo, "-frames:v", "1", "-f", "null", "-"],
                       capture_output=True, text=True, timeout=60)
    return r.returncode == 0 and not (r.stderr or "").strip().startswith("Output file is empty")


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


INSTRUCCIONES_DIVIDIR = """Eres el editor de imágenes de un noticiero colombiano. Abajo están los párrafos del guion,
cada uno con su número entre corchetes. Tu trabajo es decir qué se debe VER mientras se lee cada uno.
Piensa como director de fotografía y de edición: imágenes con acción y personas, variadas (una toma abierta del lugar,
luego los protagonistas, luego un detalle), que cambien al ritmo de lo que se cuenta.
Regla de oro: LO QUE SE NOMBRA, SE MUESTRA, en el momento en que se nombra, y del lugar del que se habla.
Devuelve solo un JSON: {"partes": [ ... ]}, con un objeto por cada párrafo, en el mismo orden, con estas claves:
"n": el número del párrafo.
"titulo": titular en español, corto y llamativo, de 4 a 9 palabras, que se entienda SOLO, sin oír la noticia: quién hizo o le pasó qué,
con nombre y cargo o equipo si hace falta. Mal: "Indiana Fernández se suma a Argentina". Bien: "Indiana Fernández, nueva
asistente de la selección argentina femenina". Con palabras propias, nunca igual al título del medio. Para el saludo y la
despedida, "NOTICIERO".
"seccion": una de estas: "saludo", "nacional", "internacional", "economia", "deportes_nacional", "deportes_internacional",
"salud", "ciencia", "tecnologia", "despedida".
"pais": el país donde ocurre la noticia, en inglés ("Colombia" para el saludo, la despedida y toda noticia nacional).
"miniatura": solo para el saludo: {"ver": frase corta en inglés de la foto más fuerte para la NOTICIA CENTRAL, la misma del gancho, con
personas o vehículos en acción y el país, como "colombian army soldiers with rifles in the jungle"; si la noticia es de una
persona conocida, que se le vea la cara y va su nombre en "archivo"; nunca fuego, humo ni
paisajes solos, "archivo": búsqueda en español para Wikimedia Commons con nombre propio, como "Ejército Nacional de Colombia
soldados", "stock": 2 palabras en inglés, "lugar": dónde pasó en máximo 3 palabras, como "SEGOVIA, ANTIOQUIA"}.
"gancho": para CADA noticia: piensa como director de noticias: frase COMPLETA de 3 a 7 palabras, con verbo, que se entienda sola y diga QUÉ pasó y A QUIÉN (el lugar va
aparte; mal: "CATHERINE POLLARD A LA SECRETARÍA"; bien: "UNA MUJER DIRIGIRÁ LA ONU"), para la miniatura, que
haga que la gente quiera abrir el video, que dé curiosidad y sea verdad, sin exagerar ("DRONES ATACAN A MILITARES", "TRES SOLDADOS HERIDOS").
"titulares": solo para el saludo, la lista de los titulares que anuncia, en orden, de máximo 8 palabras cada uno.
"personas": TODAS las personas que nombra el párrafo con nombre y apellido (o nombre artístico), en orden. Cada una es
{"nombre": tal como está escrito, "cargo": su cargo u oficio en máximo 6 palabras según el texto,
"pais": código de dos letras del país de donde es, solo si el texto dice de dónde es ("gy" si dice guyanesa), si no "",
"pista": 2 palabras en español para no confundirla con otra del mismo nombre, como "entrenador fútbol"}.
"protagonista": el animal, objeto, producto o cosa de la que trata la noticia, lo que el televidente espera ver SÍ O SÍ al leer el
titular; no una persona, ni un lugar, ni una institución. Mismo formato de una escena, más "tipo": "animal" u "objeto". Ejemplos: si
abaten a una osa polar, {"palabra": "osa", "ver": "polar bear with cub on snow", "archivo": "Ursus maritimus", "stock": "polar bear",
"tipo": "animal"} (la especie EXACTA y de esa región, con su nombre científico en "archivo": polar no es pardo); si regulan los microchips, {"palabra": "microchips", "ver": "close-up of a computer microchip on a circuit board",
"archivo": "microprocesador", "stock": "microchip", "tipo": "objeto"}. Si la noticia no trata de un animal ni de un objeto, {}.
"equipos": solo en deportes: la lista de TODOS los equipos o selecciones que nombra, tal como están escritos ("Chelsea", "Aston Villa"). Si no, [].
"empresas": en las que NO son de deportes: empresas, bancos y marcas que nombra, tal como están escritos ("CaixaBank", "Nvidia"), máximo 3. Si no, [].
"escenas": de 5 a 8 cosas que nombra el párrafo y se pueden mostrar, en el orden en que se dicen, SIN las personas de
la lista anterior: comunidades, grupos armados, ejército, instituciones, edificios, ciudades, carreteras, estadios,
equipos y sus hinchas, selecciones, empresas, industrias, productos, vehículos, objetos, temas. Cada una es
{"palabra": la palabra exacta del párrafo donde se nombra,
"ver": frase corta en inglés de lo que se ve, con el país o la región si es un lugar o gente,
"archivo": búsqueda de 2 a 4 palabras en español para Wikimedia Commons, con el NOMBRE PROPIO y el lugar si los hay,
"stock": búsqueda de 1 a 3 palabras en inglés para Pixabay}.
Ejemplos de escenas: {"palabra": "bus", "ver": "passengers inside a bus in Colombia", "archivo": "bus intermunicipal Colombia",
"stock": "bus passengers"}; {"palabra": "Farc", "ver": "guerrilla fighters in the colombian jungle", "archivo":
"guerrilleros FARC", "stock": "guerrilla soldiers"}; {"palabra": "resguardo", "ver": "indigenous people of Cauca Colombia",
"archivo": "indígenas nasa Cauca", "stock": "indigenous people"}; {"palabra": "carreteras", "ver": "mountain road in Cauca
Colombia", "archivo": "carretera Cauca Colombia", "stock": "mountain road"}; {"palabra": "Campín", "ver": "football stadium in
Bogota", "archivo": "Estadio El Campín", "stock": "soccer stadium"}; {"palabra": "hinchas", "ver": "fans of a colombian football
club", "archivo": "hinchas Independiente Santa Fe", "stock": "soccer fans"}; {"palabra": "inteligencia", "ver": "spy
surveillance room", "archivo": "agencia de inteligencia", "stock": "surveillance spy"}. Si el lugar es el Valle, muestra el
Valle; si es Alemania, Alemania. Nunca pidas presentadores, periodistas ni estudios de televisión.
Sé MUY estricto y concreto: equipos con su nombre ("Real Betis jugadores", "Boyacá Chicó"), el ejército de ESE país
("Ejército Nacional de Colombia soldados"), nunca algo genérico cuando el párrafo da un nombre. Si habla de fútbol,
en "stock" pon "soccer", nunca "football". Muestra también las ACCIONES: si habla de
un ataque o incursión aérea, aviones militares; de un dron, un dron; de una captura, policías con capturados.
SOLDADOS Y POLICÍAS NO SON LO MISMO: si el párrafo dice Ejército, soldados, tropas o militares, pide "colombian army soldiers in camouflage
uniform" (o del país que sea) y nunca policías; si dice Policía, pide policías y nunca soldados.
Los VEHÍCULOS tienen que ser exactamente del tipo y del país que se dice, y eso va escrito en "ver" y en "archivo": buque
mercante = "merchant cargo ship", buque de guerra = "navy warship", submarino, tren, avión comercial = "passenger airliner",
avión militar = "military fighter aircraft"; si es ruso, "russian military aircraft" y "Russian Air Force aircraft"; si es
estadounidense, "United States Air Force aircraft"; si es colombiano, "Fuerza Aérea Colombiana avión".
Los MISILES y DRONES también, con su país en "ver" y su nombre en "archivo": iraní = "Iran ballistic missile", "Shahed drone"; estadounidense =
"Tomahawk missile launch", "MQ-9 Reaper"; ruso = "Iskander missile". Todo REAL: nunca dibujos, juguetes, maquetas ni imágenes de computador.
Si habla de una guerra, muestra ESA guerra (Ucrania = "war in Ukraine damaged buildings", "archivo": "Russian invasion of Ukraine").
Muestra SIEMPRE lo que se nombra, sin cambiarlo por algo parecido: ganado = vacas ("cattle herd grazing", "archivo": "ganado vacuno"), enfermeras = enfermeras, hospital = hospital, bomberos = bomberos.
Si hay heridos o muertos, muestra la atención: ambulancia, hospital, helicóptero
de evacuación médica; nunca sangre, cuerpos, ni explosiones o fuego en lugar de las personas.
"banderas": TODOS los países que nombra el párrafo distintos de Colombia, máximo 4, en orden (si dice "China, Irán y
Corea del Norte", van los tres):
{"codigo": código de dos letras, "palabra": la palabra exacta donde se nombra}. Si no hay, [].
"lugar": si es un hecho que pasó en un sitio concreto, ese sitio para un mapa, del más pequeño al más grande, por ejemplo
"Silvia, Cauca, Colombia" o "San Salvador, El Salvador"; si no hay sitio claro o es solo un país, "".
Para el saludo y la despedida deja vacías las listas "personas", "escenas" y "banderas".

PÁRRAFOS:
"""


INSTRUCCIONES_TITULARES = """Eres el jefe de redacción de un noticiero colombiano. Revisa cada titular como si lo leyera
alguien que NO ha oído la noticia. Tiene que quedar claro QUIÉN es (cargo, equipo u oficio si no es famosísimo), QUÉ pasó y,
si importa, DÓNDE. Si alguien puede preguntar "¿quién?", "¿a qué?" o "¿dónde?", está mal y lo escribes de nuevo.
Mal: "Indiana Fernández se suma a Argentina" (¿a qué se suma?). Bien: "Indiana Fernández, nueva asistente de la selección
argentina femenina". Mal: "Ataque con drones y explosivos" (¿dónde, a quién?). Bien: "Drones atacan a militares en Segovia,
Antioquia". Y tiene que ser CORTO Y LLAMATIVO, de 4 a 9 palabras: quita todo lo que sobre y deja lo más fuerte. Así se recorta:
"Los disparos se desataron mientras las tropas adelantaban operaciones ofensivas de control territorial en ese resguardo
indígena" queda "Los disparos se desataron en resguardo indígena" (es SOLO un ejemplo de cómo recortar; nunca copies esa
frase). Llamativo no es exagerado: nada que la noticia no diga. Escribe con palabras propias: no puede quedar igual ni casi igual al TÍTULO DEL MEDIO. Usa solo
datos que estén en la NOTICIA. Si el titular ya está bien, repítelo igual.
Devuelve solo un JSON: {"titulares": [{"n": número, "titular": "..."}]}, con todos.

"""


# país: (como lo dice la voz, en inglés para la foto, fuerza aérea, marina, palabras que lo delatan en una foto)
PAISES_VEHICULO = {
    "colombia": (r"colombian[oa]s?|colombia", "colombian", "Fuerza Aérea Colombiana avión", "Armada Nacional Colombia buque", "colombia colombian colombiana"),
    "united states": (r"estadounidenses?|norteamerican[oa]s?|american[oa]s?|estados unidos|ee\.? ?uu", "american", "United States Air Force aircraft", "United States Navy ship", "usaf usa american uss"),
    "russia": (r"rus[oa]s?|rusia", "russian", "Russian Air Force aircraft", "Russian Navy ship", "russian russia soviet"),
    "china": (r"chin[oa]s?|china", "chinese", "Chinese Air Force aircraft", "Chinese Navy ship", "chinese china plaaf"),
    "iran": (r"iranies|irani|iran", "iranian", "Iranian Air Force aircraft", "Iranian Navy ship", "iranian iran iriaf"),
    "israel": (r"israelies|israeli|israel", "israeli", "Israeli Air Force aircraft", "Israeli Navy ship", "israeli israel iaf"),
    "ukraine": (r"ucranian[oa]s?|ucrania", "ukrainian", "Ukrainian Air Force aircraft", "Ukrainian Navy ship", "ukrainian ukraine"),
    "venezuela": (r"venezolan[oa]s?|venezuela", "venezuelan", "Aviación Militar Venezuela avión", "Armada Venezuela buque", "venezuelan venezuela venezolana"),
    "united kingdom": (r"britanic[oa]s?|reino unido", "british", "Royal Air Force aircraft", "Royal Navy ship", "british raf hms"),
    "france": (r"frances(?:a|es|as)?|francia", "french", "French Air Force aircraft", "French Navy ship", "french france"),
    "north korea": (r"norcorean[oa]s?|corea del norte", "north korean", "North Korea Air Force aircraft", "North Korea navy ship", "north dprk"),
    "japan": (r"japones(?:a|es|as)?|japon", "japanese", "Japan Air Self-Defense Force aircraft", "Japan Maritime Self-Defense Force ship", "japanese japan jasdf"),
    "india": (r"\bindia", "indian", "Indian Air Force aircraft", "Indian Navy ship", "indian"),
}
# nombre en la noticia -> (cómo se reconoce en la escena, qué es)
# Misiles y drones de cada país, con el nombre que tienen en el archivo de Wikimedia (fotos reales)
ARMAS = {"iran": ("Iran ballistic missile", "Shahed drone"), "russia": ("Russian missile launch Iskander", "Shahed drone Geran"),
         "united states": ("Tomahawk missile launch", "MQ-9 Reaper"), "ukraine": ("Ukrainian missile launch", "Ukrainian drone military"),
         "israel": ("Israeli missile launch", "Israeli unmanned aerial vehicle"), "north korea": ("North Korean missile", "North Korean drone"),
         "china": ("Chinese missile Dongfeng", "Chinese military drone Wing Loong"), "india": ("Indian missile launch Agni", "Indian military drone"),
         "france": ("French missile launch", "French military drone"), "united kingdom": ("Storm Shadow missile", "RAF Reaper drone"),
         "colombia": ("Fuerza Aérea Colombiana misil", "dron cuadricóptero")}
VEHICULOS = ((r"antimisiles?|antiaere[oa]s?|patriot|domo de hierro|defensas? aereas?", "air defense|patriot|anti-?aircraft|interceptor|iron dome", "antimisil"),
             (r"misil(?:es)?|proyectil(?:es)?", "missile", "misil"), (r"tanques? de guerra|tanques|blindados?", "tank|armored", "tanque"),
             (r"submarinos?", "submarine", "submarino"), (r"portaaviones", "aircraft carrier", "portaaviones"),
             (r"barcos?|buques?|navios?|fragatas?|destructor(?:es)?|cargueros?|petroleros?|embarcacion(?:es)?",
              "ship|vessel|boat|frigate|tanker|destroyer|carrier", "barco"),
             (r"lanchas?", "boat|speedboat", "lancha"), (r"tren(?:es)?|locomotoras?|ferrocarril(?:es)?", "train|locomotive", "tren"),
             (r"helicopteros?", "helicopter", "helicoptero"), (r"dron(?:es)?", "drone|uav", "dron"),
             (r"avion(?:es)?|aeronaves?|cazas|cazabombarderos?|bombarderos?", "aircraft|airplane|plane|jet|bomber|fighter|airliner", "avion"),
             (r"(?:ataques?|incursion(?:es)?|irrupcion|ofensivas?|operacion(?:es)?) aere[oa]s?|bombardeos?|bombarde\w+",
              "aircraft|airplane|plane|jet|bomber|fighter|helicopter|drone", "avion"))
MILITAR = (r"militar|guerra|armada|marina|naval|fragata|destructor|caza|bombard|ejercito|fuerza aerea|misil|ataque|ataco|incursion"
           r"|irrupcion|ofensiva|explosiv|portaaviones|submarino")
CIVIL = r"mercante|carguero|carga|petrolero|contenedor|comercial|pasajero|crucero|turist|pesquer|aerolinea|vuelo comercial"


def que_vehiculo(frase, pais):
    # De una frase como "dos buques mercantes chinos" saca (país, "civil" o "militar", tipo de barco)
    de = next((n for n, (dicho, *_) in PAISES_VEHICULO.items() if re.search(r"\b(?:" + dicho + r")\b", frase)), "")
    clase = "civil" if re.search(CIVIL, frase) else "militar" if re.search(MILITAR, frase) else ""
    return de or (pais.lower() if pais.lower() in PAISES_VEHICULO else ""), clase


def escena_vehiculos(texto, escenas, pais):
    # Si se nombran barcos, trenes, aviones, submarinos o drones, tienen que verse, y del tipo y el país que se dice
    plano = sin_tildes(texto)
    nuevas, tipos = [], set()
    for nombre, visto, tipo in VEHICULOS:
        m = re.search(r"\b(?:" + nombre + r")\b", plano)
        if not m or tipo in tipos or (tipo == "barco" and "portaaviones" in tipos and "ship" in visto and m.group(0) == "portaaviones"):
            continue
        tipos.add(tipo)
        ya = next((e for e in escenas if re.search(r"\b(?:" + visto + r")s?\b", str(e["ver"]).lower())), None)
        if ya and tipo not in ("misil", "antimisil", "dron", "avion", "tanque"):
            continue
        # Lo que se dice junto al vehículo manda; si no hay nada, la frase entera
        cerca = plano[m.start():m.end() + 45].split(".")[0]
        frase = plano[plano.rfind(".", 0, m.start()) + 1:].split(".")[0]
        if tipo in ("misil", "dron"):
            # "misiles contra Ucrania": Ucrania es el blanco, no el dueño
            cerca = re.split(r"\b(?:contra|hacia|sobre|en|a|al|durante|desde)\b", cerca)[0]
        # "aviones rusos": manda lo de al lado. "Israel lanzó una ofensiva aérea": manda quien la hizo
        de = que_vehiculo(cerca if tipo != "avion" or nombre.startswith("avion") else "", "")[0]
        if not de:
            antes = plano[plano.rfind(".", 0, m.start()) + 1:m.start()]
            dichos = [(x.start(), n) for n, d in PAISES_VEHICULO.items() for x in [re.search(r"\b(?:" + d[0] + r")\b", antes)] if x]
            de = min(dichos)[1] if dichos else que_vehiculo("", pais)[0]
        clase = "militar" if tipo in ("misil", "antimisil", "tanque") else que_vehiculo(cerca, pais)[1]
        if not clase:
            clase = que_vehiculo(frase, pais)[1]
        gentil, aerea, marina = PAISES_VEHICULO[de][1:4] if de else ("", "", "")
        if tipo == "misil":
            ver, archivo, stock = f"real {gentil} military missile being launched", ARMAS.get(de, ("ballistic missile launch military",))[0], "missile launch"
        elif tipo == "antimisil":
            quien = "united states" if "patriot" in m.group(0) else de
            ver, archivo, stock = "real anti-aircraft missile defense system battery", \
                {"israel": "Iron Dome launcher", "russia": "S-400 missile system"}.get(quien, "MIM-104 Patriot launcher"), "missile defense"
        elif tipo == "tanque":
            ver, archivo, stock = f"real {gentil} army battle tank", f"{gentil} army tank".strip(), "army tank"
        elif tipo == "tren":
            ver, archivo, stock = f"{gentil} train on the railway", f"tren {de or pais}", "train railway"
        elif tipo == "submarino":
            ver, archivo, stock = f"{gentil} navy submarine at sea", (marina.rsplit(" ", 1)[0] + " submarine" if de else "navy submarine"), "submarine"
        elif tipo == "portaaviones":
            ver, archivo, stock = f"{gentil} aircraft carrier at sea", f"{gentil} aircraft carrier".strip(), "aircraft carrier"
        elif tipo in ("barco", "lancha"):
            if clase == "militar" and tipo == "barco":
                ver, archivo, stock = f"{gentil} navy warship at sea", marina or "navy warship", "warship"
            elif tipo == "lancha":
                ver, archivo, stock = f"{gentil} speedboat on the water", f"lancha {de or pais}", "speedboat"
            elif "petroler" in cerca:
                ver, archivo, stock = "oil tanker ship at sea", "oil tanker ship", "oil tanker"
            elif "crucero" in cerca:
                ver, archivo, stock = "cruise ship at sea", "cruise ship", "cruise ship"
            elif "pesquer" in cerca:
                ver, archivo, stock = "fishing boat at sea", "barco pesquero", "fishing boat"
            else:
                ver, archivo, stock = "merchant cargo ship at sea", "buque mercante", "cargo ship"
        elif tipo == "dron":
            ver, archivo, stock = (f"{gentil} military drone aircraft", ARMAS.get(de, ("", "military unmanned aerial vehicle"))[1], "military drone") \
                if clase == "militar" and de != "colombia" else \
                ("quadcopter drone flying", "dron cuadricóptero", "drone flying")
        elif tipo == "helicoptero":
            ver, archivo, stock = (f"{gentil} military helicopter flying",
                                   (aerea.replace("aircraft", "helicopter").replace("avión", "helicóptero") or "military helicopter"),
                                   "military helicopter") if clase == "militar" else ("helicopter flying", f"helicóptero {de or pais}", "helicopter")
        elif clase == "militar":
            ver, archivo, stock = f"{gentil} military fighter aircraft flying", aerea or "military aircraft", "fighter jet"
        else:
            ver, archivo, stock = "passenger airliner airplane", f"avión comercial {de or pais}", "passenger airplane"
        if ya:
            # La IA ya la había puesto: se deja, pero buscando la foto real y del país que se dice
            if clase == "militar" or tipo in ("misil", "antimisil", "tanque"):
                ya["archivo"], ya["stock"] = archivo, stock
            continue
        nuevas.append({"palabra": m.group(0).split()[-1], "ver": ver.strip(), "archivo": archivo, "stock": stock})
    # Van primero para que no se queden por fuera
    return (nuevas[:3] + escenas)[:8]


def vehiculo_ajeno(c, ver):
    # Verdadero si la foto dice ser de otro país, o de otro tipo, que el avión o barco del que se habla
    ver = ver.lower()
    if not re.search(r"\b(?:aircraft|airplane|plane|jet|fighter|bomber|warship|ship|submarine|helicopter|frigate|destroyer|tank)s?\b", ver):
        return False
    escrito = palabras_de(f"{c.get('tags', '')} {c['id']} {c.get('credito', '')}")
    junto = " ".join(escrito)
    militar = bool(re.search(r"military|navy|warship|fighter|bomber|frigate|destroyer|submarine|carrier", ver))
    if re.search(r"cargo|merchant|passenger|airliner|cruise|tanker|fishing", ver) and not militar and \
            re.search(r"\b(?:navy|warship|frigate|destroyer|air force|fighter|uss|hms)\b", junto):
        return True
    de = next((n for n, d in PAISES_VEHICULO.items() if re.search(r"\b" + d[1] + r"\b", ver)), "")
    if not (militar and de):
        return False
    propias = set(PAISES_VEHICULO[de][4].split())
    if propias & set(escrito):
        return False
    return any(set(d[4].split()) & set(escrito) for n, d in PAISES_VEHICULO.items() if n != de)


VEHICULO_CON_PAIS = r"\b(?:aircraft|airplane|plane|jet|fighter (?:jet|aircraft|plane)|bomber|warship|navy ship|submarine|helicopter|frigate|destroyer|(?<!water )tank|armored vehicle|patrol boat|ambulance)s?\b"


def vehiculo_sin_prueba(c, ver, parte):
    # Un helicóptero, un avión o un tanque solo sale si está escrito que es del país del que se habla. Sin prueba, no sale
    ver = ver.lower()
    if not re.search(VEHICULO_CON_PAIS, ver):
        return False
    de = next((n for n, d in PAISES_VEHICULO.items() if re.search(r"\b" + d[1] + r"\b", ver)), "")
    escrito = set(palabras_de(f"{c.get('tags', '')} {c['id']} {c.get('credito', '')}"))
    if de and de != "colombia":
        # Aviones y barcos de guerra de otro país: con su nombre escrito. Los de pasajeros o de carga no
        return bool(re.search(r"military|navy|warship|fighter|bomber|army|submarine|frigate|destroyer", ver)) and not (set(PAISES_VEHICULO[de][4].split()) & escrito)
    if es_colombia(parte["pais"]) or de == "colombia":
        propias = (SITIOS_COLOMBIA - {"armenia", "bolivar", "cordoba", "florencia", "segovia", "sucre", "caldas", "cesar", "cartagena"}) | {"avianca", "satena", "fac"}
        return not (propias & escrito)
    return False


# Por si la IA no dice cuál es el protagonista: lo que más sale en las noticias y se tiene que ver
PROTAGONISTAS = (
    (r"os[ao]s? polar(?:es)?", "polar bear on snow", "Ursus maritimus", "polar bear"),
    (r"os[ao]s? de anteojos", "spectacled bear in the andes", "Tremarctos ornatus", "bear"),
    (r"os[ao]s?", "bear in the wild", "oso pardo", "bear"), (r"ballenas?", "whale in the ocean", "ballena jorobada", "whale"),
    (r"delfin(?:es)?", "dolphin in the water", "delfín", "dolphin"), (r"tibur[oó]n(?:es)?", "shark underwater", "tiburón", "shark"),
    (r"elefantes?", "elephant in the wild", "elefante", "elephant"), (r"tigres?|tigresas?", "tiger in the wild", "Panthera tigris", "tiger"),
    (r"jaguar(?:es)?", "jaguar in the jungle", "Panthera onca", "jaguar"), (r"leon(?:es)?|leonas?", "lion in the wild", "Panthera leo", "lion"),
    (r"lobos?", "wolf in the wild", "Canis lupus", "wolf"), (r"perr[oa]s?", "dog outdoors", "perro", "dog"),
    (r"gat[oa]s?", "domestic cat", "gato doméstico", "cat"), (r"caballos?|yeguas?", "horse in a field", "caballo", "horse"),
    (r"hipop[oó]tamos?", "hippopotamus in a river", "hipopótamo", "hippo"), (r"ping[uü]inos?", "penguins on ice", "pingüino", "penguin"),
    (r"tortugas?", "sea turtle", "tortuga marina", "turtle"), (r"serpientes?|culebras?", "snake in the wild", "serpiente", "snake"),
    (r"(?:micro)?chips?|semiconductor(?:es)?|microprocesador(?:es)?", "close-up of a computer microchip on a circuit board", "microprocesador",
     "microchip"),
    (r"robots?", "real robot machine", "robot industrial", "robot"), (r"satelites?", "satellite in orbit", "satélite artificial", "satellite"))


def es_nombre_propio(palabra, titulo, p):
    # "Papa León XIV", "Nicolás León" o "alias Tigre" no son animales
    palabra = sin_tildes(palabra)
    if any(palabra in sin_tildes(str(x.get("nombre") or "")).split() for x in lista_de(p.get("personas"))):
        return True
    palabras = re.findall(r"\w+", titulo)
    for n, w in enumerate(palabras):
        if sin_tildes(w) == palabra and w[:1].isupper() and not titulo.isupper():
            if n > 0 or (len(palabras) > 1 and palabras[1][:1].isupper()):
                return True
    return False


def escena_protagonista(titulo, texto, p, escenas):
    # Devuelve las escenas con el protagonista de primero, y si está (un animal o un objeto se muestra aunque la foto no sea de ese país)
    prota = p.get("protagonista") if isinstance(p.get("protagonista"), dict) else {}
    if str(prota.get("tipo")).lower() == "animal" and es_nombre_propio(str(prota.get("palabra") or ""), titulo, p):
        prota = {}
    if not (prota.get("ver") and str(prota.get("tipo")).lower() in ("animal", "objeto")):
        prota = {}
        # En deportes no: Leones, Tigres, Jaguares o Tiburones son equipos
        for patron, ver, archivo, stock in (() if str(p.get("seccion")).startswith("deportes") else PROTAGONISTAS):
            # Solo si está en el titular: ahí es de lo que trata la noticia
            m = re.search(rf"\b(?:{patron})\b", sin_tildes(titulo))
            if m and es_nombre_propio(m.group(0).split()[0], titulo, p):
                continue
            dicha = m and next((w for w in texto.split() if re.fullmatch(patron.split(" polar")[0].split(" de ")[0],
                                                                         sin_tildes(w).strip('.,;:"()'))), None)
            if m:
                prota = {"palabra": (dicha or m.group(0).split()[0]).strip('.,;:"()'), "ver": ver, "archivo": archivo, "stock": stock}
                break
    if not prota:
        return escenas, False
    palabra = sin_tildes(str(prota.get("palabra") or ""))
    return ([prota] + [e for e in escenas if sin_tildes(str(e.get("palabra") or "")) != palabra])[:8], True


# Equipos: (cómo se dice en la noticia, cómo se busca en Wikimedia, lo que tiene que decir el nombre de la foto)
EQUIPOS = [(a, b, d) for a, b, d in (x.split("|") for x in """atletico nacional|Atlético Nacional|atletico nacional
millonarios|Millonarios Fútbol Club|millonarios
america de cali|América de Cali|america de cali
deportivo cali|Deportivo Cali|deportivo cali
independiente santa fe,santa fe|Independiente Santa Fe|independiente santa fe;santa fe fc;santa fe v;v santa fe
junior|Junior de Barranquilla|junior de barranquilla;atletico junior;junior fc
independiente medellin,dim|Deportivo Independiente Medellín|independiente medellin
once caldas|Once Caldas|once caldas
deportes tolima|Deportes Tolima|tolima
deportivo pereira|Deportivo Pereira|deportivo pereira
bucaramanga|Atlético Bucaramanga|atletico bucaramanga
deportivo pasto|Deportivo Pasto|deportivo pasto
real madrid|Real Madrid CF|real madrid
barcelona,barca,azulgrana|FC Barcelona|fc barcelona;barcelona fc;barca
atletico de madrid|Atlético de Madrid|atletico de madrid;atletico madrid
athletic|Athletic Bilbao|athletic
betis|Real Betis|betis
sevilla|Sevilla FC|sevilla fc
valencia|Valencia CF|valencia cf
chelsea|Chelsea F.C.|chelsea
aston villa|Aston Villa F.C.|aston villa
manchester city|Manchester City F.C.|manchester city;man city
manchester united|Manchester United F.C.|manchester united;man united
liverpool|Liverpool F.C.|liverpool fc;liverpool f c;liverpool v;v liverpool;vs liverpool
arsenal|Arsenal F.C.|arsenal
tottenham|Tottenham Hotspur F.C.|tottenham
newcastle|Newcastle United F.C.|newcastle united
bayern|FC Bayern München|bayern munchen;bayern munich;fc bayern
borussia dortmund|Borussia Dortmund|dortmund
bayer leverkusen|Bayer 04 Leverkusen|leverkusen
juventus|Juventus F.C.|juventus
inter de milan,inter milan|Inter Milan|inter milan;fc inter;internazionale
milan|AC Milan|ac milan
napoli,napoles|SSC Napoli|napoli
roma|AS Roma|as roma
paris saint germain,psg|Paris Saint-Germain F.C.|paris saint germain;psg
benfica|S.L. Benfica|benfica
porto|FC Porto|fc porto
ajax|AFC Ajax|ajax
boca juniors|Boca Juniors|boca juniors
river plate|River Plate|river plate
racing|Racing Club de Avellaneda|racing club
independiente|Club Atlético Independiente|atletico independiente
flamengo|CR Flamengo|flamengo
palmeiras|SE Palmeiras|palmeiras
corinthians|Corinthians|corinthians
inter miami|Inter Miami CF|inter miami
galatasaray|Galatasaray S.K.|galatasaray
liga premier,premier league|Premier League football|premier league
laliga,liga espanola,liga de espana|La Liga football|la liga;laliga
champions league,liga de campeones|UEFA Champions League|champions league
copa libertadores,libertadores|Copa Libertadores|libertadores
copa sudamericana,sudamericana|Copa Sudamericana|sudamericana
liga betplay,liga colombiana,futbol colombiano|Categoría Primera A fútbol|betplay;primera a;liga aguila;liga postobon
serie a|Serie A football|serie a
bundesliga|Bundesliga football|bundesliga
mundial,copa del mundo|FIFA World Cup|world cup
union de santa fe|Club Atlético Unión|union de santa fe;atletico union
union magdalena|Unión Magdalena|union magdalena
boyaca chico|Boyacá Chicó|boyaca chico
aguilas doradas|Águilas Doradas|aguilas doradas
cucuta deportivo|Cúcuta Deportivo|cucuta deportivo
envigado|Envigado FC|envigado fc;envigado futbol
santos laguna|Santos Laguna|santos laguna
santos|Santos FC|santos fc;santos futebol clube;santos v;v santos;santos x;x santos
sao paulo|São Paulo FC|sao paulo fc;sao paulo futebol clube
fluminense|Fluminense FC|fluminense
botafogo|Botafogo FR|botafogo
cruzeiro|Cruzeiro EC|cruzeiro
gremio|Grêmio FBPA|gremio
atletico mineiro|Atlético Mineiro|atletico mineiro
godoy cruz|Godoy Cruz|godoy cruz
estudiantes de la plata|Estudiantes de La Plata|estudiantes de la plata
san lorenzo|San Lorenzo de Almagro|san lorenzo
colo colo|Colo-Colo|colo colo
penarol|Peñarol|penarol
sporting de lisboa,sporting de portugal,sporting cp|Sporting CP|sporting cp;sporting clube de portugal;sporting lisbon
villarreal|Villarreal CF|villarreal
real sociedad|Real Sociedad|real sociedad
girona|Girona FC|girona fc
getafe|Getafe CF|getafe
udinese|Udinese Calcio|udinese
lazio|SS Lazio|ss lazio
atalanta|Atalanta BC|atalanta bc;atalanta bergamo
fiorentina|ACF Fiorentina|fiorentina
marsella|Olympique de Marseille|olympique de marseille;olympique marseille
nottingham forest|Nottingham Forest|nottingham forest
brighton|Brighton & Hove Albion|brighton hove;brighton and hove;brighton v;v brighton
everton|Everton FC|everton
al nassr|Al-Nassr|al nassr
al hilal|Al-Hilal|al hilal""".split("\n"))]
SELECCIONES = {"colombia": "Colombia", "argentina": "Argentina", "brasil": "Brazil", "espana": "Spain", "francia": "France", "inglaterra": "England",
               "alemania": "Germany", "italia": "Italy", "portugal": "Portugal", "uruguay": "Uruguay", "ecuador": "Ecuador", "peru": "Peru",
               "chile": "Chile", "paraguay": "Paraguay", "bolivia": "Bolivia", "venezuela": "Venezuela", "mexico": "Mexico", "marruecos": "Morocco",
               "paises bajos": "Netherlands", "belgica": "Belgium", "croacia": "Croatia", "japon": "Japan", "estados unidos": "United States"}
LIGAS = {"Premier League football", "La Liga football", "UEFA Champions League", "Copa Libertadores", "Copa Sudamericana", "Categoría Primera A fútbol",
         "Serie A football", "Bundesliga football", "FIFA World Cup"}
# Estos no son equipos aunque salgan en una noticia de deportes
NO_SON_EQUIPOS = {"fifa", "uefa", "conmebol", "concacaf", "dimayor", "conmebol fifa", "google", "vodafone", "nike", "adidas", "puma", "netflix", "espn", "win sports",
                  "comite olimpico internacional", "federacion colombiana de futbol", "ministerio del deporte", "liga", "copa", "club", "seleccion"}
# Si de un equipo casi no hay fotos libres, por lo menos se ve su estadio de verdad
ESTADIOS = {"Atlético Nacional": "Estadio Atanasio Girardot", "Deportivo Independiente Medellín": "Estadio Atanasio Girardot", "Millonarios Fútbol Club": "Estadio El Campín",
            "Independiente Santa Fe": "Estadio El Campín", "América de Cali": "Estadio Pascual Guerrero", "Deportivo Cali": "Estadio Deportivo Cali",
            "Junior de Barranquilla": "Estadio Metropolitano Roberto Meléndez", "Once Caldas": "Estadio Palogrande", "Deportes Tolima": "Estadio Manuel Murillo Toro",
            "Deportivo Pereira": "Estadio Hernán Ramírez Villegas", "Atlético Bucaramanga": "Estadio Alfonso López Bucaramanga", "Deportivo Pasto": "Estadio Departamental Libertad",
            "Unión Magdalena": "Estadio Sierra Nevada Santa Marta", "Boyacá Chicó": "Estadio La Independencia Tunja", "Cúcuta Deportivo": "Estadio General Santander",
            "Santos FC": "Vila Belmiro", "SE Palmeiras": "Allianz Parque", "CR Flamengo": "Maracanã", "Fluminense FC": "Maracanã", "Corinthians": "Neo Química Arena",
            "Boca Juniors": "La Bombonera", "River Plate": "Estadio Monumental Buenos Aires", "Manchester City F.C.": "Etihad Stadium Manchester",
            "Manchester United F.C.": "Old Trafford", "Newcastle United F.C.": "St James' Park Newcastle", "Liverpool F.C.": "Anfield", "Chelsea F.C.": "Stamford Bridge stadium",
            "Tottenham Hotspur F.C.": "Tottenham Hotspur Stadium", "Aston Villa F.C.": "Villa Park", "Nottingham Forest": "City Ground Nottingham",
            "Sporting CP": "Estádio José Alvalade", "Getafe CF": "Coliseum Alfonso Pérez", "Udinese Calcio": "Stadio Friuli", "Santos Laguna": "Estadio Corona Torreón",
            "Godoy Cruz": "Estadio Malvinas Argentinas"}
# Si el nombre del equipo es una sola palabra ("Chelsea", "Valencia"), la foto tiene que decir además que es de fútbol
DE_FUTBOL = (r"\b(?:fc|cf|sc|ac|f c|football|futbol|soccer|vs?|versus|match|game|players?|jugador\w*|training|entrenamiento|fans?|supporters?|hinchas?|hinchada|"
             r"stadium|estadio|league|liga|cup|copa|partido|squad|team|equipo|lineup|goal|gol|striker|midfielder|defender|goalkeeper)\b")


def empresas_de(texto, p):
    # Bancos, empresas y marcas de los que habla: se tiene que ver su sede, su oficina o su producto
    limpio, lista = " ".join(palabras_de(texto)), []
    for e in lista_de(p.get("empresas"), str)[:3]:
        nombre = " ".join(palabras_de(e))
        if len(nombre) > 2 and nombre in limpio:
            lista.append({"dicho": nombre, "buscar": e.strip(), "prueba": nombre, "otro": "building, office or product", "empresa": True})
    return lista


def es_del_equipo(titulo, equipo):
    if equipo.get("empresa"):
        return bool(re.search(rf"\b{re.escape(equipo['dicho'])}\b", titulo))
    if equipo.get("otro"):
        return equipo["dicho"] in titulo and bool(re.search(r"\b(?:f1|formula|grand prix|gp|race|racing|team|equipo|20\d\d|tour|cycling|ciclismo|nba|game|match|v|vs)\b", titulo))
    titulo = titulo.replace("dos santos", " ")      # un apellido, no el Santos
    return any(x in titulo and (" " in x or re.search(DE_FUTBOL, titulo.replace(x, " "))) for x in equipo["prueba"].split(";"))


OTRA_CATEGORIA = r"\b(?:women|womens|woman|uwcl|wsl|nwsl|eds|femenin[oa]|feminin[oa]?|ladies|frauen|girls|u ?\d\d|sub ?\d\d|under|youth|academy|juvenil|reserves|castilla|b team|futsal|basket\w*|baloncesto|logo|escudo|crest|badge|kit|map)\b"


def de_otro_club(titulo, equipo):
    # El nombre del archivo habla de un partido o de un club, y no es el de la noticia
    if any(x in titulo for x in equipo["prueba"].split(";")) or equipo["dicho"].split()[0] in titulo.split():
        return False
    return bool(re.search(r"\b(?:vs?|versus|x|fc|cf|sc)\b", titulo)) or \
        any(len(x) > 6 and x in titulo for _, _, prueba in EQUIPOS for x in prueba.split(";"))


# Fotos que dicen el nombre del equipo pero no son del equipo jugando ni entrenando
NO_ES_EL_EQUIPO = r"\b(?:after party|party|museum|museo|statue|estatua|store|shop|tienda|mit|office|ticket|boleta|bus|transport|bandera|flag|camisetas?|iglesia|church|dressing room|tunnel|vacio|empty|contra|historia|de paraguay|de montevideo|uru|uruguay)\b"


def equipos_de(texto, p):
    # Los equipos y selecciones que nombra una noticia de deportes, en orden
    # Apellidos y ciudades que suenan a equipo: "Vinícius Júnior", "Rafael Santos Borré", "Everton Ribeiro", "Porto Alegre", "fichajes millonarios"
    propio = re.sub(r"\b(?:Vin[ií]cius|Neymar|Sampaio|Roberto|Carlos) J[uú]nior\b|\b[A-ZÁÉÍÓÚ][a-záéíóú]+ Santos\b(?! (?:FC|Laguna))|\bSantos (?!FC|Laguna)[A-ZÁÉÍÓÚ][a-záéíóú]+|"
                    r"\bde los Santos\b|\bEverton [A-ZÁÉÍÓÚ][a-záéíóú]+|\bPorto Alegre\b|\bmillonari[oa]s?\b|\bColón de Santa Fe\b|\bprovincia de Santa Fe\b", " ", texto)
    # "El América" a secas es el de Cali (si no hablan del de México), y "el Manchester" a secas es el United (si no vienen hablando del City).
    # Sin artículo ("Manchester perdió") solo cuenta si la IA dijo que es un equipo: "en Manchester" es la ciudad
    dichos_ia = {" ".join(palabras_de(e)) for e in lista_de(p.get("equipos"), str)}
    original = " ".join(palabras_de(propio))
    cual_manchester = "City" if "manchester city" in original and "manchester united" not in original else "United"
    sueltos = [("manchester", "M[aá]nchester", "(?! City| United)", "Manchester " + cual_manchester)]
    if not re.search(r"america de mexico|club america|liga mx|aguilas del america", original):
        sueltos.append(("america", "Am[eé]rica", "(?! de Cali| Latina| del (?:Sur|Norte)| Central)", "América de Cali"))
    for corto, escrito, sin, completo in sueltos:
        propio = re.sub(rf"\b([Ee]l|[Aa]l|[Dd]el) {escrito}\b{sin}", rf"\1 {completo}", propio)
        if corto in dichos_ia:
            propio = re.sub(rf"(?<!Copa )(?<!\ben )(?<!\bEn )(?<!\bde ){escrito}\b{sin}", completo, propio)
    limpio = " ".join(palabras_de(propio))
    vistos, lista = [], []

    def agregar(donde, dicho, buscar, prueba):
        if buscar.lower() not in vistos and len(lista) < 5:
            vistos.append(buscar.lower())
            lista.append((donde, {"dicho": dicho, "buscar": buscar, "prueba": prueba}))
    for dichos, buscar, prueba in EQUIPOS:
        for dicho in dichos.split(","):
            m = re.search(rf"\b{dicho}\b", limpio)
            # "Milan" dentro de "Inter de Milán", o "Independiente" dentro de "Independiente Medellín", no cuentan aparte
            if m and not any(re.search(rf"\b{o}\b", limpio) and dicho in o and dicho != o for d, _, _ in EQUIPOS for o in d.split(",")):
                agregar(m.start(), dicho, buscar, prueba)
                break
    for m in re.finditer(r"\bseleccion(?: \w+)? (?:de |del )?(" + "|".join(SELECCIONES) + r")\b", limpio):
        agregar(m.start(), m.group(1), SELECCIONES[m.group(1)] + " national football team",
                f"{SELECCIONES[m.group(1)].lower()} national;seleccion {m.group(1)};seleccion de {m.group(1)};{SELECCIONES[m.group(1)].lower()} v;v {SELECCIONES[m.group(1)].lower()}")
    # Los que no están en la lista: los que dijo la IA
    for e in lista_de(p.get("equipos"), str)[:4]:
        nombre = " ".join(palabras_de(e))
        if len(nombre) > 3 and nombre in limpio and nombre not in NO_SON_EQUIPOS and not any(nombre in x["dicho"] or x["dicho"] in nombre for _, x in lista):
            f1 = re.search(r"formula (?:uno|1|one)|\bf1\b|gran premio|escuderia", limpio)
            antes = len(lista)
            agregar(limpio.index(nombre), nombre, e + " Formula One" if f1 else e, nombre)
            if len(lista) > antes and not re.search(r"futbol|gol(?:es)?\b|liga|delantero|copa", limpio):
                lista[-1][1]["otro"] = "racing car on the track" if f1 else "team or athletes competing"
    # Se busca con el nombre completo, pero sale cuando se dice como lo dijo la noticia ("el América")
    for _, x in lista:
        if x["dicho"] not in original and x["dicho"].split()[0] in ("america", "manchester"):
            x["dicho"] = x["dicho"].split()[0]
    # Los equipos primero y la liga o el torneo después
    return [x for _, x in sorted(lista, key=lambda y: (y[1]["buscar"] in LIGAS, y[0]))]


def fotos_de_equipo(equipo, vistos, texto):
    # Fotos y videos reales del equipo, recientes: en partido o entrenando. Se sabe que son de ese equipo por el nombre del archivo o
    # porque están guardadas en la categoría del equipo en Wikimedia
    lista, este = [], datetime.datetime.now().year
    mujeres = re.search(r"femenin|mujeres", sin_tildes(texto))
    otra = OTRA_CATEGORIA.replace("|basket\\w*|baloncesto", "") if re.search(r"baloncesto|\bnba\b", sin_tildes(texto)) else OTRA_CATEGORIA

    def agregar(opciones, probado=False, antiguedad=9):
        for c in opciones:
            escrito = str(c["id"]).split(":", 1)[-1] if not str(c["id"]).startswith("openverse:") else c.get("credito", "").split(" - ")[0]
            nombre = " ".join(palabras_de(escrito))
            clave = (c["tipo"], c["id"])
            if clave in vistos or clave in usados or not (probado or es_del_equipo(nombre, equipo)):
                continue
            anios = [int(x) for x in re.findall(r"(?<!\d)(19\d\d|20\d\d)", escrito + " " + str(c.get("fecha") or ""))]
            anios = [x for x in anios if x <= este]
            del_nombre = [int(x) for x in re.findall(r"(?<!\d)(1[89]\d\d|20\d\d)(?!\d)", escrito) if int(x) <= este]
            if del_nombre and max(del_nombre) < este - antiguedad:
                continue      # "Santos FC 1912" es de 1912 aunque la hayan subido ayer
            if (anios and max(anios) < este - antiguedad) or (not mujeres and re.search(otra, nombre)) or re.search(NO_ES_EL_EQUIPO, nombre) or \
                    (re.search(r"\bcropped\b", nombre) and re.search(r"\b(?:vs?|versus|\d x \d)\b", nombre)):
                continue      # de un partido recortado no se sabe si quedó el rival (por el Santos salió uno del Corinthians)
            vistos.add(clave)
            lista.append((-(max(anios) if anios else este - 8), len(lista), {**c, "local": True}))

    buscar = equipo["buscar"]
    if equipo.get("empresa"):
        for termino in (f"{buscar} headquarters", f"{buscar} building office", f"{buscar} {este - 1}", f'intitle:"{buscar}"'):
            agregar(candidatos_wiki_tema(termino))
    else:
        # Con comillas y solo en el título: así no se pierden por palabras como "F.C.", que casi ningún archivo trae
        nombres = list(dict.fromkeys([x for x in equipo["prueba"].split(";") if len(x) > 4 and not re.search(r"^v |^x | [vx]$", x)][:2] + [buscar]))
        for nombre in nombres:
            agregar(candidatos_wiki_tema(f'intitle:"{nombre}"', nuevas=True))
        # Solo la carpeta del equipo y no las de adentro: ahí están sus exjugadores con el uniforme de otros clubes (salió el Zenit por el América)
        carpeta = candidatos_wiki_tema(f'incategory:"{buscar}"', nuevas=True)
        agregar([c for c in carpeta if not de_otro_club(" ".join(palabras_de(str(c["id"]).split(":", 1)[-1])), equipo)], probado=True)
        for termino in (f"{buscar} {este}", f"{buscar} {este - 1}", f"{buscar} players match", f"{buscar} fans supporters", f"hinchas {buscar}"):
            if len(lista) >= 14:
                break
            agregar(candidatos_wiki_tema(termino))
        for termino in (f"{nombres[0]} training", f"{nombres[0]} match"):
            agregar(candidatos_wiki_video(termino))
        if len(lista) < 4:
            agregar(candidatos_openverse(f"{buscar} futbol" if " " not in buscar else buscar))
        if len(lista) < 3:
            # De los clubes con pocas fotos libres sirven unas un poco más viejas
            for nombre in nombres:
                agregar(candidatos_wiki_tema(f'intitle:"{nombre}"', nuevas=True), antiguedad=15)
        if len(lista) < 3 and ESTADIOS.get(buscar):
            antes = len(lista)
            agregar(candidatos_wiki_tema(ESTADIOS[buscar], nuevas=False)[:6], probado=True, antiguedad=15)
            lista[antes:] = [(0, n, {**c, "estadio": True}) for _, n, c in lista[antes:antes + 3]]     # de últimas
            print(f"   {buscar}: casi no hay fotos libres, agrego {len(lista) - antes} de su estadio")
    lista = [c for _, _, c in sorted(lista, key=lambda x: x[:2])]
    # Primero los jugadores, y dos de la hinchada
    hinchas = [c for c in lista if re.search(r"\b(?:fans?|supporters?|hinchas?|hinchada|aficion\w*|torcida|tifo|ultras|barra|crowd)\b", " ".join(palabras_de(str(c["id"]))))]
    return [c for c in lista if c not in hinchas][:6] + hinchas[:2]


def foto_de_jugador(nombre, equipos):
    # Un jugador al que se nombra con una sola palabra ("Alysson"), o que no salió con su nombre solo: se busca con su equipo
    claves = [w for w in palabras_de(nombre) if len(w) > 2]
    for equipo in equipos:
        for c in candidatos_wiki(f"{nombre} {equipo['buscar']}"):
            titulo = " ".join(palabras_de(str(c["id"]).split(":", 1)[-1]))
            completo = all(re.search(rf"\b{w}\b", titulo) for w in claves)
            if completo and any(x in titulo for x in equipo["prueba"].split(";")) and "football" not in equipo["buscar"] and not re.search(OTRA_CATEGORIA, titulo):
                return [{**c, "persona": nombre}]
    return []


COHETES = ((r"starship|super heavy", "SpaceX Starship rocket", "SpaceX Starship"), (r"falcon", "SpaceX Falcon 9 rocket", "SpaceX Falcon 9"),
           (r"spacex", "SpaceX rocket launch", "SpaceX launch"), (r"artemis|\borion\b", "NASA SLS Artemis moon rocket", "Artemis Space Launch System"),
           (r"blue origin|new glenn", "Blue Origin New Glenn rocket", "Blue Origin New Glenn"), (r"soyuz", "Soyuz rocket", "Soyuz rocket launch"),
           (r"ariane", "Ariane 6 rocket", "Ariane 6 launch"), (r"larga marcha|long march", "Chinese Long March rocket", "Long March rocket launch"))
TRANSBORDADOR = r"shuttle|transbordador|\bsts ?\d|\borbiter\b|discovery|atlantis|endeavour|challenger|columbia|enterprise"


def escena_cohete(texto, escenas):
    # El cohete del que se habla, con su nombre: así no sale otro
    limpio = sin_tildes(texto)
    m = next(((re.search(r, limpio), ver, archivo) for r, ver, archivo in COHETES if re.search(r, limpio)), None)
    if not m or not re.search(r"cohete|lanz|propulsor|despeg|orbita|nave|mision|captur", limpio):
        return escenas
    otras = []
    for e in escenas:
        if re.search(r"rocket|booster|spacecraft|launch|shuttle", str(e["ver"]).lower()):
            e = {**e, "archivo": m[2], "ver": e["ver"] if m[2].split()[-1].lower() in str(e["ver"]).lower() else m[1]}
        otras.append(e)
    dicha = texto[m[0].start():m[0].end()] if len(limpio) == len(texto) else m[0].group(0)
    return ([{"palabra": dicha.split()[0], "ver": m[1] + " launching or landing", "archivo": m[2], "stock": m[2]}] + otras)[:8]


def cohete_ajeno(c, ver, texto):
    # El transbordador en una noticia de otro cohete, o una foto de banco que no dice cuál cohete es
    if not re.search(r"rocket|booster|launch|spacecraft", ver.lower()) or re.search(r"missile", ver.lower()):
        return False
    limpio, escrito = sin_tildes(texto), " ".join(palabras_de(f"{c.get('tags', '')} {c['id']} {c.get('credito', '')}"))
    if re.search(TRANSBORDADOR, escrito) and not re.search(r"transbordador", limpio):
        return True
    nombrado = [r for r, _, _ in COHETES if re.search(r, limpio)][:1]     # el más preciso: si dice Starship, no sirve un Falcon
    return bool(nombrado) and not any(re.search(r, escrito) for r in nombrado)


def lista_de(valor, tipo=dict):
    return [v for v in valor if isinstance(v, tipo)] if isinstance(valor, list) else []


def armar_parte(texto, p, es_primera, es_ultima):
    pais = str(p.get("pais") or "Colombia")
    escenas = [e for e in lista_de(p.get("escenas")) if e.get("ver")][:8]
    escenas = escena_vehiculos(texto, escenas, pais)
    if es_colombia(pais) or "colombia" in sin_tildes(texto):
        escenas = escenas_de_grupos(texto, escenas)
    escenas, protagonista = escena_protagonista(str(p.get("titulo") or ""), texto, p, escenas)
    if not str(p.get("seccion")).startswith("deportes"):
        escenas = escena_cohete(texto, escenas)
    equipos = equipos_de(texto, p) if str(p.get("seccion")).startswith("deportes") else []
    empresas = [] if str(p.get("seccion")).startswith("deportes") else empresas_de(texto, p)
    if empresas:
        escenas = ([{"palabra": e["dicho"], "ver": f"{e['buscar']} {e['otro']}", "archivo": e["buscar"], "stock": e["buscar"]} for e in empresas]
                   + [x for x in escenas if not any(e["dicho"] == " ".join(palabras_de(str(x.get("palabra")))) for e in empresas)])[:8]
    if equipos:
        # En deportes tienen que verse los equipos de los que se habla
        escenas = [{"palabra": e["dicho"], "ver": f"{e['buscar']} {e.get('otro') or 'football players wearing the team uniform in a match or training'}", "archivo": e["buscar"], "stock": "soccer match"}
                   for e in equipos] + [x for x in escenas if not any(e["dicho"] in sin_tildes(str(x.get("palabra"))) for e in equipos)]
        escenas, protagonista = escenas[:8], False
    personas = [x for x in lista_de(p.get("personas")) if x.get("nombre")][:6]
    seccion = str(p.get("seccion") or ("saludo" if es_primera else "despedida" if es_ultima else ""))
    return {"titulo": str(p.get("titulo") or "NOTICIERO"), "texto": texto, "pais": pais, "seccion": seccion,
            "gancho": str(p.get("gancho") or ""),
            "miniatura": p.get("miniatura") if isinstance(p.get("miniatura"), dict) else {},
            "titulares": [str(t) for t in lista_de(p.get("titulares"), str)][:5],
            "personajes": [str(x["nombre"]) for x in personas],
            "cargos": {str(x["nombre"]): str(x.get("cargo") or "") for x in personas},
            "paises": {str(x["nombre"]): str(x.get("pais") or "").lower() for x in personas},
            "pistas": {str(x["nombre"]): str(x.get("pista") or "") for x in personas},
            "equipos": equipos or empresas, "protagonista": protagonista, "escenas": [str(e["ver"]) for e in escenas],
            "palabras": [str(e.get("palabra") or "") for e in escenas],
            "archivo": [str(e.get("archivo") or "") for e in escenas], "grupos": {n: e["grupo"] for n, e in enumerate(escenas) if e.get("grupo")},
            "busquedas": [str(e.get("stock") or e["ver"]) for e in escenas] or ["colombia"],
            "banderas": [b for b in lista_de(p.get("banderas")) if re.fullmatch(r"[A-Za-z]{2}", str(b.get("codigo")))][:4],
            "lugar": str(p.get("lugar") or ""), "neutras": neutras_del_pais(pais)}


def dividir_guion(guion):
    parrafos = [p.strip() for p in guion.split("\n") if p.strip()]
    # El saludo puede venir en varias líneas (los titulares aparte): se juntan
    while len(parrafos) > 3 and len(parrafos[1]) < 160 and "noticias más importantes" not in parrafos[0]:
        parrafos[0] += " " + parrafos.pop(1)
    numerados = [f"[{n}] {p}" for n, p in enumerate(parrafos, 1)]
    datos = {}

    def anotar(respuesta):
        lista = respuesta.get("partes") if isinstance(respuesta, dict) else respuesta
        for p in lista_de(lista):
            if str(p.get("n")).isdigit() and 1 <= int(p["n"]) <= len(parrafos):
                datos.setdefault(int(p["n"]), p)

    anotar(preguntar_gemini([{"text": INSTRUCCIONES_DIVIDIR + "\n\n".join(numerados)}], vueltas=3) or {})
    faltan = [n for n in range(1, len(parrafos) + 1) if n not in datos]
    if faltan and GROQ:
        print("Le pido a Groq lo que falta del guion:", faltan)
        # De a 2 párrafos, porque Groq aguanta poco por minuto
        for k in range(0, len(faltan), 2):
            grupo = [numerados[n - 1] for n in faltan[k:k + 2]]
            anotar(preguntar_groq(INSTRUCCIONES_DIVIDIR + "\n\n".join(grupo)) or {})
    print(f"Guion dividido en {len(parrafos)} partes; {len(datos)} con imágenes escogidas por la IA")
    partes = []
    for n, texto in enumerate(parrafos, 1):
        p = datos.get(n) or {"titulo": " ".join(texto.split()[:7]) if 1 < n < len(parrafos) else "NOTICIERO"}
        partes.append(armar_parte(texto, p, n == 1, n == len(parrafos)))
    corregir_titulares(partes)
    for n, p in enumerate(partes):
        m = re.match(r"La palabra del día es ([^.]+)\.\s*(.*)", p["texto"], flags=re.S)
        if m:
            # "Como escribió Fulano, en Tal libro: la cita."
            cita = re.match(r"Como (?:escribió|dice) ([^:]+?)(?:, en ([^:]+?))?: (.+)", m[2].strip(), flags=re.S)
            autor = cita[1] + (", " + re.sub(r"^(?:el|su|sus) ", "", cita[2]) if cita[2] else "") if cita else ""
            autor = autor[:1].upper() + autor[1:]
            p.update(titulo="La palabra del día: " + m[1].strip(), seccion="palabra", palabra=m[1].strip(),
                     frase=(cita[3] if cita else m[2]).strip(), autor=autor,
                     personajes=[], escenas=[], palabras=[], archivo=[], busquedas=[], banderas=[], lugar="")
    # La central es la que trae la pregunta al público; si ninguna la trae (muertos, guerra), la que va en su puesto
    noticias = [n for n in range(1, len(partes)) if partes[n]["seccion"] not in ("palabra", "despedida")]
    con_pregunta = [n for n in noticias if re.search(r"coméntenos|¿[^?]*\busted(?:es)?\b[^?]*\?", partes[n]["texto"].lower())]
    try:
        # El guion deja escrito cuál es la central: así no se confunde aunque no lleve pregunta
        with open("central.txt", encoding="utf-8") as f:
            comienzo = f.read().strip()[:60]
        con_pregunta = [n for n in noticias if comienzo and partes[n]["texto"].startswith(comienzo)] or con_pregunta
    except OSError:
        pass
    if noticias:
        cual = con_pregunta[0] if con_pregunta else noticias[min(PUESTO_CENTRAL, len(noticias)) - 1]
        partes[cual]["central"] = True
        print("Noticia central:", partes[cual]["titulo"])
    return partes


def titulos_originales(partes):
    # El título con que cada medio publicó la noticia, para no copiarlo
    try:
        with open("fuentes.json", encoding="utf-8") as f:
            lista = json.load(f)
        return [next((str(x.get("titulo") or "") for x in lista if x.get("inicio")
                      and p["texto"].startswith(x["inicio"][:50])), "") for p in partes]
    except Exception:
        pass
    return [""] * len(partes)


def se_parece(a, b):
    # Verdadero si un titular es casi igual a otro
    import difflib
    x, y = palabras_de(a), palabras_de(b)
    if not x or not y:
        return False
    return difflib.SequenceMatcher(None, x, y).ratio() > 0.7


PUESTO_CENTRAL = 6
SUBE = r"\b(?:sub(?:e|en|io|ieron|ida)|alza|al alza|avanz\w+|aument\w+|crec\w+|repunt\w+)\b"
BAJA = r"\b(?:baj(?:a|an|o|aron)|cae|caen|cayo|cayeron|caida|retroced\w+|descend\w+|desplom\w+|disminu\w+)\b"
DELICADAS = r"\b(?:culpos\w+|dolos\w+|asesin\w+|homicidi\w+|feminicid\w+|muert[oea]s?|muere\w*|secuestr\w+|terroris\w+|violaci\w+|corrup\w+|renunci\w+|captur\w+|absuel\w+|inocente\w*)\b"


# Distintas formas de decir lo mismo: si el titular usa una y la noticia otra, el titular es cierto
SINONIMOS = (r"\b(?:muert[oea]s?|muri\w+|muere\w*|fallec\w+|victimas? mortal(?:es)?|victimas? fatal(?:es)?|perd(?:io|ieron|er) la vida|sin vida|mato|mataron|mata|matan|"
             r"asesin\w+|homicidi\w+|feminicidi\w+|decesos?|cadaver(?:es)?|cobr\w+ la vida)\b",
             r"\b(?:captur\w+|deten\w+|detuv\w+|arrest\w+|aprehend\w+)\b", r"\b(?:renunci\w+|dimi\w+|dejo el cargo|deja el cargo)\b",
             r"\b(?:secuestr\w+|plagi\w+|raptad\w+|rehen(?:es)?)\b", r"\b(?:absuel\w+|absolv\w+|absuelt\w+|inocen\w+)\b",
             r"\b(?:corrup\w+|sobornos?|coimas?|cohecho|peculado)\b", r"\b(?:terroris\w+|atentados?)\b")
A_MEDIAS = r"(?:\b(?:deja|dejan|dejo|dejaron|causa|causan|suma|suman|van|ya|mas|menos|unos|unas|un|una|el|la|los|las|de|del|a|al|en|con|por|tras|y|que|se|su|sus|dos|tres|" \
           r"cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce|trece|catorce|quince|veinte|treinta|cien|mil)|\d[\d.,]*)$"


def dice_lo_mismo(palabra, cuerpo):
    if palabra[:5] in cuerpo:
        return True
    if re.match(r"asesin|homicid|feminicid", palabra):
        return bool(re.search(r"\b(?:asesin\w+|homicid\w+|feminicid\w+|mato|mataron)\b", cuerpo))
    return any(re.search(grupo, palabra) and re.search(grupo, cuerpo) for grupo in SINONIMOS)


def titular_cierto(titular, texto):
    # El letrero no puede decir algo que la noticia no dice ("homicidio culposo" si fue con dolo, "a la baja" si subió)
    t, cuerpo = sin_tildes(titular), sin_tildes(texto)
    for esta, otra, nuevo in ((BAJA, SUBE, "sube"), (SUBE, BAJA, "baja")):
        if re.search(esta, t) and not re.search(esta, cuerpo) and re.search(otra, cuerpo):
            corto = re.sub(r"(?i)\b(?:cierra|abre|cerró|abrió|va|cotiza|sigue)? ?(?:a la baja|al alza)\b", " " + nuevo, titular) if re.search(r"a la baja|al alza", t) else \
                re.sub(r"(?i)\b(?:sube|baja|cae|avanza|aumenta|retrocede|desciende|crece)\b", nuevo, titular)
            titular = " ".join(corto.split())
            t = sin_tildes(titular)
    for m in list(re.finditer(DELICADAS, t))[::-1]:
        if dice_lo_mismo(m.group(0), cuerpo):
            continue
        # Se quita desde el "por" o el "con" que trae esa palabra
        antes = re.split(r"\s+(?:por|con|de|a|en|tras)\s+(?!.*\s(?:por|con|tras)\s)", titular[:m.start()], maxsplit=1)[0] if m.start() else ""
        antes = re.sub(r"\s+(?:por|con|de|a|en|tras|y|la|el)$", "", antes.strip())
        # Solo se recorta si había un "por" o un "con" donde cortar y lo que queda es una frase completa
        if len(antes.split()) >= 4 and len(antes) < len(titular[:m.start()].strip()) and not re.search(A_MEDIAS, sin_tildes(antes)):
            titular = antes
            t = sin_tildes(titular)
        else:
            print("OJO: el titular dice algo que no está en la noticia:", titular, "|", m.group(0))
    return titular


def corregir_titulares(partes):
    # Segunda lectura de TODOS los titulares: que se entiendan solos y no sean copia del medio
    originales = titulos_originales(partes)
    fichas = [f'[{n}] TITULAR: {p["titulo"]}\nTÍTULO DEL MEDIO: {originales[n] or "no se sabe"}\nNOTICIA: {p["texto"]}'
              for n, p in enumerate(partes) if 0 < n < len(partes) - 1]
    try:
        pedido = INSTRUCCIONES_TITULARES + "\n\n".join(fichas)
        respuesta = preguntar_gemini([{"text": pedido}], vueltas=2) or (preguntar_groq(pedido) if GROQ else None) or {}
        lista = respuesta.get("titulares") if isinstance(respuesta, dict) else respuesta
        for x in lista_de(lista):
            n, nuevo = str(x.get("n")), str(x.get("titular") or "").strip(' ".')
            if n.isdigit() and 0 < int(n) < len(partes) - 1 and 4 <= len(nuevo.split()) <= 12:
                if nuevo != partes[int(n)]["titulo"] and not se_parece(nuevo, originales[int(n)]):
                    print(f"Titular: '{partes[int(n)]['titulo']}' -> '{nuevo}'")
                    partes[int(n)]["titulo"] = nuevo
    except Exception as error:
        print("No pude repasar los titulares:", type(error).__name__, str(error)[:150])
    for p in partes[1:-1]:
        for campo in ("titulo", "gancho"):
            bueno = titular_cierto(str(p.get(campo) or ""), p["texto"])
            if bueno != (p.get(campo) or ""):
                print(f"Titular corregido porque no era cierto: '{p[campo]}' -> '{bueno}'")
                p[campo] = bueno
    for n, p in enumerate(partes):
        if se_parece(p["titulo"], originales[n]):
            print("OJO: titular muy parecido al del medio:", p["titulo"])


def silencios():
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", "noticiero.mp3", "-af",
                        "silencedetect=noise=-35dB:d=0.12", "-f", "null", "-"],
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


# ---------- Oír la voz para saber en qué segundo empieza cada noticia (gratis, sin claves) ----------
URL_OIDO = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
            "sherpa-onnx-nemo-fast-conformer-ctc-es-1424-int8.tar.bz2")
HUELLA_OIDO = "75053ea480a95eb9df7831cf085e016dbde34fb99d017a85faec964bef395b6f"


def palabras_de(texto):
    return re.findall(r"[a-zñü0-9]+", sin_tildes(texto))


def oir_voz(pausas, total):
    # Devuelve [(palabra, segundo)] de todo el audio
    try:
        import numpy
        import sherpa_onnx
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "numpy", "sherpa-onnx"], check=True)
        import importlib
        importlib.invalidate_caches()
        import numpy
        import sherpa_onnx
    if not os.path.isdir("oido"):
        import tarfile
        datos = requests.get(URL_OIDO, timeout=300).content
        if hashlib.sha256(datos).hexdigest() != HUELLA_OIDO:
            raise ValueError("el archivo para oír la voz llegó dañado")
        with tarfile.open(fileobj=io.BytesIO(datos), mode="r:bz2") as paquete:
            paquete.extractall("oido", filter="data")
    carpeta = os.path.join("oido", os.listdir("oido")[0])
    oido = sherpa_onnx.OfflineRecognizer.from_nemo_ctc(
        model=os.path.join(carpeta, "model.int8.onnx"), tokens=os.path.join(carpeta, "tokens.txt"), num_threads=2)
    crudo = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", "noticiero.mp3", "-ar", "16000", "-ac", "1",
                            "-f", "f32le", "-"], capture_output=True, check=True).stdout
    sonido = numpy.frombuffer(crudo, numpy.float32)
    # Pedazos de máximo 25 segundos, partidos en las pausas
    bordes = [0.0]
    while total - bordes[-1] > 25:
        opciones = [s for s, _ in pausas if bordes[-1] + 5 < s <= bordes[-1] + 25]
        bordes.append(max(opciones) if opciones else bordes[-1] + 25)
    bordes.append(total)
    oidas = []
    for a, b in zip(bordes, bordes[1:]):
        flujo = oido.create_stream()
        flujo.accept_waveform(16000, sonido[int(a * 16000):int(b * 16000)])
        oido.decode_stream(flujo)
        actual, desde = "", a
        for pieza, t in list(zip(flujo.result.tokens, flujo.result.timestamps)) + [(" ", b - a)]:
            if pieza.startswith((" ", "\u2581")):
                oidas += [(w, desde) for w in palabras_de(actual)]
                actual, desde = "", a + t
            actual += pieza
        oidas += [(w, desde) for w in palabras_de(actual)]
    return oidas


def alinear(partes, total):
    # Compara lo que se oye con el guion. Devuelve una función: número de palabra -> segundo
    import difflib
    pausas = silencios()
    oidas = oir_voz(pausas, total)
    guion = [w for p in partes for w in palabras_de(p["texto"])]
    parejas = {}
    comparar = difflib.SequenceMatcher(None, guion, [w for w, _ in oidas], autojunk=False)
    for a, b, n in comparar.get_matching_blocks():
        for k in range(n):
            # Una palabra suelta que coincide puede ser casualidad: se piden al menos 2 seguidas
            if n >= 2:
                parejas[a + k] = oidas[b + k][1]
    print(f"Oí la voz: coinciden {len(parejas)} de {len(guion)} palabras del guion")
    raras = [w for n, w in enumerate(guion) if n not in parejas and len(w) > 6]
    print("Palabras largas que la voz pudo pronunciar mal:", raras[:40])
    if len(parejas) < 0.6 * len(guion):
        raise ValueError("lo que se oye no se parece al guion")
    puntos = sorted(parejas.items())

    def exacto(n):
        if n in parejas:
            return parejas[n]
        antes = max([p for p in puntos if p[0] < n], default=(0, 0.0))
        despues = min([p for p in puntos if p[0] > n], default=(len(guion), total))
        return antes[1] + (despues[1] - antes[1]) * (n - antes[0]) / max(1, despues[0] - antes[0])

    def segundo(n):
        t = exacto(n)
        # Se corta en la pausa que hay justo antes de esa palabra
        cerca = [(d, s) for s, d in pausas if t - 1.6 <= s <= t + 0.5]
        # Nunca antes de la última palabra de la noticia anterior: "¿Y usted qué piensa? (pausa) Coméntenos."
        previa = exacto(n - 1) if n > 0 else 0.0
        despues_de = [x for x in cerca if x[1] > previa + 0.2]
        if n > 0 and n - 1 in parejas or despues_de:
            cerca = despues_de
        return max(cerca)[1] if cerca else max(0.0, t - 0.08)

    segundo.exacto = exacto
    return segundo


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


def de_mentiras(tags):
    # Imágenes hechas por computador, dibujos, juguetes y maquetas, según sus propias etiquetas
    return bool(re.search(r"\b(?:ai|a\.i\.|ai[- ]generated|generative|3d|cgi|render(?:ed|ing)?|illustration|digital art|artwork|fantasy|sci-?fi|science fiction|"
                          r"futuristic|animation|animated|cartoon|toys?|lego|miniature|scale model|figurines?|blender|video ?game|concept art|vector|surreal|"
                          r"photomontage|photoshop|composing|manipulation)\b", str(tags or "").lower()))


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
                    if enlace and not h.get("isAiGenerated") and not de_mentiras(h.get("tags")):
                        lista.append({"tipo": "video", "id": h["id"], "enlace": enlace, "tags": h.get("tags", ""),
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
                    if h.get("isAiGenerated") or de_mentiras(h.get("tags")):
                        continue
                    if h.get("largeImageURL"):
                        lista.append({"tipo": "foto", "id": h["id"], "tags": h.get("tags", ""),
                                      "enlace": h["largeImageURL"],
                                      "mini": h.get("webformatURL") or h.get("previewURL"),
                                      "pequeno": None})
            else:
                print("Pixabay fotos respondió", r.status_code, r.text[:200])
    except Exception as error:
        print("Error buscando", termino, error)
    cache[clave] = lista
    return lista


ultima_wiki, wiki_bloqueos, wiki_descanso = 0.0, 0, 0.0
wiki_paciencia = 600.0       # segundos que se pueden gastar en todo el video esperando a que el buscador de Wikimedia se desocupe


def wiki_ocupado(r):
    # Wikimedia a veces contesta "bien" pero con un error adentro ("Search is currently too busy")
    try:
        error = r.json().get("error") or {}
        return bool(re.search(r"busy|ratelimit|maxlag|timed? ?out|try again", f"{error.get('code')} {error.get('info')}".lower())) if error else False
    except Exception:
        return False


class SinWiki:
    status_code, text = 429, "en pausa"

    def json(self):
        return {}


def pedir_wiki(direccion, parametros):
    # Una pregunta por segundo. Si Wikimedia frena, se espera poco y se sigue con los otros bancos:
    # nunca se queda pegado esperando
    global ultima_wiki, wiki_bloqueos, wiki_descanso, wiki_paciencia
    if time.time() < wiki_descanso:
        return SinWiki()
    r = SinWiki()
    for intento in range(2):
        time.sleep(max(0, ultima_wiki + 1 - time.time()))
        r = requests.get(direccion, headers=CABECERA, timeout=20, params=parametros)
        ultima_wiki = time.time()
        if r.status_code != 429:
            wiki_bloqueos = 0
            for espera in (3, 7, 12):
                if r.status_code != 200 or not wiki_ocupado(r) or wiki_paciencia < espera:
                    break
                wiki_paciencia -= espera
                time.sleep(espera)
                r = requests.get(direccion, headers=CABECERA, timeout=20, params=parametros)
                ultima_wiki = time.time()
            return r
        if intento == 0:
            time.sleep(5)
    wiki_bloqueos += 1
    wiki_descanso = time.time() + min(90, 20 * wiki_bloqueos)
    print(f"Wikimedia pide bajar el ritmo: descanso {min(90, 20 * wiki_bloqueos)} s y sigo con otros bancos")
    return r


# Cómo se llama en Wikimedia la carpeta de algunas búsquedas
CARPETAS_WIKI = {"colombian army soldiers": "National Army of Colombia", "ejercito nacional de colombia soldados": "National Army of Colombia",
                 "colombian soldiers": "National Army of Colombia", "policia nacional de colombia": "National Police of Colombia",
                 "colombian national police": "National Police of Colombia"}


def carpeta_wiki(termino):
    # Si el buscador está ocupado, se abre la carpeta que se llama igual: eso no pasa por el buscador
    nombre = re.sub(r"\s+", " ", re.sub(r'\b\w+:|"', " ", termino)).strip()
    return "Category:" + CARPETAS_WIKI.get(sin_tildes(nombre), nombre[:1].upper() + nombre[1:])


def candidatos_wiki(termino, nuevas=False, dibujo=False):
    # nuevas: primero las subidas hace poco, y más resultados
    clave = ("wiki", termino, nuevas, dibujo) if nuevas or dibujo else ("wiki", termino)
    if clave in cache:
        return cache[clave]
    lista, fallo = [], False
    try:
        parametros = {
            "action": "query", "format": "json", "generator": "search",
            "gsrsearch": f"filetype:{'drawing' if dibujo else 'bitmap'} {termino}", "gsrnamespace": 6, "gsrlimit": 50 if nuevas else 25,
            **({"gsrsort": "create_timestamp_desc"} if nuevas else {}),
            "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1920}
        directa = termino.startswith("incategory:")
        if directa:
            # Solo lo que está guardado en esa carpeta, sin pasar por el buscador (que se mantiene ocupado)
            parametros = {**{k: v for k, v in parametros.items() if not k.startswith("gsr")}, "generator": "categorymembers",
                          "gcmtitle": carpeta_wiki(termino), "gcmtype": "file", "gcmlimit": 50, "gcmsort": "timestamp", "gcmdir": "desc"}
        r = pedir_wiki(WIKI, parametros)
        if r.status_code == 200:
            datos = r.json()
            if datos.get("error") and not directa:
                # Ya se insistió varias veces: se busca en la carpeta que tiene ese nombre
                fallo = True
                parametros = {**{k: v for k, v in parametros.items() if not k.startswith("gsr")}, "generator": "categorymembers",
                              "gcmtitle": carpeta_wiki(termino), "gcmtype": "file", "gcmlimit": 50, "gcmsort": "timestamp", "gcmdir": "desc"}
                error = str(datos["error"].get("info") or datos["error"])[:60]
                datos = pedir_wiki(WIKI, parametros).json()
                print(f"Wikimedia no pudo buscar: {termino} | {error} | en su carpeta hay {len(datos.get('query', {}).get('pages', {}))}")
            paginas = datos.get("query", {}).get("pages", {})
            for p in sorted(paginas.values(), key=lambda x: x.get("index", 99)):
                info = (p.get("imageinfo") or [{}])[0]
                if info.get("mime") not in (("image/svg+xml",) if dibujo else ("image/jpeg", "image/png")):
                    continue
                if info.get("width", 0) < 500 and not dibujo:
                    continue
                grande = info.get("thumburl") or info.get("url")
                if not grande:
                    continue
                meta = info.get("extmetadata", {})
                autor = limpiar(meta.get("Artist", {}).get("value")) or "Autor desconocido"
                licencia = limpiar(meta.get("LicenseShortName", {}).get("value")) or "ver la página"
                titulo = p.get("title", "").removeprefix("File:")
                lista.append({"tipo": "foto", "id": "wiki:" + titulo, "enlace": grande,
                              "mini": grande.replace("/1920px-", "/500px-"), "pequeno": None,
                              "persona": termino, "fecha": limpiar(meta.get("DateTimeOriginal", {}).get("value"))[:40],
                              "credito": f"{titulo} - {autor} - {licencia} - "
                                         f"{info.get('descriptionurl', '')}"})
        else:
            if r.status_code != 429:
                print("Wikimedia respondió", r.status_code, r.text[:200])
    except Exception as error:
        print("Error buscando en Wikimedia", termino, error)
    if lista or (time.time() >= wiki_descanso and not fallo):
        cache[clave] = lista
    return lista


openverse_bloqueos = 0
openverse_personas = 0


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
    comun = {"action": "query", "format": "json", "redirects": 1, "prop": "pageimages|pageprops|extracts",
             "piprop": "original|name", "ppprop": "disambiguation", "exintro": 1, "explaintext": 1, "exchars": 500, "exlimit": 10}
    try:
        for idioma, extra in (("es", {"titles": nombre}),
                              ("es", {"generator": "search", "gsrsearch": f'intitle:"{nombre}" {tema}', "gsrlimit": 10}),
                              ("en", {"titles": nombre}), ("pt", {"titles": nombre}), ("it", {"titles": nombre}),
                              ("fr", {"titles": nombre}), ("de", {"titles": nombre})):
            r = pedir_wiki(f"https://{idioma}.wikipedia.org/w/api.php", {**comun, **extra})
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
                    if paginas:
                        break
                    continue
            for p in sorted(paginas.values(), key=lambda x: x.get("index", 0)):
                foto = p.get("original") or {}
                if p.get("extract") and "disambiguation" not in p.get("pageprops", {}):
                    quien_es.setdefault(nombre, p["extract"])
                if "disambiguation" in p.get("pageprops", {}) or not foto.get("source"):
                    continue
                archivo = p.get("pageimage", "")
                if foto.get("width", 0) < 400 or not foto["source"].split("?")[0].lower().endswith((".jpg", ".jpeg", ".png")):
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


def candidatos_wiki_video(termino):
    # Videos libres de Wikimedia Commons: muchos son de entidades públicas
    clave = ("wikivideo", termino)
    if clave in cache:
        return cache[clave]
    lista = []
    try:
        r = pedir_wiki(WIKI, {"action": "query", "format": "json", "generator": "search",
                              "gsrsearch": f"filetype:video {termino}", "gsrnamespace": 6, "gsrlimit": 8,
                              "prop": "videoinfo", "viprop": "url|size|mime|extmetadata|derivatives", "viurlwidth": 640})
        paginas = r.json().get("query", {}).get("pages", {}) if r.status_code == 200 else {}
        for p in sorted(paginas.values(), key=lambda x: x.get("index", 99)):
            info = (p.get("videoinfo") or [{}])[0]
            versiones = [d for d in info.get("derivatives", []) if 480 <= (d.get("height") or 0) <= 1080 and d.get("src")]
            if not versiones or not info.get("thumburl") or (info.get("duration") or 0) > 900:
                continue
            mejor = min(versiones, key=lambda d: abs(d["height"] - 720))
            meta = info.get("extmetadata", {})
            titulo = p.get("title", "").removeprefix("File:")
            lista.append({"tipo": "video", "id": "wiki:" + titulo, "enlace": mejor["src"], "mini": info["thumburl"],
                          "pequeno": None, "largo": info.get("duration") or 0,
                          "credito": f"{titulo} - {limpiar(meta.get('Artist', {}).get('value')) or 'Autor desconocido'} - "
                                     f"{limpiar(meta.get('LicenseShortName', {}).get('value')) or 'ver la página'} - "
                                     f"{info.get('descriptionurl', '')}"})
    except Exception as error:
        print("Error buscando videos en Wikimedia:", type(error).__name__)
    cache[clave] = lista
    return lista


PEXELS = os.environ.get("PEXELS_API_KEY", "").strip()


def candidatos_pexels(termino):
    # Pexels: banco gratis de fotos y videos. Solo funciona si está su clave gratis en los Secrets
    clave = ("pexels", termino)
    if clave in cache or not PEXELS:
        return cache.get(clave, [])
    lista = []
    try:
        cabeza = {**CABECERA, "Authorization": PEXELS}
        r = requests.get("https://api.pexels.com/videos/search", headers=cabeza, timeout=30,
                         params={"query": termino, "per_page": 6, "orientation": "landscape"})
        for v in r.json().get("videos", []) if r.status_code == 200 else []:
            archivos = [a for a in v.get("video_files", []) if 700 <= (a.get("height") or 0) <= 1080]
            if archivos:
                lista.append({"tipo": "video", "id": f"pexels:{v['id']}", "enlace": archivos[0]["link"],
                              "mini": v.get("image"), "pequeno": None, "tags": v.get("url", "").replace("-", " ")})
        r = requests.get("https://api.pexels.com/v1/search", headers=cabeza, timeout=30,
                         params={"query": termino, "per_page": 6, "orientation": "landscape"})
        for f in r.json().get("photos", []) if r.status_code == 200 else []:
            lista.append({"tipo": "foto", "id": f"pexelsf:{f['id']}", "enlace": f["src"]["large2x"],
                          "mini": f["src"]["medium"], "pequeno": None, "tags": f.get("alt") or ""})
        if r.status_code != 200:
            print("Pexels respondió", r.status_code)
    except Exception as error:
        print("Error buscando en Pexels:", type(error).__name__)
    cache[clave] = lista
    return lista


def candidatos_wiki_tema(termino, nuevas=False, dibujo=False):
    # Wikimedia también sirve para temas y lugares, no solo para personas
    return [{k: v for k, v in c.items() if k != "persona"} for c in candidatos_wiki(termino, nuevas, dibujo)]


def miniatura(c):
    try:
        if c.get("mini"):
            r = requests.get(c["mini"], headers=CABECERA, timeout=30)
            # Wikimedia solo entrega tamaños fijos (500, 960, 1280, 1920): pidiendo 640 se perdían TODAS las fotos grandes
            if r.status_code == 429:
                time.sleep(3)
                r = requests.get(c["mini"], headers=CABECERA, timeout=30)
            if r.status_code != 200 and c["tipo"] == "foto" and c.get("enlace") and c["enlace"] != c["mini"]:
                r = requests.get(c["enlace"], headers=CABECERA, timeout=60)
            if r.status_code == 200 and len(r.content) > 500:
                return r.content
            print("   No bajó la miniatura:", r.status_code, str(c["id"])[:80])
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
SIRVEN_MINIMO = 0.245        # parecido mínimo entre la foto y el tema de la noticia
# Lo que nunca debe salir: si una foto se parece más a esto que a la noticia, se descarta
DESCARTAR = ["a tv news anchor sitting at a desk in a studio", "a journalist holding a microphone",
             "a person talking to the camera", "a company logo", "a page full of text", "a poster with big letters",
             "a cartoon drawing", "a map", "an abstract background", "a blurry photo of nothing",
             "a mountain landscape", "a flower", "a cat or a dog", "a plate of food", "a priest", "a wedding",
             "a woman posing for a portrait", "a portrait of a man in a suit", "a man giving a speech at a podium", "a beach at sunset", "a sports ball on the grass",
             "an office desk with a laptop"]
# Para saber si una foto es de un lugar (calle, paisaje) o de un objeto, un interior o personas de cerca
LUGARES = ["a landscape with mountains", "a city street", "a road or highway outdoors", "a city skyline",
           "the outside of a building", "a small town or village", "a river or lake", "houses in a neighborhood",
           "an aerial view of a city", "a forest", "traffic on an avenue", "a harbor or beach",
           # y lo oficial, que cambia en cada país: patrullas, uniformes, billetes
           "a police car", "police officers in uniform", "soldiers in uniform", "an ambulance or fire truck",
           "a street sign or traffic sign", "a flag on a building", "a school bus", "dollar bills",
           "a parliament or government building", "a courthouse"]
NO_LUGARES = ["a close-up of an object", "people inside a room", "hands holding something", "an indoor room",
              "a group of people up close", "a football match on a field", "an athlete playing", "a hospital interior",
              "a phone or computer screen", "a concert stage", "documents on a desk", "a fan crowd in a stadium",
              "machinery or electronics", "food and products"]
SITIOS_COLOMBIA = set("""colombia colombian colombiana colombiano colombianos colombianas bogota medellin cali barranquilla
cartagena bucaramanga cucuta pereira manizales armenia ibague neiva pasto popayan tunja villavicencio monteria sincelejo
valledupar riohacha quibdo leticia florencia yopal arauca mocoa segovia buenaventura antioquia cundinamarca boyaca santander
tolima huila narino choco putumayo caqueta guaviare casanare magdalena bolivar atlantico cesar guajira quindio risaralda
caldas cordoba sucre transmilenio monserrate guatape salento""".split())


def es_del_lugar(c, parte):
    # Hay una prueba escrita (etiquetas, título o nombre del archivo) de que la foto es del país de la noticia
    escrito = set(palabras_de(f"{c.get('tags', '')} {c['id']} {c.get('credito', '')}"))
    claves = {w for w in palabras_de(parte["pais"] + " " + parte.get("lugar", "")) if len(w) > 3} - {"united", "states", "city"}
    if es_colombia(parte["pais"]):
        claves |= SITIOS_COLOMBIA - {"armenia", "bolivar", "cordoba", "florencia", "segovia", "sucre", "caldas", "cesar"}
    if parte["pais"].lower() in ("united states", "usa"):
        claves |= {"usa", "america", "american", "washington", "york"}
    return bool(escrito & claves)


# Esto se descarta SIEMPRE, aunque la noticia hable de lo mismo: soldados de juguete no son soldados
HECHAS_EN_COMPUTADOR = ["a 3d render of a missile", "a 3d render of a military vehicle", "computer generated imagery of a war scene",
                        "a digital painting of an explosion", "concept art of a fighter jet", "a futuristic science fiction render",
                        "a toy model of a missile", "a video game scene of a war"]
FALSAS = ["plastic toy soldiers", "small toy figures", "a toy car", "a lego figure", "a miniature scale model",
          "a screenshot of a video game", "a 3d render of a character", "an illustration or drawing",
          "a child playing with toys", "a wax figure", "a person in a costume",
          "a foosball table", "a table football game", "a board game", "american football players with helmets",
          "a statue"]
# En noticias de Colombia, la gente también tiene que ser de Colombia
GENTE = ["a group of people up close", "people inside a room", "a family at home", "a business meeting",
         "a man driving a car", "people walking"]
# En las noticias de Colombia tampoco sirven fotos que se vean de otra parte del mundo
OTRO_PAIS = ["a european town with old buildings", "a snowy winter landscape", "a street in europe",
             "an icy highway in winter", "a wide freeway with many lanes", "american soldiers in the desert", "soldiers in the snow", "a street in asia",
             "a highway in the united states", "a street in the middle east", "a european village"]
# Un soldado no es un policía: si la noticia habla del Ejército no puede salir la Policía, y al revés
DICE_POLICIA = r"\b(?:polici\w+|patruller\w+|antidisturbios|undmo|esmad|gaula|police\w*|cops?|sheriff|swat|polizei|carabiner\w+)\b"
DICE_MILITAR = r"\b(?:soldad\w+|ejercito\w*|militar(?:es)?|tropas?|infanteria|batallon|fuerzas armadas|army|soldiers?|military|troops?|infantry|marines)\b"
VE_POLICIA = ["police officers in uniform", "riot police with shields", "a police officer wearing a police vest", "a police car", "a police motorcycle",
              "traffic police on a street"]
VE_MILITAR = ["army soldiers in camouflage uniforms", "soldiers with rifles in camouflage", "military troops patrolling", "an armored military vehicle",
              "a military parade"]
UNIFORME_CLARO = 0.22


# Grupos armados de Colombia: (cómo se dicen, cómo se reconocen en el nombre de la foto, búsquedas en Wikimedia)
GRUPOS = {
    "ELN": (r"\beln\b|ejercito de liberacion nacional", r"\beln\b|ejercito de liberacion nacional|national liberation army",
            ['intitle:ELN Colombia guerrilla', '"Ejército de Liberación Nacional" Colombia guerrilleros', 'deepcat:"National Liberation Army (Colombia)"', "ELN guerrilleros brazalete"]),
    "FARC": (r"\bfarc\b|disidenci\w+|segunda marquetalia|estado mayor central", r"\bfarc\b|farc ep|fuerzas armadas revolucionarias|revolutionary armed forces of colombia",
             ["intitle:FARC guerrilleros", "intitle:FARC guerrilla Colombia", 'deepcat:"Revolutionary Armed Forces of Colombia"', "FARC-EP combatientes"]),
    "Clan del Golfo": (r"clan del golfo|autodefensas gaitanistas|ejercito gaitanista|\bagc\b", r"clan del golfo|gaitanistas?|\bagc\b|autodefensas",
                       ['"Clan del Golfo"', '"Autodefensas Gaitanistas"', "Clan del Golfo capturados"])}
# Cabecillas que casi todos conocen por el alias: así aparecen en Wikipedia
ALIAS = {"luciano marin": "Iván Márquez", "nestor gregorio vera": "Iván Mordisco", "eliecer herlinto chamorro": "Antonio García", "israel ramirez": "Pablo Beltrán",
         "rodrigo londono": "Rodrigo Londoño Echeverri", "jobanis de jesus avila": "Chiquito Malo", "nicolas rodriguez bautista": "Nicolás Rodríguez Bautista",
         "seuxis pausias hernandez": "Jesús Santrich", "hernan dario velasquez": "El Paisa"}


def grupo_de(texto):
    limpio = sin_tildes(texto)
    return next((g for g, d in GRUPOS.items() if re.search(d[0], limpio)), "")


def escenas_de_grupos(texto, escenas):
    # Si nombran al ELN, a las FARC o al Clan del Golfo tienen que verse ellos, no el Ejército
    limpio, nuevas = sin_tildes(texto), []
    for g, (dicho, _, _) in GRUPOS.items():
        m = re.search(dicho, limpio)
        if m:
            nuevas.append({"palabra": m.group(0), "ver": f"{g} guerrilla fighters with armbands and rifles in Colombia", "archivo": g, "stock": "guerrilla", "grupo": g})
    otras = [e for e in escenas if not grupo_de(str(e.get("palabra") or "")) and not (nuevas and re.search(r"guerrill", str(e["ver"]).lower()))]
    return (nuevas[:2] + otras)[:8]


def fotos_de_grupo(grupo, vistos):
    # Fotos reales de ese grupo: lo prueba el nombre del archivo o la categoría de Wikimedia donde está guardada
    lista = []
    for termino in GRUPOS[grupo][2]:
        if len(lista) >= 8:
            break
        for c in candidatos_wiki_tema(termino):
            nombre = " ".join(palabras_de(str(c["id"]).split(":", 1)[-1]))
            clave = (c["tipo"], c["id"])
            if clave in vistos or clave in usados or not (termino.startswith("deepcat") or re.search(GRUPOS[grupo][1], nombre)):
                continue
            if re.search(r"\b(?:map|mapa|logo|emblem|escudo|flag|bandera|desmovilizad\w*|document\w*|libro|book|stamp)\b", nombre):
                continue
            vistos.add(clave)
            lista.append({**c, "local": True, "equipo": True, "grupo": True})
    return lista[:8]


def bandera_de_grupo(grupo, vistos):
    # Si no hay ni una foto libre de ellos, por lo menos se ve su bandera, que es la misma del brazalete
    for c in candidatos_wiki_tema(f"intitle:flag {grupo} Colombia", dibujo=True) + candidatos_wiki_tema(f"intitle:bandera {grupo} Colombia", dibujo=True):
        nombre = " ".join(palabras_de(str(c["id"]).split(":", 1)[-1]))
        if re.search(r"\b(?:flag|bandera)\b", nombre) and re.search(GRUPOS[grupo][1], nombre) and (c["tipo"], c["id"]) not in usados:
            vistos.add((c["tipo"], c["id"]))
            return [{**c, "local": True}]
    return []


def nombre_por_alias(nombre, texto):
    # "Luciano Marín, conocido como alias Iván Márquez": en Wikipedia está por el alias
    conocido = next((a for n, a in ALIAS.items() if n in sin_tildes(nombre)), "")
    m = re.search(re.escape(nombre) + r",?\s+(?:(?:conocid[oa]|mejor conocid[oa]) (?:como|con el)\s+)?\balias\s+[\"'“«]?([A-ZÁÉÍÓÚÑ][\wáéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑ][\wáéíóúñ]+){0,2})", texto)
    return conocido or (m[1] if m and " " in m[1] else "")


def de_que_uniforme(texto):
    # "militar", "policia" o "" si nombra a los dos o a ninguno. El "Ejército de Liberación Nacional" es el ELN, no el Ejército
    limpio = re.sub(r"ejercito (?:de liberacion nacional|gaitanista)", " ", sin_tildes(texto))
    policia, militar = bool(re.search(DICE_POLICIA, limpio)), bool(re.search(DICE_MILITAR, limpio))
    return "" if policia == militar else "policia" if policia else "militar"


def uniforme_ajeno(c, parte, policia, militar):
    # Verdadero si la foto es del otro uniforme. policia y militar: qué tanto se parece la foto a cada uno
    pedido = de_que_uniforme(parte["texto"])
    origen = c.get("origen")
    if not pedido and origen is not None and origen < len(parte.get("escenas") or []):
        # La noticia habla de los dos: manda lo que se está nombrando en ese momento
        dicho = parte["palabras"][origen] if origen < len(parte["palabras"]) else ""
        pedido = de_que_uniforme(dicho) or de_que_uniforme(parte["escenas"][origen])
    if not pedido:
        return False
    escrito = de_que_uniforme(" ".join(palabras_de(f"{c.get('tags', '')} {str(c['id']).split(':', 1)[-1]}")))
    if escrito and escrito != pedido:
        return True
    propio, otro = (militar, policia) if pedido == "militar" else (policia, militar)
    return otro >= UNIFORME_CLARO and otro > propio + 0.01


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


def filtrar_con_clip(parte, validos, miniaturas, maximo=16):
    # Compara cada foto con el tema de la noticia y deja las mejores, de mejor a peor.
    # Devuelve los números de las que sirven, o None si CLIP no está
    clip = cargar_clip()
    if not clip:
        return None
    torch, modelo, preparar, tokens = clip
    try:
        escenas = parte.get("escenas") or []
        temas = escenas + [b for b in [parte.get("descripcion")] + parte["busquedas"] if b]
        evitar = [e for e in DESCARTAR if not any(p in " ".join(temas).lower()
                  for p in e.replace("a ", " ").split() if len(p) > 4)]
        evitar += FALSAS
        # Mercante no es militar, y al revés: si solo se habla de uno, el otro no puede salir
        dicho = " ".join(temas).lower()
        for si, no, malo_ in ((r"cargo ship|merchant|tanker", r"warship|navy|frigate|destroyer", "a navy warship with guns"),
                              (r"warship|navy ship|frigate|destroyer", r"cargo|merchant|cruise|tanker|fishing", "a cargo ship with containers"),
                              (r"warship|navy ship|frigate|destroyer", r"cargo|merchant|cruise|tanker|fishing", "a cruise ship"),
                              (r"military[a-z ]* aircraft|fighter|bomber", r"passenger|airliner|commercial|airline", "a passenger airliner"),
                              (r"airliner|passenger plane|passenger airplane", r"military|fighter|bomber", "a military fighter jet")):
            if re.search(si, dicho) and not re.search(no, dicho):
                evitar.append(malo_)
        # Un noticiero serio no lleva animales haciendo caras
        evitar += ["a funny animal sticking its tongue out", "a funny close-up of an animal face", "a cute pet posing"]
        if not re.search(r"donkey|mule", dicho):
            evitar.append("a donkey")
        # La especie exacta: un oso polar no es un oso pardo
        for si, otras in ((r"polar bear", ["a brown bear", "a grizzly bear", "a black bear"]), (r"spectacled bear", ["a polar bear", "a grizzly bear"]),
                          (r"brown bear|grizzly", ["a polar bear", "a panda"]), (r"jaguar", ["a lion", "a tiger", "a jaguar car"]),
                          (r"\btiger", ["a lion", "a leopard"]), (r"\blion", ["a tiger", "a leopard"]), (r"whale", ["a dolphin", "a shark"]),
                          (r"dolphin", ["a whale", "a shark"]), (r"wol(?:f|ves)", ["a pet dog"]), (r"sea turtle", ["a land tortoise"]),
                          (r"cattle|\bcows?\b|livestock|\bbulls?\b|calf|calves", ["a donkey", "a horse", "a goat", "a llama"]),
                          (r"sheep|lambs?", ["a goat", "a donkey", "a dog"]), (r"\bhorses?\b", ["a donkey", "a zebra"]),
                          (r"\bpigs?\b", ["a wild boar", "a dog"]), (r"chickens?|poultry|\bhens?\b", ["a duck", "a parrot"])):
            if re.search(si, dicho) and not any(re.search(o.split(" ", 1)[1], dicho) for o in otras):
                evitar += otras
        if re.search(r"rocket|spacecraft|booster", dicho) and "transbordador" not in sin_tildes(parte["texto"]):
            evitar += ["a NASA space shuttle orbiter with wings on the launch pad", "a space shuttle landing on a runway"]
        if es_colombia(parte["pais"]):
            evitar += OTRO_PAIS
        with torch.no_grad():
            tr = modelo.encode_text(tokens(HECHAS_EN_COMPUTADOR))
            tr = tr / tr.norm(dim=-1, keepdim=True)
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
            falsas = (f @ tr.T).max(dim=1).values
            # ¿Es la foto de un lugar? Entonces tiene que ser del país de la noticia
            tl = modelo.encode_text(tokens([f"a photo of {x}" for x in LUGARES + NO_LUGARES]))
            sl = f @ (tl / tl.norm(dim=-1, keepdim=True)).T
            tu = modelo.encode_text(tokens([f"a photo of {x}" for x in VE_POLICIA + VE_MILITAR]))
            su = f @ (tu / tu.norm(dim=-1, keepdim=True)).T
            de_policia, de_militar = su[:, :len(VE_POLICIA)].max(dim=1).values, su[:, len(VE_POLICIA):].max(dim=1).values
            if es_colombia(parte["pais"]):
                tg = modelo.encode_text(tokens([f"a photo of {x}" for x in GENTE]))
                gente = (f @ (tg / tg.norm(dim=-1, keepdim=True)).T).max(dim=1).values
            es_lugar = sl[:, :len(LUGARES)].max(dim=1).values > sl[:, len(LUGARES):].max(dim=1).values
            if es_colombia(parte["pais"]):
                es_lugar = es_lugar | (gente >= sl.max(dim=1).values)
            bueno, cual = parecido[:, :len(temas)].max(dim=1)
            malo = parecido[:, len(temas):].max(dim=1).values
        notas, ultimo_recurso, botadas = [], [], []
        puesto_p = len(parte.get("equipos") or [])      # el protagonista va después de los equipos o las empresas
        ajenas = 0
        for fila, (b, m, i, t) in enumerate(zip(bueno, malo, cuales, cual)):
            # El animal o el objeto del que trata la noticia sirve aunque la foto no diga de qué país es
            es_protagonista = parte.get("protagonista") and validos[i].get("origen") == puesto_p and len(escenas) > puesto_p and \
                float(parecido[fila, puesto_p]) >= SIRVEN_MINIMO and float(parecido[fila, puesto_p]) > float(m)
            if validos[i].get("equipo"):
                es_protagonista = True      # lo prueba el nombre del archivo
            if parte.get("sin_pais"):
                k_o = validos[i].get("origen")
                es_protagonista = k_o is not None and k_o < len(escenas) and float(parecido[fila, k_o]) >= SIRVEN_MINIMO
            if bool(es_lugar[fila]) and not es_protagonista and not es_del_lugar(validos[i], parte):
                ajenas += 1
                continue
            # Las de banco que parecen hechas en computador solo sirven si no hay otra de eso mismo. Las de archivo (Wikimedia) son fotos reales
            dudosa = not validos[i].get("local") and float(falsas[fila]) > float(b)
            origen = validos[i].get("origen")
            if not validos[i].get("grupo") and uniforme_ajeno(validos[i], parte, float(de_policia[fila]), float(de_militar[fila])):
                print("   Uniforme equivocado (soldados por policías o al revés), fuera:", str(validos[i]["id"])[:70])
                continue
            if cohete_ajeno(validos[i], escenas[int(t)] if int(t) < len(escenas) else temas[int(t)], parte["texto"]):
                print("   Otro cohete, fuera:", str(validos[i]["id"])[:70])
                continue
            if origen is not None and origen < len(escenas) and vehiculo_ajeno(validos[i], escenas[origen]):
                print("   Vehículo de otro país o de otro tipo, fuera:", str(validos[i]["id"])[:70])
                continue
            # Se mira lo que se buscaba y también lo que de verdad parece la foto
            parece = escenas[int(t)] if int(t) < len(escenas) else ""
            buscaba = escenas[origen] if origen is not None and origen < len(escenas) else ""
            if not validos[i].get("grupo") and any(vehiculo_sin_prueba(validos[i], x, parte) for x in {parece, buscaba} if x):
                print("   Vehículo sin prueba de ser de ese país, fuera:", str(validos[i]["id"])[:70])
                continue
            if origen is not None and origen < len(escenas):
                # Si se encontró buscando "Estadio El Campín", es de esa escena aunque se parezca a otra.
                # Con el nombre propio en el archivo se le cree un poco más
                propio = float(parecido[fila, origen])
                if validos[i].get("equipo"):
                    # El nombre del archivo prueba que es ese equipo o esa empresa: solo se bota si se ve claramente otra cosa (un mapa, un logo)
                    if propio >= 0.17 and float(m) - propio < 0.06:
                        b, t = max(float(b), propio + 0.05, SIRVEN_MINIMO + 0.01, float(m) + 0.001), origen
                claves = [w for w in palabras_de(parte["archivo"][origen]) if len(w) > 3]
                con_nombre = validos[i].get("local") and claves and \
                    sum(w in palabras_de(str(validos[i]["id"])) for w in claves) >= max(1, len(claves) - 1)
                if con_nombre:
                    b = max(b, propio + 0.03)
                if propio >= SIRVEN_MINIMO - (0.04 if con_nombre else 0.01):
                    t = origen
            # Una foto real de archivo del lugar vale un poco más que una de banco
            extra = 0.02 if validos[i].get("local") else 0
            if es_colombia(parte["pais"]) and es_del_lugar(validos[i], parte):
                extra += 0.03      # en las de Colombia van primero las que dicen ser de aquí: médicos, hospitales, soldados
            if b >= SIRVEN_MINIMO and b + extra > m:
                (ultimo_recurso if dudosa else notas).append((float(b) + extra, i, int(t)))
            elif validos[i].get("equipo") and origen is not None and origen < len(escenas):
                botadas.append((float(parecido[fila, origen]) - float(m), i, origen))
        # Un equipo no se puede quedar sin ninguna: el nombre del archivo ya prueba que son suyas, así que vuelven las dos mejores
        for e, equipo in enumerate(parte.get("equipos") or []):
            if not equipo.get("empresa") and not any(validos[i].get("equipo") and t == e for _, i, t in notas):
                suyas = sorted((x for x in botadas if x[2] == e and x[0] > -0.12), reverse=True)[:2]
                if suyas:
                    print(f"   CLIP había botado todas las de {equipo['buscar']}: vuelven {len(suyas)}")
                    notas += [(SIRVEN_MINIMO, i, e) for _, i, _ in suyas]
        cubiertas, ultimo_recurso = {t for _, _, t in notas}, sorted(ultimo_recurso, reverse=True)
        for x in ultimo_recurso:
            if x[2] < len(escenas) and x[2] not in cubiertas:
                # Una sola por cosa nombrada: mejor eso que no mostrar nada
                print("   No hay foto real de esto, uso una que parece de computador:", escenas[x[2]])
                notas.append(x)
                cubiertas.add(x[2])
        if ultimo_recurso:
            print(f"   {len(ultimo_recurso)} parecían hechas en computador")
        # En lo militar, si hay foto real de archivo, no se usa la de banco
        reales = {t for _, i, t in notas if validos[i].get("local") and t < len(escenas)
                  and re.search(r"missile|military|warship|navy|fighter|army|air defense|anti-aircraft", escenas[t].lower())}
        notas = [x for x in notas if x[2] not in reales or validos[x[1]].get("local")]
        notas.sort(reverse=True)
        print(f"CLIP dejó {len(notas)} de {len(validos)} para: {parte['titulo']}"
              f" (quité {ajenas} de lugares sin prueba de ser de {parte['pais']})")
        # Se reparte entre las escenas, para que se vea el bus, los pasajeros y los soldados,
        # y no nueve fotos de lo mismo
        por_tema = {}
        for _, i, t in notas:
            validos[i]["escena"] = t if t < len(escenas) else None
            por_tema.setdefault(t if t < len(escenas) else 99, []).append(i)
        orden = []
        while any(por_tema.values()) and len(orden) < maximo:
            for t in sorted(por_tema):
                if por_tema[t] and len(orden) < maximo:
                    orden.append(por_tema[t].pop(0))
        return orden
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


PAISES_ESCRITOS = {"colombia": "colombia", "brasil": "brasil", "brazil": "brasil", "argentina": "argentina", "england": "inglaterra", "inglaterra": "inglaterra", "spain": "espana",
                   "espana": "espana", "france": "francia", "francia": "francia", "germany": "alemania", "deutschland": "alemania", "alemania": "alemania", "italy": "italia",
                   "italia": "italia", "portugal": "portugal", "mexico": "mexico", "chile": "chile", "peru": "peru", "ecuador": "ecuador", "venezuela": "venezuela",
                   "uruguay": "uruguay", "paraguay": "paraguay", "bolivia": "bolivia", "cuba": "cuba", "russia": "rusia", "rusia": "rusia", "ukraine": "ucrania",
                   "ucrania": "ucrania", "china": "china", "japan": "japon", "japon": "japon", "india": "india", "iran": "iran", "israel": "israel", "poland": "polonia",
                   "turkey": "turquia", "turquia": "turquia", "canada": "canada", "australia": "australia", "iceland": "islandia", "indonesia": "indonesia"}


def ajena_por_escrito(c, parte):
    # Lo que está escrito en la foto (nombre del archivo o etiquetas) dice que es de otra cosa. Devuelve por qué, o vacío si no
    if c.get("persona") or c.get("equipo") or c.get("grupo"):
        return ""
    de_archivo = str(c["id"]).startswith(("wiki", "openverse"))
    escrito = " ".join(palabras_de((str(c["id"]).split(":", 1)[-1] + " " + str(c.get("credito", "")).split(" - ")[0]) if de_archivo else str(c.get("tags") or "")))
    noticia = " ".join(palabras_de(f"{parte['titulo']} {parte['texto']} {parte.get('pais', '')} {parte.get('lugar', '')} " + " ".join(parte.get("escenas") or [])))
    suyos = {v for k, v in PAISES_ESCRITOS.items() if re.search(rf"\b{k}\b", noticia)}
    escritos = {v for k, v in PAISES_ESCRITOS.items() if re.search(rf"\b{k}\b", escrito)}
    deporte = bool(parte.get("equipos")) and not parte["equipos"][0].get("empresa")
    if escritos and not escritos & suyos:
        return "de otro país"
    if deporte and not de_archivo and escritos - suyos:
        return "de otro país"         # los balones con la bandera de Inglaterra en una noticia del América
    if deporte and de_archivo and re.search(r"\b(?:united|city|fc|cf|sc|vs?|versus)\b|\b\d x \d\b", escrito) and not any(es_del_equipo(escrito, e) for e in parte["equipos"]):
        return "de otro equipo"
    if re.search(r"\b(?:misil(?:es)?|bombardeos?|guerra|explosion(?:es)?)\b", noticia) and not re.search(r"\b(?:nasa|espacial|astronautas?|transbordador)\b", noticia) and \
            re.search(r"\b(?:shuttle|nasa|space|spaceship|astronaut|cape canaveral|cartoon|animation|animated|spacex|falcon)\b", escrito):
        return "de cohetes espaciales"
    return ""


FAMOSOS = ("uribe", "petro ", "gustavo petro", "ivan duque", "juan manuel santos", "ernesto samper", "pastrana", "cesar gaviria", "trump", "biden", "obama", "putin",
           "maduro", "hugo chavez", "fidel castro", "zelensk", "milei", "bukele", "bolsonaro", "lula ", "netanyahu", "macron", "pablo escobar")


def revisar_fotos(parte, lista):
    # 1. CLIP descarta las que no son del tema.  2. Groq da el visto bueno final.
    # Gemini no se usa aquí: su cupo se guarda para el guion y la voz
    pais = parte["pais"]
    if es_colombia(pais):
        regla_pais = (
            "Esta es una noticia de COLOMBIA y el televidente es colombiano. Los objetos y lugares "
            "cerrados sirven aunque no se sepa el país: un hospital por dentro, unas monedas, un "
            "celular, un balón. Pero las calles, pueblos, carreteras, paisajes, buses, militares, "
            "policías y multitudes solo sirven si pueden ser de Colombia o de un país latinoamericano "
            "parecido: montaña verde, trópico, pueblo andino. Descarta los que parezcan de Europa, "
            "Estados Unidos, Asia o Medio Oriente, la nieve, los desiertos, los uniformes o banderas "
            "extranjeros y los letreros en otro idioma. Las personas y vehículos con apariencia de Estados "
            "Unidos o Europa tampoco sirven. Sé muy estricto: es mejor aprobar 2 buenas que 6 dudosas. "
            "Si tienes duda del país, descarta. ")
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
        "Lo que el televidente espera ver es: " + "; ".join(parte.get("escenas") or parte["busquedas"]) + ". "
        + (f"El hecho es en {parte['lugar']}: las calles, carreteras, pueblos y paisajes tienen que ser de "
           "ahí o verse como los de esa región, no los de otra parte del mundo. " if parte.get("lugar") else "") +
        {"militar": "La noticia habla de SOLDADOS o militares (uniforme camuflado): descarta toda imagen de policías. ",
           "policia": "La noticia habla de POLICÍAS: descarta toda imagen de soldados con camuflado. "}.get(de_que_uniforme(parte["texto"]), "") +
        "Aprueba solo las que muestren algo de eso. No apruebes fotos generales de ciudades, "
        "paisajes, carros o barcos que no tengan que ver con lo que se cuenta. "
        "Las marcadas como \"foto de archivo de\" son fotos reales de Wikimedia: apruébalas "
        "solo si muestran de verdad a esa persona, institución o lugar, y si ese nombre "
        "aparece en la noticia. "
        "Descarta SIEMPRE lo que no sea real: juguetes, soldaditos de plástico, muñecos, maquetas, dibujos, "
        "videojuegos, futbolines, fútbol americano cuando se habla de fútbol, imágenes hechas por computador y disfraces. "
        "Descarta los retratos o fotos donde una sola persona es la protagonista y se le reconoce la cara, "
        "aunque sean del tema: el televidente se pregunta quién es. "
        "Descarta las que no tengan relación, las que tengan textos o logos grandes, y las "
        "que puedan confundir o parecer de otra noticia. "
        "Descarta SIEMPRE cualquier imagen de presentadores, periodistas, reporteros, "
        "estudios de televisión, personas sentadas en un escritorio mirando a cámara, "
        "personas hablando a cámara o avatares. "
        "Devuelve solo un JSON así: {\"buenas\": [1, 4]}. Si ninguna sirve: {\"buenas\": []}."
    )
    # Un político o un famoso que la noticia no nombra no puede salir ahí (salía Uribe en una de extradiciones)
    dicho_aqui = " ".join(palabras_de(parte["titulo"] + " " + parte["texto"]))
    ajenos = [n for n in FAMOSOS if n not in dicho_aqui]
    fuera = [c for c in lista if not c.get("persona") and str(c["id"]).startswith(("wiki", "openverse"))
             and re.search(r"\b(?:" + "|".join(ajenos) + ")", " ".join(palabras_de(str(c["id"]).split(":", 1)[-1] + " " + str(c.get("credito", "")).split(" - ")[0])))]
    if fuera:
        print("   Personas que la noticia no nombra, fuera:", [str(c["id"])[:60] for c in fuera])
        lista = [c for c in lista if not any(c is x for x in fuera)]
    fuera = [(c, motivo) for c in lista for motivo in [ajena_por_escrito(c, parte)] if motivo]
    if fuera:
        print("   Por lo que dice la foto, fuera:", [f"{str(c['id'])[:45]} ({motivo})" for c, motivo in fuera])
        lista = [c for c in lista if not any(c is x for x, _ in fuera)]
    validos, miniaturas = [], []
    with ThreadPoolExecutor(6) as grupo_bajadas:  # varias a la vez, para no demorarse
        bajadas = list(grupo_bajadas.map(miniatura, lista))
    for c, datos in zip(lista, bajadas):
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
        elegidas, contesto = [], False
        for desde in range(0, len(validos), 9):
            grupo = validos[desde:desde + 9]
            hoja = base64.b64encode(mosaico(miniaturas[desde:desde + 9])).decode()
            datos = preguntar_groq([
                {"type": "text", "text": instrucciones + (
                    f"\n\nLas {len(grupo)} imágenes vienen juntas en una sola hoja; cada una tiene su "
                    "número en un cuadro rojo, arriba a la izquierda. Usa esos números.\n" + "\n".join(
                        f"Imagen {n}: el archivo se llama {c['id'].split(':', 1)[1][:80]}"
                        for n, c in enumerate(grupo, 1) if str(c["id"]).startswith("wiki:")))},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + hoja}}], vista=True)
            if datos is not None:
                contesto = True
                elegidas += numeros_buenos(datos, grupo)
        if contesto:
            print(f"Groq aprobó {len(elegidas)} de {len(validos)} para: {parte['titulo']}")
            # Cada equipo del que se habla tiene que verse: si Groq dejó menos de dos suyas, se completan con las mejores que aprobó CLIP
            for e, equipo in enumerate(parte.get("equipos") or []):
                faltan = (1 if equipo.get("buscar") in LIGAS else 2) - sum(bool(c.get("equipo")) and c.get("origen") == e for c in elegidas)
                if not equipo.get("empresa") and faltan > 0:
                    suyas = [c for c in validos if c.get("equipo") and c.get("origen") == e and not any(c is x for x in elegidas)][:faltan]
                    if suyas:
                        print(f"   Dejo {len(suyas)} de {equipo['buscar']}, que tiene que verse")
                        elegidas += suyas
            for e in parte.get("grupos", {}):
                if not any(c.get("grupo") and c.get("origen") == e for c in elegidas):
                    elegidas += [c for c in validos if c.get("grupo") and c.get("origen") == e][:2]
            return elegidas
    if mejores is not None:
        print("Groq no pudo; uso las que aprobó CLIP:", parte["titulo"])
        return validos[:7]      # CLIP es menos exigente: solo las mejores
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


MAX_POR_NOTICIA = 80


def buscar_fotos(terminos, vistos, por_fuente, fuentes=("video", "foto", "openverse")):
    lista = []
    for termino in terminos:
        for tipo in fuentes:
            opciones = (candidatos_openverse(termino) if tipo == "openverse" else
                        candidatos_wiki_video(termino) if tipo == "wikivideo" else
                        candidatos_pexels(termino) if tipo == "pexels" else
                        candidatos_wiki_tema(termino) if tipo == "wiki" else candidatos(tipo, termino))
            agregados = 0
            for c in opciones:
                clave = (c["tipo"], c["id"])
                if clave in usados or clave in vistos:
                    continue
                lista.append({**c, "local": tipo in ("wiki", "wikivideo")})
                vistos.add(clave)
                agregados += 1
                if agregados == por_fuente:
                    break
    return lista[:MAX_POR_NOTICIA]


# A qué se dedica cada quién: sirve para no confundir a dos personas que se llaman igual
quien_es = {}       # nombre -> comienzo de su artículo de Wikipedia
OFICIOS = {
    "medico": r"medic[oa]s?\b|neurociruj|ciruj|psiquiatr|psicolog|enfermer|doctor[a]?\b|cardiolog|physician|surgeon|doctor|psychiatrist|nurse",
    "deporte": r"futbolista|\bfutbol|delanter|mediocamp|volante|arquero|portero|entrenador|tecnico del|ciclista|tenista|atleta|boxeador|jugador|piloto|"
               r"footballer|player|coach|cyclist|athlete|boxer|driver|calciatore|jogador|fussball",
    "politica": r"president|ministr|canciller|senador|congresista|representante a la camara|diputad|alcald|gobernador|concejal|politic|embajador|diplomatic|"
                r"candidat|secretari[oa] (?:general|de)|politician|minister|mayor of|governor|diplomat|canciller",
    "justicia": r"abogad|juez|jueza|magistrad|fiscal|procurador|lawyer|judge|prosecutor|jurist",
    "arte": r"actor|actriz|cantante|music[oa]\b|director de cine|escritor|pintor|modelo|presentador|actress|singer|musician|writer|painter|artist",
    "armas": r"militar|general del|coronel|teniente|soldado|policia|guerriller|narcotrafic|cabecilla|disiden|comandante|military|officer|army",
    "empresa": r"empresari|director ejecutivo|\bceo\b|banquer|dirigente|accionista|fundador|businessman|executive|entrepreneur|founder",
    "ciencia": r"cientific|fisic[oa]\b|quimic[oa]\b|biolog|astronom|investigador|profesor|economista|ingenier|scientist|physicist|professor|economist|engineer",
}
PARECIDOS = ({"deporte", "empresa"}, {"politica", "justicia"}, {"politica", "armas"}, {"politica", "empresa"}, {"politica", "ciencia"}, {"medico", "ciencia"},
             {"medico", "politica"}, {"empresa", "ciencia"}, {"politica", "arte"}, {"politica", "deporte"}, {"empresa", "justicia"}, {"ciencia", "arte"})


def oficios_en(texto):
    return {o for o, r in OFICIOS.items() if re.search(r"\b(?:ex)?-?(?:" + r + ")", sin_tildes(texto))}


def es_otra_persona(nombre, lo_que_se_sabe):
    # El neurocirujano Leopoldo Luque no es el futbolista Leopoldo Luque: si los oficios no cuadran, no se usa ninguna foto de ese nombre
    noticia, articulo = oficios_en(lo_que_se_sabe), oficios_en(quien_es.get(nombre, ""))
    return bool(noticia and articulo) and not any(a == b or {a, b} in PARECIDOS for a in noticia for b in articulo)


def fotos_de_persona(nombre, pista, cargo=""):
    """Todas las fuentes libres para una persona, de la más segura a la menos."""
    global openverse_personas
    lista = foto_propia(nombre)
    if lista:
        return [{**c, "persona": nombre} for c in lista]
    lista = foto_de_wikipedia(nombre, pista)
    # Hay pueblos y estaciones que se llaman como una persona: por el técnico Lucas González salió una iglesia
    if re.search(r"\b(?:es|fue|is|was|e|est|ist) (?:una?|la|el|the|an?|uma?|une?|eine?) (?:\w+ ){0,3}?(?:localidad|municipio|comuna|pueblo|ciudad|distrito|barrio|estacion|aldea|"
                 r"parroquia|corregimiento|vereda|calle|escuela|town|village|municipality|city|station|district|neighborhood)\b", sin_tildes(quien_es.get(nombre, ""))[:300]) or \
            any(re.search(r"\b(?:parroquia|iglesia|capilla|catedral|templo|church|plaza|calle|estacion|station|mapa|map|escudo)\b", " ".join(palabras_de(str(c["id"])))) for c in lista):
        print(f"   OJO: el {nombre} de Wikipedia no es una persona, no uso esa foto:", [str(c["id"])[:60] for c in lista])
        lista = []
        quien_es.pop(nombre, None)
    # Primero manda el cargo que dice la noticia; la pista de la IA solo si no hay cargo
    if es_otra_persona(nombre, cargo if oficios_en(cargo) else f"{cargo} {pista}"):
        print(f"   OJO: el {nombre} de Wikipedia es otra persona ({quien_es[nombre][:90]}...): no uso esas fotos")
        return []
    if not lista:
        lista += foto_de_wikidata(nombre, pista)
    lista += [x for x in candidatos_wiki(f'"{nombre}"') if nombre_completo_en(nombre, x["id"])]
    if not lista:
        # Fotos oficiales publicadas con licencia libre (muchas presidencias y ministerios usan Flickr)
        # Openverse sin clave deja unas 5 búsquedas por hora: máximo 2 para personas, las demás son para los equipos
        if openverse_personas >= 2:
            return lista
        openverse_personas += 1
        lista += [x for x in candidatos_openverse(nombre) if nombre_completo_en(nombre, x.get("credito", "").split(" - ")[0])]
    if not lista and len(nombre.split()) > 1:
        lista += [x for x in candidatos_wiki(nombre) if nombre_completo_en(nombre, x["id"])]
    if not lista:
        print(f"   Sin foto de {nombre}: Wikipedia, Wikidata y Commons ({len(candidatos_wiki(nombre))} archivos vistos)")
    return [{**c, "persona": nombre} for c in lista]


def nombre_completo_en(nombre, texto):
    # Nombre y un apellido tienen que estar en el título del archivo
    claves, titulo = [w for w in palabras_de(nombre) if len(w) > 2], palabras_de(texto)
    return bool(claves) and claves[0] in titulo and (len(claves) == 1 or any(w in titulo for w in claves[1:]))


def foto_propia(nombre):
    # Carpeta "personas" del proyecto: ahí se pueden guardar fotos oficiales, con el nombre de la persona
    if not os.path.isdir("personas"):
        return []
    for archivo in sorted(os.listdir("personas")):
        base, extension = os.path.splitext(archivo)
        if extension.lower() in (".jpg", ".jpeg", ".png") and palabras_de(base.split("(")[0]) == palabras_de(nombre):
            fuente_foto = re.search(r"\((.+)\)", base)
            return [{"tipo": "foto", "id": "propia:" + archivo, "enlace": os.path.join("personas", archivo),
                     "mini": None, "pequeno": None, "oficial": fuente_foto.group(1) if fuente_foto else "",
                     "credito": f"{nombre} - {fuente_foto.group(1) if fuente_foto else 'Archivo'} - foto oficial - "}]
    return []


def foto_de_wikidata(nombre, pista):
    # Wikidata tiene foto de mucha gente que no tiene artículo en español
    try:
        r = pedir_wiki("https://www.wikidata.org/w/api.php", {
            "action": "wbsearchentities", "search": nombre, "language": "es", "uselang": "es", "format": "json", "limit": 5})
        iguales = [x["id"] for x in r.json().get("search", [])
                   if palabras_de(x.get("label", "")) == palabras_de(nombre)] if r.status_code == 200 else []
        if not iguales:
            return []
        r = pedir_wiki("https://www.wikidata.org/w/api.php", {
            "action": "wbgetentities", "ids": "|".join(iguales), "props": "claims", "format": "json"})
        fotos = []
        for ficha in r.json().get("entities", {}).values():
            hechos = ficha.get("claims", {})
            es_persona = any(h.get("mainsnak", {}).get("datavalue", {}).get("value", {}).get("id") == "Q5"
                             for h in hechos.get("P31", []))
            muerta = bool(hechos.get("P570"))
            foto = (hechos.get("P18") or [{}])[0].get("mainsnak", {}).get("datavalue", {}).get("value")
            if es_persona and not muerta:
                fotos.append(foto)
        if len(fotos) != 1 or not fotos[0]:
            return []  # varias personas vivas con el mismo nombre: mejor ninguna
        return [{"tipo": "foto", "id": "wiki:" + fotos[0], "mini": None, "pequeno": None,
                 "enlace": "https://commons.wikimedia.org/wiki/Special:FilePath/"
                           + requests.utils.quote(fotos[0]) + "?width=1600",
                 "credito": f"{fotos[0]} - autor y licencia en https://commons.wikimedia.org/wiki/File:"
                            + fotos[0].replace(" ", "_")}]
    except Exception as error:
        print("Error buscando en Wikidata", nombre, type(error).__name__)
        return []


# Lo que se muestra de cada tema cuando no hay fotos del hecho: (lo que se ve, búsqueda)
GENERALES = {
    "salud": (("doctors and nurses working in a hospital", "doctors hospital"), ("scientist with a microscope in a medical laboratory", "laboratory microscope"),
              ("medical test tubes and samples in a laboratory", "medical laboratory"), ("a hospital hallway or patient room", "hospital room")),
    "economia": (("a person paying with a credit card", "credit card payment"), ("banknotes and coins being counted", "money counting"),
                 ("people working in a bank office", "bank office"), ("a financial chart on a screen", "stock market chart")),
    "ciencia": (("scientists working in a laboratory", "scientists laboratory"), ("a telescope or astronomical observatory", "observatory telescope"),
                ("a researcher taking samples in nature", "researcher field work")),
    "tecnologia": (("computer servers in a data center", "data center servers"), ("a person using a smartphone", "smartphone hands"),
                   ("electronic circuit board close-up", "circuit board"), ("programmers working with computers", "programmer computer")),
}


def material_de_parte(parte, segundos=30):
    if parte.get("protagonista"):
        print("Protagonista que se tiene que ver:", parte["escenas"][len(parte.get("equipos") or [])])
    print(f"--- {parte['titulo']} | personas: {parte['personajes']} | escenas: {parte['palabras']} | lugar: {parte['lugar']}")
    seguras, dudosas, vistos = [], [], set()
    for nombre in parte["personajes"]:
        agregados = 0
        candidatas, de_equipo = fotos_de_persona(nombre, parte["pistas"].get(nombre, ""), parte["cargos"].get(nombre, "")), set()
        alias = nombre_por_alias(nombre, parte["texto"])
        if alias and not candidatas:
            candidatas = [{**x, "persona": nombre} for x in fotos_de_persona(alias, parte["pistas"].get(nombre, ""), parte["cargos"].get(nombre, ""))]
            print(f"   {nombre} se busca como {alias}: {len(candidatas)} fotos")
        if parte.get("equipos") and not parte["equipos"][0].get("empresa"):
            con_equipo = foto_de_jugador(nombre, parte["equipos"])
            de_equipo = {x["id"] for x in con_equipo}
            candidatas = con_equipo + [x for x in candidatas if x["id"] not in de_equipo]
            # La foto del artículo de Wikipedia de un futbolista es de él aunque se llame con una palabra
            if len(nombre.split()) == 1 and not con_equipo and candidatas and "fut" in sin_tildes(parte["pistas"].get(nombre, "") + parte["cargos"].get(nombre, "") + " fut"):
                titulo = " ".join(palabras_de(str(candidatas[0]["id"])))
                if sin_tildes(nombre) in titulo:
                    de_equipo = {candidatas[0]["id"]}
        for c in candidatas:
            clave = (c["tipo"], c["id"])
            if clave in vistos or agregados == 4:
                continue
            if c["id"] in de_equipo:
                seguras.append(c)
                vistos.add(clave)
                agregados += 1
                continue
            # Con una sola palabra (Pitbull) puede salir otra cosa (un perro): esas se revisan
            (seguras if len(nombre.split()) > 1 else dudosas).append(c)
            vistos.add(clave)
            agregados += 1
    print("   Con foto:", sorted({c["persona"] for c in seguras + dudosas}))
    # Para cada cosa que se nombra: fotos reales de archivo con su nombre, y banco de imágenes
    lista = []
    for e, equipo in enumerate(parte.get("equipos") or []):
        del_equipo = fotos_de_equipo(equipo, vistos, parte["texto"])
        print(f"   {'Empresa' if equipo.get('empresa') else 'Equipo'} {equipo['buscar']}: {len(del_equipo)} fotos o videos reales")
        lista += [{**x, "origen": e, "equipo": True} for x in del_equipo]
    for e, (archivo, stock) in enumerate(zip(parte["archivo"], parte["busquedas"])):
        if e < len(parte.get("equipos") or []):
            continue
        if e in parte.get("grupos", {}):
            del_grupo = fotos_de_grupo(parte["grupos"][e], vistos)
            print(f"   Grupo armado {parte['grupos'][e]}: {len(del_grupo)} fotos reales")
            lista += [{**x, "origen": e} for x in del_grupo]
            continue      # de los bancos de imágenes no: ahí saldrían soldados de otra parte
        reales, palabras_busqueda = [], archivo.split()
        nombre_propio = parte["palabras"][e] if e < len(parte["palabras"]) else ""
        if nombre_propio[:1].isupper() and len(nombre_propio) > 4:
            for c in foto_de_wikipedia(nombre_propio, " ".join(palabras_busqueda[-1:])):
                if (c["tipo"], c["id"]) not in vistos:
                    vistos.add((c["tipo"], c["id"]))
                    reales.append({k: v for k, v in c.items() if k != "persona"} | {"mini": c["enlace"], "local": True})
        # Soldados y policías: fotos reales de los de ese país, que en los bancos de imágenes casi no hay
        uniforme = de_que_uniforme(nombre_propio) or de_que_uniforme(parte["escenas"][e])
        if uniforme:
            aqui = es_colombia(parte["pais"])
            terminos = {"militar": ["Colombian Army soldiers", "Ejército Nacional de Colombia soldados", "Colombian soldiers"] if aqui else [f"{parte['pais']} army soldiers"],
                        "policia": ["Policía Nacional de Colombia", "Colombian National Police"] if aqui else [f"{parte['pais']} police officers"]}[uniforme]
            for termino in terminos:
                if len(reales) < 6:
                    reales += buscar_fotos([termino], vistos, 4, ("wiki",))
        if es_colombia(parte["pais"]) and re.search(r"\b(?:doctor|physician|nurse|surgeon|hospital|medical|clinic|patient)s?\b", parte["escenas"][e].lower()):
            # Médicos y hospitales de Colombia
            reales += buscar_fotos(["médicos Colombia", "hospital Colombia"], vistos, 3, ("wiki",))
        # Si con todas las palabras no hay nada en el archivo, se intenta con menos
        while palabras_busqueda and len(reales) < 3:
            reales += buscar_fotos([" ".join(palabras_busqueda)], vistos, 4, ("wiki", "wikivideo"))
            palabras_busqueda = palabras_busqueda[:-1]
            if len(palabras_busqueda) < 2:
                break
        encontradas = reales + \
            buscar_fotos([stock], vistos, 5 if e == len(parte.get("equipos") or []) and parte.get("protagonista") else 2, ("video", "foto", "pexels"))
        if e < 5 and parte["pais"].lower() not in stock.lower():
            encontradas += buscar_fotos([f"{parte['pais']} {stock}"], vistos, 2, ("video", "foto", "pexels"))
        lista += [{**c, "origen": e} for c in encontradas]
    aprobados = seguras + revisar_fotos(parte, dudosas + lista)
    for e, grupo in parte.get("grupos", {}).items():
        if not any(x.get("escena") == e for x in aprobados):
            bandera = bandera_de_grupo(grupo, vistos)
            print(f"   {grupo}: ninguna foto sirvió, uso su bandera" if bandera else f"   {grupo}: no hay foto ni bandera libre")
            aprobados += [{**x, "escena": e} for x in bandera]
    if len(aprobados) < 7 and parte["escenas"]:
        print("Pocas imágenes: busco más")
        mas = buscar_fotos(parte["escenas"], vistos, 3, ("video", "foto"))
        aprobados += revisar_fotos(parte, mas)
    generales = GENERALES.get(seccion_de(parte))
    if len(aprobados) < 4 and generales and not parte.get("palabra"):
        # Quedó casi sin imágenes: fotos reales del tema, que no dicen ser de ningún sitio (un laboratorio, un banco, billetes)
        lista = [{**x, "origen": e} for e, (_, stock) in enumerate(generales) for x in buscar_fotos([stock], vistos, 3, ("video", "foto", "pexels"))]
        ficha = {**parte, "escenas": [v for v, _ in generales], "palabras": [""] * len(generales), "archivo": [""] * len(generales),
                 "busquedas": [b for _, b in generales], "protagonista": False, "sin_pais": True}
        nuevas = revisar_fotos(ficha, lista)[:6]
        print(f"   Casi sin fotos: agrego {len(nuevas)} del tema")
        aprobados += [{**x, "escena": None} for x in nuevas]
    time.sleep(3)
    return aprobados


def descargar(enlace, nombre):
    if enlace.startswith("personas" + os.sep):
        Image.open(enlace).convert("RGB").save(nombre, quality=94)
        return nombre
    try:
        r = requests.get(enlace, headers=CABECERA, timeout=180)
        if r.status_code == 200 and len(r.content) > 1000:
            with open(nombre, "wb") as archivo:
                archivo.write(r.content)
            return nombre
    except Exception as error:
        print("Error descargando:", error)
    return None


ultimo_credito = ""


def foto_sirve(archivo):
    try:
        with Image.open(archivo) as foto:
            foto = ImageOps.exif_transpose(foto)      # las del celular vienen acostadas: Zelenski salió de lado
            if foto.mode in ("RGBA", "LA", "PA") or "transparency" in foto.info:
                # Recortada sin fondo: al volverla JPG salían rayas de colores
                foto = foto.convert("RGBA")
                fondo = Image.new("RGBA", foto.size, (*AZUL_TINTA, 255))
                foto = Image.alpha_composite(fondo, foto)
            foto.convert("RGB").save(archivo, "JPEG", quality=93)
        return True
    except Exception:
        return False


huellas_usadas = []


def ya_salio(archivo):
    # La misma foto puede venir de dos sitios con otro nombre o tamaño: se compara el dibujo
    with Image.open(archivo) as foto:
        chica = list(foto.convert("L").resize((17, 16), Image.LANCZOS).tobytes())
    huella = [chica[f * 17 + x] > chica[f * 17 + x + 1] for f in range(16) for x in range(16)]
    if any(sum(a != b for a, b in zip(huella, otra)) <= 22 for otra in huellas_usadas):
        return True
    huellas_usadas.append(huella)
    return False


def bajar(numero, c):
    global ultimo_credito
    ultimo_credito = c.get("credito", "")
    usados.add((c["tipo"], c["id"]))
    extension = ".mp4" if c["tipo"] == "video" else ".jpg"
    try:
        archivo = descargar(c["enlace"], f"material_{numero:03d}{extension}")
        if archivo and (not video_sirve(archivo) if c["tipo"] == "video" else not foto_sirve(archivo)):
            print("Archivo dañado, uso otro:", c["id"])
            archivo = None
        elif archivo and c["tipo"] == "foto" and ya_salio(archivo):
            print("Esa foto ya salió, uso otra:", c["id"])
            archivo = None
    except Exception as error:
        print("No sirvió", c["id"], type(error).__name__)
        archivo = None
    if archivo and c.get("credito") and c["credito"] not in creditos:
        creditos.append(c["credito"])
    return archivo


NOMINATIM = "https://nominatim.openstreetmap.org/search"
MOSAICO_MAPA = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
mapas_hechos = 0


def buscar_lugar(texto):
    time.sleep(1.2)  # el servicio es gratis y pide máximo una pregunta por segundo
    r = requests.get(NOMINATIM, headers=CABECERA, timeout=30,
                     params={"q": texto, "format": "json", "limit": 1, "accept-language": "es"})
    datos = r.json() if r.status_code == 200 else []
    if not datos:
        return None
    sur, norte, oeste, este = [float(v) for v in datos[0]["boundingbox"]]
    return float(datos[0]["lat"]), float(datos[0]["lon"]), max(norte - sur, este - oeste)


def pedazo_de_mapa(lat, lon, z, ancho, alto):
    # Une los cuadritos del mapa para que el punto quede en el centro
    n = 2 ** z
    x = (lon + 180) / 360 * n * 256
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n * 256
    x0, y0 = x - ancho / 2, y - alto / 2
    lienzo = Image.new("RGB", (ancho, alto), (170, 211, 223))
    for cx in range(int(x0 // 256), int((x0 + ancho) // 256) + 1):
        for cy in range(int(y0 // 256), int((y0 + alto) // 256) + 1):
            if not 0 <= cy < n:
                continue
            clave = ("mapa", z, cx % n, cy)
            if clave not in cache:
                r = requests.get(MOSAICO_MAPA.format(z=z, x=cx % n, y=cy), headers=CABECERA, timeout=30)
                r.raise_for_status()
                cache[clave] = r.content
            cuadro = Image.open(io.BytesIO(cache[clave])).convert("RGB")
            lienzo.paste(cuadro, (int(cx * 256 - x0), int(cy * 256 - y0)))
    return lienzo


def crear_mapa(lugar, nombre, letrero=True):
    # Mapa del sitio de la noticia, con un punto rojo, y un recuadro con el país
    global mapas_hechos
    partes_lugar = [p.strip() for p in lugar.split(",") if p.strip()]
    if len(partes_lugar) < 2:
        return None
    try:
        # Si no encuentra el pueblo exacto, prueba con el sitio más grande que le sigue
        for desde in range(len(partes_lugar) - 1):
            punto = buscar_lugar(", ".join(partes_lugar[desde:]))
            if punto:
                break
        if not punto:
            return None
        lat, lon, tamano = punto
        z = 5 if tamano > 8 else 6 if tamano > 3 else 8 if tamano > 0.8 else 9
        mapa = pedazo_de_mapa(lat, lon, z, 960, 540).resize((1920, 1080), Image.LANCZOS)
        d = ImageDraw.Draw(mapa, "RGBA")
        for radio, opaco in ((95, 45), (62, 80)):
            d.ellipse([960 - radio, 540 - radio, 960 + radio, 540 + radio], fill=(*ROJO, opaco))
        d.polygon([(960, 540), (928, 478), (992, 478)], fill=ROJO)
        d.ellipse([918, 410, 1002, 494], fill=ROJO, outline=BLANCO, width=5)
        d.ellipse([943, 435, 977, 469], fill=BLANCO)
        f1, f2 = ImageFont.truetype(ruta_fuente("titular"), 58), ImageFont.truetype(ruta_fuente("texto"), 32)
        titulo, resto = partes_lugar[desde].upper(), ", ".join(partes_lugar[desde + 1:])
        w = max(d.textlength(titulo, font=f1), d.textlength(resto, font=f2)) + 60
        x = 1040 if 1040 + w < 1880 else 1880 - w
        if letrero:
            y = 560 if x + w > 1400 else 390      # si es largo va debajo del punto: arriba lo tapaba el recuadro del país
            d.rectangle([x, y, x + w, y + 130], fill=(*AZUL_NOCHE, 235))
            d.rectangle([x, y, x + 8, y + 130], fill=ROJO)
            d.text((x + 30, y + 6), titulo, font=f1, fill=BLANCO)
            d.text((x + 32, y + 80), resto, font=f2, fill=GRIS_CLARO)
        pais = buscar_lugar(partes_lugar[-1]) if letrero else None
        if pais and z > 5 and letrero:
            zp = max(2, min(6, int(math.log2(360 / max(pais[2], 1) * 400 / 256))))
            chico = pedazo_de_mapa(pais[0], pais[1], zp, 400, 400)
            n = 2 ** zp * 256

            def pos(la, lo):
                return (lo + 180) / 360 * n, (1 - math.asinh(math.tan(math.radians(la))) / math.pi) / 2 * n
            (a, b), (e, g) = pos(lat, lon), pos(pais[0], pais[1])
            px, py = 200 + a - e, 200 + b - g
            if 0 < px < 400 and 0 < py < 400:
                dc = ImageDraw.Draw(chico)
                dc.ellipse([px - 11, py - 11, px + 11, py + 11], fill=ROJO, outline=BLANCO, width=3)
                mapa.paste(chico, (1420, 90))
                d.rectangle([1414, 84, 1825, 495], outline=BLANCO, width=6)
        d.text((1600, 820), "© OpenStreetMap", font=ImageFont.truetype(ruta_fuente("texto"), 22), fill=(60, 60, 60))
        mapa.save(nombre, quality=93)
        mapas_hechos += 1
        print("Mapa de", ", ".join(partes_lugar[desde:]))
        return nombre
    except Exception as error:
        print("No pude hacer el mapa de", lugar, type(error).__name__, str(error)[:120])
        return None


def con_letrero(capa, nombre, cargo, salida, pais=""):
    # Letrero con el nombre y el cargo, encima del titular
    img = Image.open(capa).convert("RGBA")
    d = ImageDraw.Draw(img)
    f1, f2 = ImageFont.truetype(ruta_fuente("titular"), 44), ImageFont.truetype(ruta_fuente("texto"), 27)
    w = int(max(d.textlength(nombre, font=f1), d.textlength(cargo, font=f2))) + 64
    bandera = imagen_bandera(pais) if len(pais) == 2 else None
    alto = 108 if cargo else 70
    y = 790 - alto
    d.rectangle([96, y, 96 + w, y + alto], fill=(*AZUL_NOCHE, 238))
    d.rectangle([96, y, 104, y + alto], fill=ROJO)
    d.text((126, y + 6), nombre, font=f1, fill=BLANCO)
    if cargo:
        d.text((128, y + 64), cargo, font=f2, fill=GRIS_CLARO)
    if bandera:
        b = bandera.resize((int(alto * bandera.width / bandera.height), alto), Image.LANCZOS)
        img.paste(b, (96 + w, y))
    img.save(salida)
    return salida


def texto_credito(credito):
    # Crédito pequeño de la foto, arriba a la izquierda, mientras se ve
    partes_credito = credito.split(" - ")
    if "foto oficial" in credito:
        partes_credito = []
    if "openstreetmap" in credito or len(partes_credito) < 3:
        texto = "Foto: " + (credito.split(" - ")[1] if "foto oficial" in credito else "Wikimedia Commons")
    else:
        sitio = "Openverse" if partes_credito[2].startswith("CC ") and "commons.wikimedia" not in credito else "Wikimedia Commons"
        texto = f"Foto: {partes_credito[-3][:45]} / {sitio} ({partes_credito[-2][:18]})"
    return texto


def con_credito(capa, credito, salida):
    # Chiquito y medio transparente, a un lado, solo mientras se ve esa foto (Carlos, 30 de diciembre)
    texto = texto_credito(credito)
    img = Image.open(capa).convert("RGBA")
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(ruta_fuente("texto"), 17)
    w = d.textlength(texto, font=f)
    d.text((ANCHO - 23 - w, 19), texto, font=f, fill=(0, 0, 0, 120))      # sombra, para que se lea sobre fotos claras
    d.text((ANCHO - 24 - w, 18), texto, font=f, fill=(255, 255, 255, 165))
    img.save(salida)
    return salida


def imagen_bandera(codigo):
    # Banderas de dominio público (flagcdn.com)
    clave = ("bandera", codigo.lower())
    if clave not in cache:
        cache[clave] = None
        try:
            r = requests.get(f"https://flagcdn.com/w1280/{codigo.lower()}.png", headers=CABECERA, timeout=30)
            if r.status_code == 200:
                cache[clave] = Image.open(io.BytesIO(r.content)).convert("RGB")
        except Exception as error:
            print("No pude bajar la bandera", codigo, type(error).__name__)
    return cache[clave]


def toma_bandera(codigo, salida):
    # La bandera ondeada, sobre fondo oscuro
    np = _numpy()
    bandera = imagen_bandera(codigo)
    if bandera is None:
        return None
    ancho, alto = 1240, 720
    if bandera.width / bandera.height < ancho / alto:
        ancho = int(alto * bandera.width / bandera.height)
    pixeles = np.asarray(bandera.resize((ancho, alto), Image.LANCZOS)).astype(np.float32)
    x = np.arange(ancho)
    onda = 24 * np.sin(2 * np.pi * x / ancho * 1.6) * (0.3 + 0.7 * x / ancho)
    luz = 0.88 + 0.16 * np.cos(2 * np.pi * x / ancho * 1.6 - 0.5)
    lienzo = Image.new("RGB", (ANCHO, ALTO), AZUL_NOCHE)
    d = ImageDraw.Draw(lienzo)
    for y in range(ALTO):
        d.line([(0, y), (ANCHO, y)], fill=tuple(int(a + (b - a) * y / ALTO) for a, b in zip((38, 40, 48), AZUL_NOCHE)))
    base = np.asarray(lienzo).copy()
    x0, y0 = (ANCHO - ancho) // 2, 70
    for k in range(ancho):
        arriba = int(y0 + 24 + onda[k])
        base[arriba:arriba + alto, x0 + k] = np.clip(pixeles[:, k] * luz[k], 0, 255)
    Image.fromarray(base).save(salida, quality=95)
    return salida


def bandera_de(parte, salida):
    # La bandera del país de la noticia (Colombia, o el primer país que nombra)
    codigo = "co" if es_colombia(parte["pais"]) else str((parte["banderas"] or [{}])[0].get("codigo") or "")
    archivo = toma_bandera(codigo, salida) if len(codigo) == 2 else None
    return archivo or globo_dorado(salida)


def globo_dorado(salida):
    # Sin ninguna foto y sin bandera: el globo dorado del noticiero, nunca una pantalla negra
    if "dibujar_globo_puntos" not in globals():
        return None
    img = degradado_h(ANCHO, ALTO, GRAFITO, CARBON).convert("RGBA")
    globo = Image.new("RGBA", (ANCHO * 2, ALTO * 2), (0, 0, 0, 0))
    dibujar_globo_puntos(globo, 960, 460, 360, 40, ORO, 2)
    img.alpha_composite(globo.resize((ANCHO, ALTO), Image.LANCZOS))
    img.convert("RGB").save(salida, quality=95)
    return salida


def momento_de(nombre, parte, segundo, antes, inicio, largo):
    # En qué segundo de la voz se nombra esa persona o ese lugar (None si no se nombra)
    texto, claves = palabras_de(parte["texto"]), [w for w in palabras_de(nombre) if len(w) > 2]
    primeras = []
    for buscado in [claves] + ([claves[-1:]] if claves and len(claves[-1]) > 3 else []):
        primeras += [n for n in range(len(texto) - len(buscado) + 1 if buscado else 0) if texto[n:n + len(buscado)] == buscado][:1]
    if not primeras:
        return None
    n = min(primeras)       # la primera vez que se nombra, con nombre completo o solo el apellido
    # El segundo exacto en que se dice la palabra, no el de la pausa de antes
    return segundo.exacto(antes + n) if segundo else inicio + largo * n / max(1, len(texto))


sin_foto = []


def planear_tomas(indice, parte, aprobados, cantidad, segundo, antes, inicio, largo):
    # Cada persona sale cuando la nombran, y el mapa cuando dicen el lugar
    plan, vistas = {}, set()
    momentos = parte["momentos"] = {}      # en qué segundo de la noticia se nombra lo de cada toma

    def poner(momento, cosa):
        k = 0 if momento is None else int((momento - inicio) / (largo / cantidad))
        k = min(cantidad - 1, max(0, k))
        for salto in range(cantidad):
            for opcion in (k + salto, k - salto):
                if 0 <= opcion < cantidad and opcion not in plan:
                    plan[opcion] = cosa
                    if momento is not None:
                        momentos[opcion] = max(0.0, momento - inicio)
                    return
    # Los equipos de los que se habla tienen su puesto apartado: antes el mapa, las personas y las banderas los dejaban por fuera
    con_foto = {c.get("escena") for c in aprobados if c.get("equipo") and not c.get("persona") and (c["tipo"], c["id"]) not in usados}
    apartados = sum(e in con_foto for e, x in enumerate(parte.get("equipos") or []) if not x.get("empresa") and x.get("buscar") not in LIGAS)
    apartados = min(apartados, max(1, cantidad // 2)) if cantidad > 1 else 0
    gente = len({c["persona"] for c in aprobados if c.get("persona") and (c["tipo"], c["id"]) not in usados})
    if parte.get("lugar") and cantidad > 1 and (not apartados or cantidad - apartados > gente):
        mapa = crear_mapa(parte["lugar"], f"mapa_{indice:02d}.jpg")
        if mapa:
            sitio = parte["lugar"].split(",")[0]
            poner(momento_de(sitio, parte, segundo, antes, inicio, largo), mapa)
    for c in aprobados:
        if c.get("persona") and c["persona"] not in vistas and (c["tipo"], c["id"]) not in usados and len(plan) < cantidad - max(apartados, cantidad > 3):
            vistas.add(c["persona"])
            poner(momento_de(c["persona"], parte, segundo, antes, inicio, largo), c)
    # Personas sin foto libre: nada de muñequitos con el nombre (Carlos los quitó el 22 de diciembre); sigue la imagen de la noticia
    for nombre, cargo in parte.get("cargos", {}).items():
        if nombre not in vistas and nombre in parte["personajes"]:
            print("Sin foto libre, sigue la imagen de la noticia:", nombre)
            sin_foto.append(f"{nombre} ({cargo})")
    # De quién trata la noticia (está en el titular): se le pone una segunda foto si nadie más se nombra enseguida
    for quien in [x for x in vistas if palabras_de(x)[-1] in palabras_de(parte["titulo"])]:
        otra = next((c for c in aprobados if c.get("persona") == quien and (c["tipo"], c["id"]) not in usados
                     and not any(c is x for x in plan.values())), None)
        cuando = next((momentos[k] for k, x in plan.items() if isinstance(x, dict) and x.get("persona") == quien and k in momentos), None)
        if otra and cuando is not None and cuando + 7 < largo and len(plan) < cantidad - max(apartados, 1) and not any(cuando < m < cuando + 7 for m in momentos.values()):
            poner(inicio + cuando + 4, otra)
    for n, b in enumerate(parte.get("banderas") or []):
        if len(plan) < cantidad - max(apartados, 1):
            archivo = toma_bandera(str(b["codigo"]), f"bandera_{indice:02d}_{n}.jpg")
            if archivo:
                poner(momento_de(str(b.get("palabra") or ""), parte, segundo, antes, inicio, largo), archivo)
    # Lo demás que se nombra (soldados, indígenas, buses, carreteras) sale cuando se dice
    for e, palabra in enumerate(parte.get("palabras") or []):
        if len(plan) >= cantidad:
            break
        for c in aprobados:
            if c.get("escena") == e and not c.get("persona") and (c["tipo"], c["id"]) not in usados:
                if apartados and not c.get("local"):
                    # En deportes, antes que un estadio o unos balones de cualquier parte, otra foto de los equipos de la noticia
                    c = next((x for x in aprobados if x.get("equipo") and not x.get("persona") and (x["tipo"], x["id"]) not in usados
                              and not any(x is y for y in plan.values()) and isinstance(x.get("origen"), int)
                              and parte["equipos"][x["origen"]].get("buscar") not in LIGAS), c)
                poner(momento_de(palabra, parte, segundo, antes, inicio, largo) if palabra else None, c)
                break
    return plan


BANDERA_DURA = 2.5       # segundos, como mucho


def es_bandera(archivo):
    return isinstance(archivo, str) and os.path.basename(archivo).startswith("bandera")


def banderas_cortas(plan, duraciones, sobran):
    # La bandera se ve un momento y ya. Lo que le sobra es para otra foto de la noticia; si no quedan, para la imagen de antes
    nuevo, tiempos, duraciones = {}, [], list(duraciones)
    for k in range(len(duraciones)):
        dura = duraciones[k]
        if es_bandera(plan.get(k)) and dura > BANDERA_DURA + 0.5:
            resto = dura - BANDERA_DURA
            if sobran > 0 and resto >= 1.5:
                nuevo[len(tiempos)] = plan[k]
                tiempos += [BANDERA_DURA, resto]
                sobran -= 1
                continue
            if tiempos:
                tiempos[-1] += resto
                dura = BANDERA_DURA
            elif k + 1 < len(duraciones):
                duraciones[k + 1] += resto      # abre la noticia: la siguiente entra antes
                dura = BANDERA_DURA
        if k in plan:
            nuevo[len(tiempos)] = plan[k]
        tiempos.append(dura)
    return nuevo, tiempos


def al_nombrarse(plan, momentos, cantidad, largo):
    # Las tomas no duran todas lo mismo: cada persona, lugar o cosa entra en el momento exacto en que la nombran, nunca antes.
    # Devuelve el plan con las tomas en su nuevo puesto, y cuánto dura cada una
    minimo = 1.5
    fijas = []
    for m, k in sorted((m, k) for k, m in momentos.items() if k in plan):
        m = max(m - 0.05, fijas[-1][0] + minimo if fijas else 0.0)
        if m <= largo - 1.0:
            fijas.append((m, plan[k]))
    if not fijas:
        # Lo que se nombra en el último segundo no alcanza a verse: se quita, para que no salga antes de tiempo
        return {k: x for k, x in plan.items() if k not in momentos}, None
    sueltas = [plan[k] for k in sorted(plan) if k not in momentos]
    libres = max(0, cantidad - len(fijas) - len(sueltas))
    if fijas[0][0] < 1.0:
        fijas[0] = (0.0, fijas[0][1])
        tramos = []
    else:
        tramos = [[0.0, None, 1]]      # antes de que nombren a alguien va otra imagen de la noticia
    tramos += [[m, cosa, 1] for m, cosa in fijas]
    finales = [t[0] for t in tramos[1:]] + [largo]
    for _ in range(libres + len(sueltas) - (tramos[0][1] is None)):
        # Las demás imágenes se reparten en los tramos más largos
        i = max(range(len(tramos)), key=lambda x: (finales[x] - tramos[x][0]) / tramos[x][2])
        if (finales[i] - tramos[i][0]) / (tramos[i][2] + 1) < 2.2:
            break
        tramos[i][2] += 1
    nuevo, duraciones = {}, []
    for (desde, cosa, partes_), hasta in zip(tramos, finales):
        for j in range(partes_):
            if j == 0 and cosa is not None:
                nuevo[len(duraciones)] = cosa
            elif sueltas:
                nuevo[len(duraciones)] = sueltas.pop(0)
            duraciones.append((hasta - desde) / partes_)
    return nuevo, duraciones


def material_de_toma(numero, aprobados, parte, k):
    if k % 2 == 0:
        for c in aprobados:
            if c.get("persona") and (c["tipo"], c["id"]) not in usados:
                archivo = bajar(numero, c)
                if archivo:
                    print(f"Toma {numero}: foto real de '{c['persona']}'")
                    return "foto", archivo
    # En deportes, primero lo que es de verdad de los equipos de la noticia, y el fútbol de banco de imágenes solo si ya no queda
    if not (parte.get("equipos") or [{"empresa": True}])[0].get("empresa"):
        aprobados = sorted(aprobados, key=lambda c: not c.get("equipo"))
        for c in aprobados:
            if c.get("equipo") and (c["tipo"], c["id"]) not in usados and (parte["equipos"][c.get("origen") or 0]).get("buscar") not in LIGAS:
                archivo = bajar(numero, c)
                if archivo:
                    print(f"Toma {numero}: {c['tipo']} del equipo | {str(c['id'])[:70]}")
                    return c["tipo"], archivo
    preferido = "video" if k % 2 == 0 else "foto"
    orden = (preferido, "foto" if preferido == "video" else "video")
    for tipo in orden:
        for c in aprobados:
            if c["tipo"] == tipo and (c["tipo"], c["id"]) not in usados:
                archivo = bajar(numero, c)
                if archivo:
                    print(f"Toma {numero}: {tipo} aprobado | {str(c['id'])[:70]}")
                    return tipo, archivo
    return "color", None


# ---------------- GRÁFICA DEL NOTICIERO ----------------
from PIL import ImageFilter, ImageOps

ROJO = (164, 124, 44)
ROJO_OSCURO = (112, 82, 26)
AZUL_NOCHE = (9, 11, 16)
AZUL_TINTA = (20, 24, 32)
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
                pp[x, y] = tuple(int(a + (b - a) * t) for a, b in zip((40, 40, 44), AZUL_NOCHE))
        img = pequeno.resize((W, H), Image.BICUBIC).convert("RGBA")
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

ETIQUETAS = {"nacional": "NACIONAL", "internacional": "INTERNACIONAL", "economia": "ECONOMÍA", "deportes": "DEPORTES",
             "deportes_nacional": "DEPORTES", "deportes_internacional": "DEPORTES",
             "salud": "MEDICINA", "ciencia": "CIENCIA", "tecnologia": "TECNOLOGÍA",
             "palabra": "LA PALABRA DEL DÍA"}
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


def icono_balon(t, centro=None, radio=None, halo_color=(201, 166, 82, 50)):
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


def tarjeta_palabra(palabra, frase, autor, nombre, titular=""):
    # La palabra del día con su cita, sencilla y en el centro. También hace el letrero de la noticia central
    pequeno = Image.new("RGB", (192, 108))
    pp = pequeno.load()
    for y in range(108):
        for x in range(192):
            t = min(1.0, (((x - 96) / 192) ** 2 * 1.4 + ((y - 42) / 108) ** 2) ** 0.5 * 1.7)
            pp[x, y] = tuple(int(a + (b - a) * t) for a, b in zip((40, 40, 44), AZUL_NOCHE))
    img = pequeno.resize((ANCHO, ALTO), Image.BICUBIC)
    d = ImageDraw.Draw(img)

    def f(tipo, tam):
        return ImageFont.truetype(ruta_fuente(tipo), tam)
    if titular:
        # Noticia central: letrero, titular y fecha en el centro
        w = d.textlength("NOTICIA CENTRAL", font=f("marca", 38))
        d.rectangle([960 - w / 2 - 32, 262, 960 + w / 2 + 32, 328], fill=ROJO)
        d.text((960, 295), "NOTICIA CENTRAL", font=f("marca", 38), fill=BLANCO, anchor="mm")
        tam = 104
        while len(partir(d, titular.upper(), f("titular", tam), 1500, 9)) > (2 if tam > 84 else 3):
            tam -= 4
        lineas = partir(d, titular.upper(), f("titular", tam), 1500, 9)
        y = 350 + (330 - len(lineas) * tam * 1.2) / 2 + tam * 0.6
        for linea in lineas:
            d.text((960, y), linea, font=f("titular", tam), fill=BLANCO, anchor="mm")
            y += tam * 1.2
        d.rectangle([870, 704, 1050, 711], fill=ROJO)
        d.text((960, 772), autor.upper(), font=f("texto", 32), fill=GRIS_CLARO, anchor="mm")
        img.save(nombre)
        return nombre
    w = d.textlength("LA PALABRA DEL DÍA", font=f("marca", 34))
    d.rectangle([960 - w / 2 - 28, 184, 960 + w / 2 + 28, 242], fill=ROJO)
    d.text((960, 213), "LA PALABRA DEL DÍA", font=f("marca", 34), fill=BLANCO, anchor="mm")
    tam = 150
    while d.textlength(palabra.upper(), font=f("titular", tam)) > 1160:
        tam -= 6
    d.text((960, 356), palabra.upper(), font=f("titular", tam), fill=BLANCO, anchor="mm")
    d.rectangle([870, 450, 1050, 457], fill=ROJO)
    if not frase:       # la entrada: solo la palabra; la cita aparece después
        img.save(nombre)
        return nombre
    texto = "\u00ab" + (frase[:-1] if frase.endswith(".") else frase) + "\u00bb"
    tam = 72
    while len(partir(d, texto, f("texto", tam), 1140, 9)) * tam * 1.3 > 320:
        tam -= 2
    lineas = partir(d, texto, f("texto", tam), 1140, 9)
    y = 478 + (320 - len(lineas) * tam * 1.3) / 2 + tam * 0.65
    for linea in lineas:
        d.text((960, y), linea, font=f("texto", tam), fill=BLANCO, anchor="mm")
        y += tam * 1.3
    if autor:
        ta = 44
        while d.textlength(autor, font=f("titular", ta)) > 1140:
            ta -= 1
        d.text((960, 848), autor, font=f("titular", ta), fill=(232, 205, 140), anchor="mm")
    img.save(nombre, quality=95)
    return nombre


def dibujar_campana(d, cx, cy, tam, angulo, color, k=1):
    # Campanita que se mece desde arriba. "tam" es el alto
    def giro(x, y):
        a = math.radians(angulo)
        y += tam * 0.5
        return ((cx + x * math.cos(a) - y * math.sin(a)) * k, (cy - tam * 0.5 + x * math.sin(a) + y * math.cos(a)) * k)
    borde = []
    for n in range(41):
        u = math.pi * n / 40
        borde.append((-0.27 * math.cos(u), -0.14 - 0.27 * math.sin(u)))
    borde += [(0.29, 0.10), (0.42, 0.27), (0.42, 0.32), (-0.42, 0.32), (-0.42, 0.27), (-0.29, 0.10)]
    d.polygon([giro(x * tam, y * tam) for x, y in borde], fill=color)
    x, y = giro(0, -0.44 * tam)
    r = 0.055 * tam * k
    d.ellipse([x - r, y - r, x + r, y + r], fill=color)
    x, y = giro(0, 0.40 * tam)
    r = 0.095 * tam * k
    d.ellipse([x - r, y - r, x + r, y + r], fill=color)


def dibujar_mano(d, cx, cy, tam, color, k=1):
    # Manito de "me gusta"
    def caja(x0, y0, x1, y1, r):
        d.rounded_rectangle([(cx + x0 * tam) * k, (cy + y0 * tam) * k, (cx + x1 * tam) * k, (cy + y1 * tam) * k], r * tam * k, fill=color)
    caja(-0.46, -0.04, -0.27, 0.42, 0.04)
    d.polygon([((cx + x * tam) * k, (cy + y * tam) * k) for x, y in
               ((-0.21, -0.02), (-0.06, -0.20), (-0.01, -0.44), (0.09, -0.48), (0.17, -0.38), (0.14, -0.20), (0.09, -0.06),
                (0.30, -0.06), (0.30, 0.42), (-0.10, 0.42), (-0.21, 0.36))], fill=color)
    for n, largo in enumerate((0.44, 0.46, 0.42, 0.36)):
        caja(0.02, -0.07 + n * 0.125, largo, 0.045 + n * 0.125, 0.055)


def dibujar_globito(d, cx, cy, tam, color, k=1):
    # Globito de comentarios
    d.rounded_rectangle([(cx - 0.45 * tam) * k, (cy - 0.40 * tam) * k, (cx + 0.45 * tam) * k, (cy + 0.24 * tam) * k], 0.14 * tam * k, fill=color)
    d.polygon([((cx - 0.22 * tam) * k, (cy + 0.2 * tam) * k), ((cx + 0.04 * tam) * k, (cy + 0.2 * tam) * k),
               ((cx - 0.26 * tam) * k, (cy + 0.46 * tam) * k)], fill=color)


DORADO = (232, 205, 140)
LUGARES_CIERRE = (300, 630, 960, 1290, 1620)      # dónde va cada dibujo en la pantalla final


def icono_campana(t):
    # Pantalla final: la campanita se mece
    k = 2
    capa = Image.new("RGBA", (300 * k, 300 * k), (0, 0, 0, 0))
    dibujar_campana(ImageDraw.Draw(capa), 150, 150, 92, 7 * math.sin(t * 2.4), (*DORADO, 255), k)
    salida = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
    salida.paste(capa.resize((300, 300), Image.LANCZOS), (LUGARES_CIERRE[3] - 150, 560 - 150))
    # Cada dibujo se enciende más o menos cuando ella lo dice
    d = ImageDraw.Draw(salida)
    for x, cuando in zip(LUGARES_CIERRE, (0.2, 1.0, 1.8, 2.7, 3.5)):
        paso = (t - cuando) / 0.7
        if 0 <= paso <= 1:
            radio = 100 + 26 * paso
            d.ellipse([x - radio, 560 - radio, x + radio, 560 + radio], outline=(*DORADO, int(255 * (1 - paso))), width=7)
    return salida


def tarjeta_suscribete(nombre):
    # Sencilla y elegante: cuatro dibujos dorados en fila, sin botones ni colores fuertes
    k = 2
    pequeno = Image.new("RGB", (192, 108))
    pp = pequeno.load()
    for y in range(108):
        for x in range(192):
            t = min(1.0, (((x - 96) / 192) ** 2 * 1.4 + ((y - 42) / 108) ** 2) ** 0.5 * 1.7)
            pp[x, y] = tuple(int(a + (b - a) * t) for a, b in zip((40, 40, 44), AZUL_NOCHE))
    img = pequeno.resize((ANCHO * k, ALTO * k), Image.BICUBIC)
    d = ImageDraw.Draw(img)
    d.text((960 * k, 300 * k), "Búho Noticias, todos los días", font=ImageFont.truetype(ruta_fuente("titular"), 68 * k), fill=BLANCO, anchor="mm")
    d.rectangle([870 * k, 372 * k, 1050 * k, 377 * k], fill=ROJO)
    f = ImageFont.truetype(ruta_fuente("texto"), 38 * k)
    for n, (x, texto) in enumerate(zip(LUGARES_CIERRE, ("Me gusta", "Compartir", "Suscríbete", "Campanita", "Comentarios"))):
        d.ellipse([(x - 100) * k, 460 * k, (x + 100) * k, 660 * k], outline=DORADO, width=3 * k)
        if n == 0:
            dibujar_mano(d, x, 560, 96, DORADO, k)
        elif n == 1:
            # Compartir: tres puntos unidos
            for a, b in ((44, -40), (44, 40)):
                d.line([(x - 40) * k, 560 * k, (x + a) * k, (560 + b) * k], fill=DORADO, width=9 * k)
            for a, b in ((-40, 0), (44, -40), (44, 40)):
                d.ellipse([(x + a - 19) * k, (560 + b - 19) * k, (x + a + 19) * k, (560 + b + 19) * k], fill=DORADO)
        elif n == 2:
            d.rounded_rectangle([(x - 56) * k, 522 * k, (x + 56) * k, 598 * k], 18 * k, outline=DORADO, width=6 * k)
            d.polygon([((x - 15) * k, 540 * k), ((x - 15) * k, 580 * k), ((x + 22) * k, 560 * k)], fill=DORADO)
        elif n == 4:
            dibujar_globito(d, x, 560, 92, DORADO, k)
        d.text((x * k, 712 * k), texto, font=f, fill=BLANCO, anchor="mm")
    img.resize((ANCHO, ALTO), Image.LANCZOS).save(nombre, quality=95)
    return nombre


def dibujos_aviso():
    # Los dos avisos pequeños: la manito, y "Suscríbete" con la campanita que aparece después
    k = 3
    for nombre, w in (("aviso_mano.png", 96), ("aviso_like.png", 206), ("aviso_suscribete.png", 238), ("aviso_campana.png", 96)):
        img = Image.new("RGBA", (w * k, 96 * k), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle([2 * k, 14 * k if w > 96 else 2 * k, (w - 2) * k, 82 * k if w > 96 else 94 * k], 46 * k, fill=(*AZUL_NOCHE, 190))
        if nombre == "aviso_mano.png":
            dibujar_mano(d, 47, 48, 48, BLANCO, k)
        elif nombre == "aviso_campana.png":
            dibujar_campana(d, 48, 48, 50, 0, DORADO, k)
        else:
            d.text((w / 2 * k, 48 * k), "Dale like" if nombre == "aviso_like.png" else "Suscríbete", font=ImageFont.truetype(ruta_fuente("titular"), 31 * k), fill=BLANCO, anchor="mm")
        img.resize((w, 96), Image.LANCZOS).save(nombre)


TRISTE = (r"muert|murio|murier|fallec|asesin|homicid|masacre|herid|victima|tragedi|tragic|atentad|ataque|bombard|misil|guerra|secuestr"
          r"|desaparec|terremoto|incendi|accident|abuso|violaci|suicid|cancer|epidemi|luto|sepeli")


def momentos_de_aviso(partes, largos):
    # Al azar, en pocas noticias, y nunca sobre una noticia triste, la central o la económica
    import random
    sirven = [n for n, p in enumerate(partes) if n >= 2 and n < len(partes) - 1 and largos[n] > 14 and not p.get("central")
              and not p.get("palabra") and seccion_de(p) != "economia"
              and not re.search(TRISTE, sin_tildes(p["titulo"] + " " + p["texto"]))]
    escogidas = sorted(random.sample(sirven, min(4, len(sirven))))
    avisos = {n: ("mano" if i % 2 == 0 else "suscribete", random.uniform(3.0, largos[n] - 8)) for i, n in enumerate(escogidas)}
    print("Avisos suaves:", {partes[n]["titulo"]: (a, round(t)) for n, (a, t) in avisos.items()})
    return avisos


def poner_aviso(toma, cuadros, desde, cual, cuando):
    # Aparece y se va despacio, sin moverse ni sonar. "desde": segundo de la noticia en que empieza la toma
    piezas = [("aviso_like.png", 1542, cuando, 4.0), ("aviso_mano.png", 1770, cuando, 4.0)] if cual == "mano" else \
        [("aviso_suscribete.png", 1510, cuando, 5.5), ("aviso_campana.png", 1770, cuando + 1.4, 4.1)]
    fin = desde + cuadros / FPS
    if not any(t < fin and t + d > desde for _, _, t, d in piezas):
        return
    salida = toma.replace(".mp4", "_aviso.mp4")
    try:
        if not all(os.path.exists(x[0]) for x in piezas):
            dibujos_aviso()
        entradas, filtro, base = [], f"[0:v]setpts=PTS+{desde:.4f}/TB[b0];", "b0"
        for n, (archivo, x, t, d) in enumerate(piezas, 1):
            entradas += ["-loop", "1", "-framerate", str(FPS), "-i", archivo]
            filtro += (f"[{n}:v]format=rgba,setpts=PTS+{desde:.4f}/TB,fade=t=in:st={t:.3f}:d=0.7:alpha=1,"
                       f"fade=t=out:st={t + d - 0.7:.3f}:d=0.7:alpha=1[i{n}];"
                       f"[{base}][i{n}]overlay=x={x}:y=640:enable='between(t,{t:.3f},{t + d:.3f})'[b{n}];")
            base = f"b{n}"
        filtro += f"[{base}]setpts=N/({FPS}*TB),format=yuv420p[v]"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", toma] + entradas +
                       ["-filter_complex", filtro, "-map", "[v]", "-an", "-frames:v", str(cuadros), "-r", str(FPS),
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", salida], check=True, timeout=240)
        if video_sirve(salida):
            os.replace(salida, toma)
    except Exception as error:
        print("Sigo sin el aviso en", toma, type(error).__name__, str(error)[:120])


def icono_economia(t):
    # Barras que crecen y una moneda con el signo pesos
    k = 2
    capa = Image.new("RGBA", (ANCHO * k, ALTO * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(capa)
    base, x0 = 760, 1290
    for n, alto in enumerate((190, 300, 235, 390)):
        listo = min(1.0, max(0.0, (t - 0.08 * n) / 0.55))
        alto *= 1 - (1 - listo) ** 3
        x = x0 + n * 112
        color = (*ROJO, 235) if n == 3 else (150, 156, 168, 200)
        d.rectangle([x * k, (base - alto) * k, (x + 78) * k, base * k], fill=color)
    d.rectangle([(x0 - 24) * k, base * k, (x0 + 440) * k, (base + 6) * k], fill=(255, 255, 255, 120))
    ancho = max(0.12, abs(math.cos(t * 1.6)))
    cx, cy, r = 1420, 330, 92
    d.ellipse([(cx - r * ancho) * k, (cy - r) * k, (cx + r * ancho) * k, (cy + r) * k], fill=(246, 190, 40, 255),
              outline=(190, 135, 10, 255), width=8 * k)
    if ancho > 0.55:
        d.text((cx * k, cy * k), "$", font=ImageFont.truetype(ruta_fuente("titular"), 108 * k), fill=(120, 80, 0, 255), anchor="mm")
    return capa.resize((ANCHO, ALTO), Image.LANCZOS)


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
    if seccion == "economia":
        return icono_economia(t)
    if seccion == "suscribete":
        return icono_campana(t)
    if seccion in ("palabra", "sencilla"):
        return Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))   # sin dibujo: solo las letras
    return icono_globo(t)


def hacer_cortinilla(numero, imagen, cuadros, seccion="general", entra=True):
    # entra: aparece desde negro. La del saludo no, porque el búho se convierte en ella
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
    filtro = (f"[0:v]scale={ANCHO}:{ALTO},setsar=1,format=yuv420p," + (f"fade=t=in:s=0:n={f}," if entra else "") +
              f"fade=t=out:s={max(0, cuadros - f)}:n={f}[v]")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS),
                    "-i", f"{carpeta}/%04d.jpg", "-filter_complex", filtro,
                    "-map", "[v]", "-an", "-frames:v", str(cuadros), "-r", str(FPS),
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", salida], check=True)
    return salida


def es_vertical(archivo):
    # Una foto más alta que ancha: si se recorta, el jugador queda sin cabeza o sin piernas
    try:
        with Image.open(archivo) as foto:
            return foto.width < foto.height * 1.15
    except Exception:
        return False


def cara_completa(archivo, nombre, ancho, alto):
    # Los retratos son verticales: en vez de recortarlos (y dejar solo los ojos), la foto va entera sobre un fondo borroso de ella misma
    try:
        foto = Image.open(archivo).convert("RGB")
        if foto.width / foto.height >= ancho / alto * 0.92:
            return archivo
        e = max(ancho / foto.width, alto / foto.height) / 8
        fondo = foto.resize((math.ceil(foto.width * e), math.ceil(foto.height * e)), Image.BILINEAR)
        w, h = ancho // 8, alto // 8
        x, y = max(0, (fondo.width - w) // 2), max(0, (fondo.height - h) // 3)
        fondo = fondo.crop((x, y, x + w, y + h)).filter(ImageFilter.GaussianBlur(7)).point(lambda v: int(v * 0.5)).resize((ancho, alto), Image.BICUBIC)
        k = alto / foto.height
        fondo.paste(foto.resize((round(foto.width * k), alto), Image.LANCZOS), ((ancho - round(foto.width * k)) // 2, 0))
        fondo.save(nombre, quality=94)
        return nombre
    except Exception as error:
        print("Dejo la foto como está:", archivo, type(error).__name__, str(error)[:100])
        return archivo


def movimiento(numero, archivo, cuadros):
    # Las fotos no se mueven todas igual: se acercan, se alejan o van de lado, por turnos. Las caras, los mapas y las banderas, solo acercándose
    centro = "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
    if re.match(r"cara_|mapa_|bandera_", os.path.basename(str(archivo))):
        return f"z='1+0.08*on/{cuadros}':{centro}"
    return (f"z='1+0.14*on/{cuadros}':{centro}",
            f"z='1.12':x='(iw-iw/zoom)*on/{cuadros}':y='ih/2-(ih/zoom/2)'",
            f"z='1.14-0.14*on/{cuadros}':{centro}",
            f"z='1.12':x='(iw-iw/zoom)*(1-on/{cuadros})':y='ih/2-(ih/zoom/2)'")[numero % 4]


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
        largo_video = duracion(archivo)
        entrada = (["-ss", f"{largo_video * 0.2:.1f}"] if largo_video > 40 else ["-stream_loop", "-1"]) + ["-i", archivo]
        filtro = (f"[0:v]scale={ANCHO}:{ALTO}:force_original_aspect_ratio=increase,"
                  f"crop={ANCHO}:{ALTO},fps={FPS},setsar=1[b];" + final)
    elif tipo == "foto":
        entrada = ["-loop", "1", "-framerate", str(FPS), "-i", archivo]
        # Se agranda mucho antes del acercamiento para que el movimiento sea suave y no vibre
        filtro = (f"[0:v]scale=4800:2700:force_original_aspect_ratio=increase:flags=bicubic,"
                  f"crop=4800:2700:(iw-4800)/2:(ih-2700)/4,"
                  f"zoompan={movimiento(numero, archivo, cuadros)}"
                  f":d=1:s={ANCHO}x{ALTO}:fps={FPS},setsar=1[b];" + final)
    else:
        entrada = ["-f", "lavfi", "-i", f"color=c=0x090b10:s={ANCHO}x{ALTO}:r={FPS}"]
        filtro = "[0:v]setsar=1[b];" + final
    comando = (["ffmpeg", "-y", "-loglevel", "error"] + entrada +
               ["-loop", "1", "-framerate", str(FPS), "-i", capa, "-filter_complex", filtro, "-map", "[v]", "-an",
                "-frames:v", str(cuadros), "-r", str(FPS),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", salida])
    try:
        resultado = subprocess.run(comando, capture_output=True, text=True, timeout=240)
    except subprocess.TimeoutExpired:
        resultado = subprocess.CompletedProcess(comando, 1, "", "se demoró demasiado")
    if resultado.returncode != 0 or duracion(salida) < cuadros / FPS - 0.2:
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


def noticia_del_titular(titular, partes, tomadas):
    # A cuál de las noticias se refiere ese titular: la que comparte más palabras
    claves = {w for w in palabras_de(titular) if len(w) > 3}
    notas = [(len(claves & set(palabras_de(p["titulo"] + " " + p["texto"]))), -i)
             for i, p in enumerate(partes) if i > 0 and i not in tomadas]
    mejor = max(notas, default=(0, 0))
    return -mejor[1] if mejor[0] >= 2 else None


def hacer_comienzo(numero, partes, materiales, fecha, segundos, segundo):
    # Saludo: letrero de Búho Noticias con la bandera. Titulares: cada uno con imágenes de SU noticia
    parte = partes[0]
    total = max(1, round(segundos * FPS))
    frases = [f for f in re.split(r"(?<=[.!?])\s+", parte["texto"].strip()) if f]
    titulares, en_pantalla = parte.get("titulares") or [], []
    if "noticias más importantes" in parte["texto"]:
        # Ella solo saluda; en pantalla pasan rápido tres titulares con su foto: la central y las dos primeras
        orden = [n for n, x in enumerate(partes) if x.get("central")] + list(range(1, len(partes)))
        en_pantalla = [n for n in dict.fromkeys(orden) if 0 < n < len(partes) and not partes[n].get("palabra")
                       and partes[n].get("seccion") != "despedida"][:3]
        titulares = [partes[n]["titulo"] for n in en_pantalla] if total >= 5 * FPS else []
    elif not titulares or len(frases) <= len(titulares):
        titulares = frases[-3:] if len(frases) > 3 else []
    if titulares and en_pantalla:
        portada = min(round(2.4 * FPS), total // 3)
        marcas = [portada + round((total - portada) * i / len(titulares)) for i in range(len(titulares) + 1)]
    elif titulares:
        primero = len(frases) - len(titulares)
        if segundo:
            inicios = [segundo(len(palabras_de(" ".join(frases[:primero + i])))) for i in range(len(titulares))]
        else:
            inicios = tiempos_titulares(parte["texto"], len(titulares), segundos)
        marcas = [min(total, max(0, round(t * FPS))) for t in inicios] + [total]
        if marcas[0] < 15 or any(b - a < 15 for a, b in zip(marcas, marcas[1:])):
            marcas = [round(total * (i + 1) / (len(titulares) + 1)) for i in range(len(titulares) + 1)]
    else:
        marcas = [total]
    cortinilla("Búho Noticias", fecha, "comienzo.png", "nacional")
    tomas = [hacer_cortinilla(numero, "comienzo.png", marcas[0], "nacional", entra=not BUHO_DEL_COMIENZO)]
    tomadas = set()
    for i, titular in enumerate(titulares):
        cual = en_pantalla[i] if en_pantalla else noticia_del_titular(titular, partes, tomadas)
        lista = materiales.get(cual) or []
        tomadas.add(cual)
        titulo = partes[cual]["titulo"] if cual and len(titular) > 60 else titular
        persona = ""
        capa = f"titular_{i}.png"
        rotulo(titulo.rstrip("."), fecha, capa, marca="TITULARES")
        tipo, archivo = "color", None
        # Se toma una que la noticia no alcance a usar; si no sobran, se repite la última
        # Una persona solo si ese titular la nombra
        lista = [c for c in lista if not c.get("persona") or palabras_de(c["persona"])[-1] in palabras_de(titular)] or lista
        libres = [c for c in lista if (c["tipo"], c["id"]) not in usados]
        # La foto de una persona se guarda para cuando la nombran: en el saludo solo va si a esa persona le quedan otras
        cuantas = {}
        for c in libres:
            cuantas[c.get("persona")] = cuantas.get(c.get("persona"), 0) + 1
        libres = [c for c in reversed(libres) if c.get("persona") and cuantas[c["persona"]] > 1] + [c for c in libres if not c.get("persona")]
        for c in libres[:4]:
            archivo = bajar(900 + i, c)
            if archivo:
                tipo, persona = c["tipo"], c.get("persona") or ""
                break
        if archivo and persona and tipo == "foto":
            archivo = cara_completa(archivo, f"cara_titular_{i}.jpg", 2880, 1620)
        if not archivo and cual and partes[cual]["lugar"]:
            archivo = crear_mapa(partes[cual]["lugar"], f"titular_mapa_{i}.jpg")
            tipo = "foto" if archivo else tipo
        if not archivo:
            archivo = bandera_de(partes[cual] if cual else parte, f"titular_bandera_{i}.jpg")
            tipo = "foto" if archivo else "color"
        print(f"Titular '{titulo}': imagen de la noticia {cual}, {tipo}")
        if archivo and archivo.startswith(("material_", "cara_titular_")) and ultimo_credito:
            capa = con_credito(capa, ultimo_credito, f"titular_{i}c.png")
        tomas.append(hacer_toma(numero + 1 + i, tipo, archivo, marcas[i + 1] - marcas[i], capa,
                                entra_suave=True, sale_suave=(i == len(titulares) - 1)))
    return tomas


# ---------------- CINTA DE LA NOTICIA ECONÓMICA: valores del día y titulares ----------------
TRM = "https://www.datos.gov.co/resource/32sa-8pi3.json"          # dólar oficial, Superintendencia Financiera
MONEDAS = "https://api.frankfurter.dev/v1/latest"                 # Banco Central Europeo
CINTA_ALTO, CINTA_PASO = 70, 180     # alto en puntos y cuántos puntos corre por segundo


def pesos(valor):
    # 3405.82 -> $3.405,82
    return "$" + f"{valor:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def valores_del_dia():
    # [(nombre, valor, cambio)] solo con datos oficiales y de hoy; si algo falla, no se inventa: no sale
    valores = []
    hoy = datetime.datetime.now(ZoneInfo("America/Bogota")).date()
    try:
        r = requests.get(TRM, headers=CABECERA, timeout=30, params={"$order": "vigenciadesde DESC", "$limit": 5})
        filas = [(x["vigenciadesde"][:10], x["vigenciahasta"][:10], float(x["valor"])) for x in r.json()]
        # La de hoy (después de las 6 p. m. ya aparece también la de mañana)
        n = next(i for i, (a, b, _) in enumerate(filas) if a <= hoy.isoformat() <= b)
        dolar = filas[n][2]
        valores.append(("DÓLAR (TRM)", pesos(dolar), dolar - filas[n + 1][2] if n + 1 < len(filas) else 0))
    except Exception as error:
        print("Cinta: no pude leer el dólar de hoy:", type(error).__name__, str(error)[:100])
        return []
    try:
        r = requests.get(MONEDAS, headers=CABECERA, timeout=30, params={"base": "USD", "symbols": "EUR,GBP,BRL,MXN"}).json()
        dias = (hoy - datetime.datetime.strptime(r["date"], "%Y-%m-%d").date()).days
        if 0 <= dias <= 6:
            for codigo, nombre in (("EUR", "EURO"), ("GBP", "LIBRA"), ("BRL", "REAL"), ("MXN", "PESO MEXICANO")):
                if r["rates"].get(codigo):
                    valores.append((nombre, pesos(dolar / float(r["rates"][codigo])), 0))
    except Exception as error:
        print("Cinta: no pude leer las otras monedas:", type(error).__name__, str(error)[:100])
    print("Cinta:", valores)
    return valores


def crear_cinta(valores, titulares):
    # Una tira larga que se repite, y el letrero fijo de la izquierda. Devuelve el largo de una vuelta
    f, fm = ImageFont.truetype(ruta_fuente("titular"), 36), ImageFont.truetype(ruta_fuente("marca"), 31)
    d = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    piezas = []         # (texto, color, cambio, espacio después)
    for nombre, valor, cambio in valores:
        piezas += [(nombre, GRIS_CLARO, 0, 14), (valor, BLANCO, cambio, 60)]
    for t in titulares:
        piezas += [("•", (232, 205, 140), 0, 18), (t.upper(), BLANCO, 0, 60)]
    if not piezas:
        return 0
    largo = int(sum(d.textlength(t, font=f) + (46 if cambio else 0) + e for t, _, cambio, e in piezas))
    vueltas = 2 + math.ceil(ANCHO / largo)
    img = Image.new("RGB", (largo * vueltas, CINTA_ALTO), (9, 11, 16))
    d = ImageDraw.Draw(img)
    x = 0
    for _ in range(vueltas):
        inicio = x
        for t, color, cambio, e in piezas:
            d.text((x, CINTA_ALTO / 2 + 1), t, font=f, fill=color, anchor="lm")
            x += d.textlength(t, font=f)
            if cambio:
                # Triángulo: sube o baja frente al día anterior
                a, b, m = x + 12, x + 42, CINTA_ALTO / 2
                d.polygon([(a, m + 13), (b, m + 13), ((a + b) / 2, m - 15)] if cambio > 0 else
                          [(a, m - 13), (b, m - 13), ((a + b) / 2, m + 15)], fill=(255, 196, 0))
                x += 46
            x += e
        x = inicio + largo
    d.rectangle([0, 0, img.width, 3], fill=ROJO)
    img.save("cinta.png")
    w = int(d.textlength("HOY", font=fm)) + 56
    fijo = Image.new("RGBA", (w + 22, CINTA_ALTO), (0, 0, 0, 0))
    df = ImageDraw.Draw(fijo)
    df.polygon([(0, 0), (w + 22, 0), (w, CINTA_ALTO), (0, CINTA_ALTO)], fill=(*ROJO, 255))
    df.text((28, CINTA_ALTO / 2 + 1), "HOY", font=fm, fill=BLANCO, anchor="lm")
    fijo.save("cinta_fijo.png")
    return largo


def poner_cinta(toma, desde, cuadros, largo):
    # Pone la cinta corriendo abajo. "desde" es el segundo de la noticia, para que no salte entre tomas
    salida = toma.replace(".mp4", "_cinta.mp4")
    y = ALTO - CINTA_ALTO
    try:
        # Entra desde la mitad de la pantalla, para que se alcance a leer el dólar, y después da vueltas sin cortes
        va = f"(n/{FPS}+{desde:.4f})*{CINTA_PASO}"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", toma, "-loop", "1", "-framerate", str(FPS), "-i", "cinta.png",
                        "-loop", "1", "-framerate", str(FPS), "-i", "cinta_fijo.png", "-filter_complex",
                        f"[0:v][1:v]overlay=x='900-if(lt({va}\\,{largo})\\,{va}\\,{largo}+mod({va}\\,{largo}))':y={y}[a];"
                        f"[a][2:v]overlay=0:{y},format=yuv420p[v]", "-map", "[v]", "-an", "-frames:v", str(cuadros), "-r", str(FPS),
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", salida], check=True, timeout=240)
        if video_sirve(salida):
            os.replace(salida, toma)
    except Exception as error:
        print("Sigo sin la cinta en", toma, type(error).__name__, str(error)[:100])
    return toma


# ---------------- CLIPS VERTICALES (TikTok, Reels, Shorts) ----------------
VENTANA = (1080, 900, 510)   # centrada: 510 de azul arriba y 510 abajo; ancho, alto y altura a la que va la imagen


def marco_vertical(titulo, seccion, fecha, nombre):
    # Fondo con hueco para la imagen, logo y titular grande
    ancho, alto, arriba = VENTANA
    img = Image.new("RGBA", (1080, 1920), (14, 17, 23, 255))
    d = ImageDraw.Draw(img)

    def f(tipo, tam):
        return ImageFont.truetype(ruta_fuente(tipo), tam)
    d.rectangle([60, 104, 70, 160], fill=ROJO)
    d.text((86, 104), "BÚHO NOTICIAS", font=f("titular", 44), fill=BLANCO)
    marca, tm = ETIQUETAS.get(seccion, "NOTICIAS"), 38
    while d.textlength(marca, font=f("marca", tm)) > 1020 - 86 - 60 - d.textlength("BÚHO NOTICIAS", font=f("titular", 44)):
        tm -= 2
    w = d.textlength(marca, font=f("marca", tm))
    d.rectangle([1020 - w - 44, 102, 1020, 162], fill=ROJO)
    d.text((1020 - w - 22, 132), marca, font=f("marca", tm), fill=BLANCO, anchor="lm")
    tam = 74
    while tam > 44:
        lineas = partir(d, titulo.upper(), f("titular", tam), 960, 9)
        if len(lineas) <= (2 if tam > 58 else 3) and max(d.textlength(x, font=f("titular", tam)) for x in lineas) <= 960:
            break
        tam -= 4
    y = 192 + (290 - len(lineas) * tam * 1.12) / 2
    for linea in lineas:
        d.text((60, y), linea, font=f("titular", tam), fill=BLANCO)
        y += tam * 1.12
    d.rectangle([0, arriba - 6, 1080, arriba], fill=ROJO)
    d.rectangle([0, arriba + alto, 1080, arriba + alto + 6], fill=ROJO)
    img.paste((0, 0, 0, 0), (0, arriba, ancho, arriba + alto))
    # Fecha grande y centrada, debajo de los subtítulos
    ff = f("titular", 42)
    w = d.textlength(fecha.upper(), font=ff)
    if w > 940:
        ff = f("titular", int(42 * 940 / w))
        w = d.textlength(fecha.upper(), font=ff)
    d.rectangle([540 - w / 2 - 26, 1614, 540 - w / 2 - 16, 1666], fill=ROJO)
    d.text((540 - w / 2, 1640), fecha.upper(), font=ff, fill=BLANCO, anchor="lm")
    img.save(nombre)


def encima_vertical(t, nombre):
    # Crédito de la foto y letrero de la persona, sobre la ventana
    ancho, alto, _ = VENTANA
    img = Image.new("RGBA", (ancho, alto), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if t["credito"]:
        texto = texto_credito(t["credito"])
        f = ImageFont.truetype(ruta_fuente("texto"), 22)
        d.rectangle([20, 18, 44 + d.textlength(texto, font=f), 52], fill=(0, 0, 0, 130))
        d.text((32, 21), texto, font=f, fill=(255, 255, 255, 230))
    if t["persona"] and t["cargo"]:
        f1, f2 = ImageFont.truetype(ruta_fuente("titular"), 44), ImageFont.truetype(ruta_fuente("texto"), 28)
        w = int(max(d.textlength(t["persona"], font=f1), d.textlength(t["cargo"], font=f2))) + 60
        d.rectangle([40, alto - 150, 40 + w, alto - 40], fill=(*AZUL_NOCHE, 238))
        d.rectangle([40, alto - 150, 48, alto - 40], fill=ROJO)
        d.text((68, alto - 144), t["persona"], font=f1, fill=BLANCO)
        d.text((70, alto - 86), t["cargo"], font=f2, fill=GRIS_CLARO)
        bandera = imagen_bandera(t["pais"]) if len(t["pais"]) == 2 else None
        if bandera and 40 + w + 110 * bandera.width / bandera.height < ancho:
            img.paste(bandera.resize((int(110 * bandera.width / bandera.height), 110), Image.LANCZOS), (40 + w, alto - 150))
    img.save(nombre)


def subtitulos(texto, antes, inicio, largo, segundo, nombre):
    # Subtítulos de a pocas palabras, al ritmo de la voz
    def hora(t):
        t = max(0, t)
        return f"{int(t // 3600)}:{int(t // 60) % 60:02d}:{t % 60:05.2f}"
    grupos, actual, n = [], [], antes
    total = max(1, len(palabras_de(texto)))
    for palabra in texto.split():
        cuantas = len(palabras_de(palabra))
        if actual and (len(" ".join(x for x, _ in actual)) + len(palabra) > 26 or actual[-1][0][-1] in ".;:?!"):
            grupos.append(actual)
            actual = []
        actual.append((palabra, n))
        n += cuantas
    if actual:
        grupos.append(actual)
    tiempos = [(segundo.exacto(g[0][1]) - inicio) if segundo else largo * (g[0][1] - antes) / total for g in grupos] + [largo]
    lineas = ["[Script Info]", "PlayResX: 1080", "PlayResY: 1920", "WrapStyle: 0", "", "[V4+ Styles]",
              "Format: Name,Fontname,Fontsize,PrimaryColour,OutlineColour,BackColour,Bold,BorderStyle,Outline,Shadow,"
              "Alignment,MarginL,MarginR,MarginV",
              "Style: S,DejaVu Sans,62,&H00FFFFFF,&H00180A04,&H00000000,-1,1,4,0,8,50,50,1465", "", "[Events]",
              "Format: Layer,Start,End,Style,Text"]
    for g, a, b in zip(grupos, tiempos, tiempos[1:]):
        if b > a:
            limpio = " ".join(x for x, _ in g).replace("{", "(").replace("}", ")")
            lineas.append(f"Dialogue: 0,{hora(a)},{hora(b)},S,{limpio}")
    with open(nombre, "w", encoding="utf-8") as archivo:
        archivo.write("\n".join(lineas) + "\n")


CINTA_EN_CLIPS = False          # True: la frase del día pasa corriendo abajo en los clips
CINTA_CLIP = (1720, 96, 165)     # altura a la que va, alto y puntos por segundo


def crear_cinta_clip(partes):
    # La frase positiva del día, corriendo abajo en todos los clips. Devuelve el largo de una vuelta
    p = next((x for x in partes if x.get("palabra")), None)
    if not p:
        return 0
    f = ImageFont.truetype(ruta_fuente("titular"), 52)
    d = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    piezas = [("LA PALABRA DEL DÍA: ", (20, 24, 32), 0), (p["palabra"].upper(), ROJO, 26), ("•", ROJO, 26),
              ("\u00ab" + p["frase"].rstrip(".") + "\u00bb", (20, 24, 32), 26)]
    if p.get("autor"):
        piezas.append((p["autor"], ROJO, 26))
    piezas.append(("•", ROJO, 26))
    largo = int(sum(d.textlength(t, font=f) + e for t, _, e in piezas))
    vueltas = 2 + math.ceil(1080 / largo)
    img = Image.new("RGB", (largo * vueltas, CINTA_CLIP[1]), BLANCO)
    d = ImageDraw.Draw(img)
    for v in range(vueltas):
        x = v * largo
        for t, color, e in piezas:
            d.text((x, CINTA_CLIP[1] / 2), t, font=f, fill=color, anchor="lm")
            x += d.textlength(t, font=f) + e
    img.save("cinta_clip.png")
    return largo


def aviso_de_clip(indice, parte, largo):
    # Al final del clip, en el lugar de la fecha: la invitación a comentar (solo en la central), luego la manito y enseguida "Suscríbete" con la
    # campanita. En noticias tristes no sale. Devuelve cada dibujo con el segundo en que aparece y en el que se va
    if largo < 18 or re.search(TRISTE, sin_tildes(parte["titulo"] + " " + parte["texto"])):
        return []
    k, alto, piezas = 3, 104, []
    fondo = Image.open(f"marco_{indice:02d}.png").getpixel((8, 1640))[:3]
    f = ImageFont.truetype(ruta_fuente("titular"), 44 * k)
    central = bool(parte.get("central"))
    # "Coméntenos" va solo en la noticia más importante; la manito y "Suscríbete", en todas
    momentos = [("fondo", largo - (9.6 if central else 5.4), 0)] + ([("comente", largo - 9.3, largo - 5.3)] if central else [])
    for n, (cual, cuando, hasta) in enumerate(momentos + [("mano", largo - 5.1, 0), ("suscribete", largo - 3.9, 0)]):
        img = Image.new("RGBA", (1080 * k, alto * k), (*fondo, 255 if cual == "fondo" else 0))
        d = ImageDraw.Draw(img)
        w1, w2 = d.textlength("Dale like", font=f) / k, d.textlength("Suscríbete", font=f) / k
        x = 540 - (74 + 18 + w1 + 74 + w2 + 22 + 60) / 2
        if cual == "comente":
            # Si en la noticia ella ya hizo una pregunta, en pantalla va solo "Coméntenos"
            pregunto = re.search(r"significa para usted|le afecta a usted|usted que (piensa|opina)", sin_tildes(parte["texto"]))
            frase = "Coméntenos" if pregunto else "¿Qué piensa usted? Coméntenos"
            xc = 540 - (d.textlength(frase, font=f) / k + 92) / 2
            dibujar_globito(d, xc + 34, alto / 2, 66, DORADO, k)
            d.text(((xc + 92) * k, alto / 2 * k), frase, font=f, fill=BLANCO, anchor="lm")
        elif cual == "mano":
            dibujar_mano(d, x + 37, alto / 2, 72, DORADO, k)
            d.text(((x + 92) * k, alto / 2 * k), "Dale like", font=f, fill=BLANCO, anchor="lm")
        elif cual == "suscribete":
            x += 92 + w1 + 74
            d.text((x * k, alto / 2 * k), "Suscríbete", font=f, fill=BLANCO, anchor="lm")
            dibujar_campana(d, x + w2 + 52, alto / 2, 72, 0, DORADO, k)
        nombre = f"avisoclip_{indice:02d}_{n}.png"
        img.resize((1080, alto), Image.LANCZOS).save(nombre)
        piezas.append((nombre, cuando, hasta))
    return piezas


def hacer_clip(indice, parte, registro, voz, antes, inicio, largo, segundo, fecha, cinta=0):
    ancho, alto, arriba = VENTANA
    piezas = []
    for k, t in enumerate(registro):
        encima, salida = f"v_{indice:02d}_{k:02d}.png", f"v_{indice:02d}_{k:02d}.mp4"
        encima_vertical(t, encima)
        if t["tipo"] == "video":
            largo_video = duracion(t["archivo"])
            entrada = (["-ss", f"{largo_video * 0.2:.1f}"] if largo_video > 40 else ["-stream_loop", "-1"]) + ["-i", t["archivo"]]
            base = f"[0:v]fps={FPS},scale={ancho}:{alto}:force_original_aspect_ratio=increase,crop={ancho}:{alto},setsar=1[b];"
        elif t["tipo"] == "foto":
            foto = cara_completa(t["archivo"], f"cv_{indice:02d}_{k:02d}.jpg", ancho * 2, alto * 2) if t["persona"] or \
                (str(parte.get("seccion")).startswith("deportes") and es_vertical(t["archivo"])) else t["archivo"]
            entrada = ["-loop", "1", "-framerate", str(FPS), "-i", foto]
            base = (f"[0:v]scale={ancho * 2}:{alto * 2}:force_original_aspect_ratio=increase,crop={ancho * 2}:{alto * 2}"
                    f":(iw-ow)/2:(ih-oh)/3,zoompan=z='1+0.08*on/{t['cuadros']}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
                    f":d=1:s={ancho}x{alto}:fps={FPS},setsar=1[b];")
        else:
            entrada = ["-f", "lavfi", "-i", f"color=c=0x090b10:s={ancho}x{alto}:r={FPS}"]
            base = "[0:v]setsar=1[b];"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error"] + entrada + ["-loop", "1", "-framerate", str(FPS), "-i", encima, "-filter_complex",
                        # Todas las tomas salen con el mismo tipo de color: si cambia a mitad, se cae el marco
                        base + "[b][1:v]overlay=0:0,scale=out_range=tv,format=yuv420p,setparams=range=tv:"
                        "color_primaries=bt709:color_trc=bt709:colorspace=bt709[v]", "-map", "[v]", "-an", "-frames:v", str(t["cuadros"]),
                        "-r", str(FPS), "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", salida], check=True, timeout=240)
        piezas.append(salida)
    with open(f"v_{indice:02d}.txt", "w") as lista:
        lista.write("".join(f"file '{p}'\n" for p in piezas))
    marco_vertical(parte["titulo"], seccion_de(parte), fecha, f"marco_{indice:02d}.png")
    subtitulos(parte["texto"], antes, inicio, largo, segundo, f"sub_{indice:02d}.ass")
    nombre = "-".join(palabras_de(parte["titulo"]))[:50]
    salida = f"clips/{indice:02d}_{nombre}.mp4"
    entrada_cinta, pone_cinta = [], "[q]null[c];"
    if cinta:
        entrada_cinta = ["-loop", "1", "-framerate", str(FPS), "-i", "cinta_clip.png"]
        pone_cinta = f"[q][3:v]overlay=x='-mod(n/{FPS}*{CINTA_CLIP[2]}\\,{cinta})':y={CINTA_CLIP[0]}:shortest=1[c];"
    ultimo = "c"
    try:
        avisos = aviso_de_clip(indice, parte, largo)
    except Exception as error:
        print("Clip sin el aviso de suscribirse:", parte["titulo"], type(error).__name__, str(error)[:120])
        avisos = []
    for n, (archivo, cuando, hasta) in enumerate(avisos):
        entrada_cinta += ["-loop", "1", "-framerate", str(FPS), "-i", archivo]
        pone_cinta += (f"[{3 + bool(cinta) + n}:v]format=rgba,fade=t=in:st={cuando:.2f}:d=0.6:alpha=1"
                       + (f",fade=t=out:st={hasta - 0.6:.2f}:d=0.6:alpha=1" if hasta else "") + f"[a{n}];"
                       f"[{ultimo}][a{n}]overlay=x=0:y=1588:enable='gte(t,{cuando:.2f})':shortest=1[s{n}];")
        ultimo = f"s{n}"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", f"v_{indice:02d}.txt",
                    "-loop", "1", "-framerate", str(FPS), "-i", f"marco_{indice:02d}.png", "-i", voz] + entrada_cinta + ["-filter_complex",
                    f"[0:v]pad=1080:1920:0:{arriba}[p];[p][1:v]overlay=0:0:shortest=1[q];{pone_cinta}[{ultimo}]ass=sub_{indice:02d}.ass,format=yuv420p[v];"
                    f"[2:a]apad=pad_dur=0.4[a]", "-map", "[v]", "-map", "[a]", "-t", f"{largo + 0.3:.2f}",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-c:a", "aac", "-b:a", "160k",
                    "-movflags", "+faststart", salida], check=True, timeout=600)
    return salida


def hacer_clips(partes, registros, voces, cortes, segundo, fecha):
    os.makedirs("clips", exist_ok=True)
    antes, tareas = 0, []
    cinta = crear_cinta_clip(partes) if CINTA_EN_CLIPS else 0
    for indice, parte in enumerate(partes):
        if indice in registros and not parte.get("palabra"):   # los clips van sin la palabra del día
            tareas.append((indice, parte, antes))
        antes += len(palabras_de(parte["texto"]))

    def uno(tarea):
        indice, parte, antes = tarea
        try:
            largo, texto = voces[indice][1], parte["texto"]
            corte = parte.get("sin_despedida")
            if corte and segundo:
                # El último clip termina antes de la despedida
                texto = corte
                largo = max(5, segundo(antes + len(palabras_de(corte))) - cortes[indice])
            hacer_clip(indice, {**parte, "texto": texto}, registros[indice], voces[indice][0], antes,
                       cortes[indice], largo, segundo, fecha, cinta)
            return 1
        except Exception as error:
            print("No pude hacer el clip vertical de", parte["titulo"], type(error).__name__, str(error)[:200])
            return 0
    with ThreadPoolExecutor(3) as grupo:
        hechos = sum(grupo.map(uno, tareas))
    print("Clips verticales listos:", hechos)


def foto_de_miniatura(partes, cual, registros):
    # Busca una foto fuerte solo para la miniatura; si no hay, usa la mejor de la noticia
    pedido, noticia = partes[0].get("miniatura") or {}, partes[cual]
    if pedido.get("ver"):
        vistos, lista = set(), []
        ficha = {**noticia, "titulo": "MINIATURA", "escenas": [str(pedido["ver"])], "palabras": [""],
                 "archivo": [str(pedido.get("archivo") or "")], "busquedas": [str(pedido.get("stock") or pedido["ver"])]}
        antes = set(usados)
        usados.clear()  # la miniatura sí puede llevar una foto que sale en el video
        try:
            palabras_busqueda = str(pedido.get("archivo") or "").split()
            while len(palabras_busqueda) >= 2 and len(lista) < 6:
                lista += buscar_fotos([" ".join(palabras_busqueda)], vistos, 8, ("wiki",))
                palabras_busqueda = palabras_busqueda[:-1]
            lista += buscar_fotos(ficha["busquedas"] + [f"{noticia['pais']} {ficha['busquedas'][0]}"], vistos, 6,
                                  ("foto", "pexels"))
            for c in revisar_fotos(ficha, [{**x, "origen": 0} for x in lista if x["tipo"] == "foto"])[:4]:
                archivo = descargar(c["enlace"], "miniatura_foto.jpg")
                if archivo and foto_sirve(archivo):
                    return Image.open(archivo).convert("RGB"), c.get("credito", "")
        finally:
            usados.clear()
            usados.update(antes)
    propias = [t for t in registros.get(cual, []) if t["tipo"] == "foto" and t["archivo"]
               and t["archivo"].startswith("material_")]
    if propias:
        mejor = max(propias, key=lambda t: bool(t["persona"]))
        return Image.open(mejor["archivo"]).convert("RGB"), mejor["credito"]
    return None, ""


def hacer_miniatura(partes, registros, fecha):
    # Miniatura para YouTube: foto fuerte, gancho enorme, y el lugar con su mapa
    try:
        from PIL import ImageEnhance
        saludo = partes[0]
        central = next((n for n, x in enumerate(partes) if x.get("central")), 1)
        cual = central
        # La foto, el lugar y el mapa tienen que ser de la misma noticia que dice el gancho
        propio = str(partes[cual].get("gancho") or "").strip(' ."¡!')
        if partes[cual].get("central"):
            # El gancho es el de la noticia central; si vino incompleto, su titular, que ya se revisó
            mal = len(propio.split()) < 3 or len(propio) > 60 or re.search(r"\b(?:de|la|el|a|en|por|con|del|al|los|las|y|que)$", propio.lower())
            if noticia_del_titular(str(saludo.get("gancho") or ""), partes, set()) != cual:
                e = partes[cual]
                saludo = {**saludo, "miniatura": {"ver": e["escenas"][0], "archivo": e["archivo"][0], "stock": e["busquedas"][0]} if e["escenas"] else {}}
            saludo = {**saludo, "gancho": partes[cual]["titulo"] if mal else propio}
            print("Miniatura con la noticia central:", saludo["gancho"])
        del_gancho = None if partes[cual].get("central") else noticia_del_titular(str(saludo.get("gancho") or ""), partes, set())
        if del_gancho and del_gancho != cual:
            print("Miniatura: el gancho habla de otra noticia, uso esa:", partes[del_gancho]["titulo"])
            cual = del_gancho
            saludo = {**saludo, "miniatura": {**(saludo.get("miniatura") or {}), "lugar": ""}}
        foto, credito = foto_de_miniatura(partes, cual, registros)
        W, H = 1280, 720
        img = Image.new("RGB", (W, H), (14, 17, 23))
        if foto is None and partes[cual]["lugar"]:
            mapa = crear_mapa(partes[cual]["lugar"], "miniatura_fondo.jpg")
            foto = Image.open(mapa).convert("RGB") if mapa else None
        if foto is not None:
            if foto.width / foto.height < 1.3:
                foto.save("miniatura_entera.jpg", quality=95)
                foto = Image.open(cara_completa("miniatura_entera.jpg", "miniatura_cara.jpg", W, H)).convert("RGB")
            e = max(W / foto.width, H / foto.height)
            foto = foto.resize((math.ceil(foto.width * e), math.ceil(foto.height * e)), Image.LANCZOS)
            x, y = (foto.width - W) // 2, (foto.height - H) // 4
            foto = foto.crop((x, y, x + W, y + H))
            foto = ImageEnhance.Brightness(ImageEnhance.Color(ImageEnhance.Contrast(foto).enhance(1.25)).enhance(1.45)).enhance(1.06)
            img.paste(foto, (0, 0))
        img = img.convert("RGBA")
        # La foto queda limpia arriba; abajo, bloques de color fuerte con el gancho
        texto = (saludo.get("gancho") or partes[cual]["titulo"]).upper().strip(' ."¡!')
        d = ImageDraw.Draw(img)
        tam = 84
        while tam > 48:
            f = ImageFont.truetype(ruta_fuente("titular"), tam)
            lineas = partir(d, texto, f, 1150, 9)
            if len(lineas) <= 2 and max(d.textlength(li, font=f) for li in lineas) <= 1150:
                break
            tam -= 4
        if len(lineas) == 2 and len(lineas[0].split()[-1]) <= 3 and len(lineas[0].split()) > 1:
            # Que el primer renglón no termine en "A", "DE" o "EN"
            corta = lineas[0].split()[-1]
            if d.textlength(corta + " " + lineas[1], font=f) <= 1150:
                lineas = [lineas[0].rsplit(" ", 1)[0], corta + " " + lineas[1]]
        alto_linea = int(tam * 1.18)
        y = H - 34 - len(lineas) * (alto_linea + 8)
        capa = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        dc = ImageDraw.Draw(capa)
        cajas = []
        for n, linea in enumerate(lineas):
            w = d.textlength(linea, font=f)
            cajas.append((linea, 30, y, w, n))
            dc.polygon([(42, y + 12), (30 + w + 92, y + 12), (30 + w + 60, y + alto_linea + 12), (42, y + alto_linea + 12)],
                       fill=(0, 0, 0, 150))
            y += alto_linea + 8
        img.alpha_composite(capa.filter(ImageFilter.GaussianBlur(8)))
        d = ImageDraw.Draw(img)
        for linea, x, y, w, n in cajas:
            amarillo = n == len(cajas) - 1
            d.polygon([(x, y), (x + w + 84, y), (x + w + 50, y + alto_linea), (x, y + alto_linea)],
                      fill=(218, 184, 104) if amarillo else ROJO)
            d.text((x + 26, y + alto_linea * 0.04), linea, font=f, fill=(10, 14, 30) if amarillo else BLANCO)
        # Lugar, encima del gancho
        lugar = str((saludo.get("miniatura") or {}).get("lugar") or ", ".join(partes[cual]["lugar"].split(",")[:2])).upper().strip()
        if lugar:
            fl = ImageFont.truetype(ruta_fuente("titular"), 34)
            y = cajas[0][2] - 58
            w = d.textlength(lugar, font=fl)
            d.rectangle([30, y, 30 + w + 74, y + 50], fill=(9, 11, 16))
            d.ellipse([44, y + 9, 68, y + 33], fill=ROJO)
            d.polygon([(46, y + 27), (66, y + 27), (56, y + 43)], fill=ROJO)
            d.ellipse([51, y + 16, 61, y + 26], fill=BLANCO)
            d.text((82, y + 25), lugar, font=fl, fill=BLANCO, anchor="lm")
        # Mapa redondo arriba a la derecha
        mapa = crear_mapa(partes[cual]["lugar"], "miniatura_mapa.jpg", letrero=False) if partes[cual]["lugar"] and foto is not None else None
        if mapa:
            m = Image.open(mapa).convert("RGB").crop((690, 210, 1230, 750)).resize((230, 230), Image.LANCZOS)
            redondo = Image.new("L", (460, 460), 0)
            ImageDraw.Draw(redondo).ellipse([0, 0, 459, 459], fill=255)
            d.ellipse([W - 266, 18, W - 18, 266], fill=(218, 184, 104))
            img.paste(m, (W - 257, 27), redondo.resize((230, 230), Image.LANCZOS))
        d = ImageDraw.Draw(img)
        fm, fd = ImageFont.truetype(ruta_fuente("titular"), 28), ImageFont.truetype(ruta_fuente("titular"), 20)
        w1, w2 = d.textlength("BÚHO NOTICIAS", font=fm), d.textlength(fecha.upper(), font=fd)
        d.rectangle([28, 28, 28 + w1 + 32, 72], fill=(0, 0, 0))
        d.text((44, 50), "BÚHO NOTICIAS", font=fm, fill=BLANCO, anchor="lm")
        d.rectangle([28, 72, 28 + w2 + 32, 104], fill=ROJO)
        d.text((44, 88), fecha.upper(), font=fd, fill=BLANCO, anchor="lm")
        d.rectangle([0, 0, W - 1, H - 1], outline=(218, 184, 104), width=10)
        img.convert("RGB").save("miniatura.jpg", quality=93)
        if credito and credito not in creditos:
            creditos.append(credito)
        print("Miniatura lista:", texto, "|", lugar)
    except Exception as error:
        print("No pude hacer la miniatura:", type(error).__name__, str(error)[:200])


def guardar_lista(partes, fecha):
    # Lista de noticias del día, con el enlace de donde salió cada una para poder comprobarla
    fuentes = []
    if os.path.exists("fuentes.json"):
        with open("fuentes.json", encoding="utf-8") as archivo:
            fuentes = json.load(archivo)
    lineas = [f"BÚHO NOTICIAS - {fecha}", "", "ANUNCIO PARA COPIAR:", "", "Hoy en Búho Noticias:"]
    lineas += ["• " + p["titulo"] for p in partes[1:]] + ["", "", "PARA REVISAR ANTES DE PUBLICAR (noticia y de dónde salió):"]
    for n, p in enumerate([x for x in partes[1:] if not x.get("palabra")], 1):
        de = next((f for f in fuentes if f.get("inicio") and p["texto"].startswith(f["inicio"][:50])), None)
        lineas += ["", f"{n}. {p['titulo']}", "   " + p["texto"]]
        lineas.append(f"   FUENTE: {de['medio']} - {de['titulo']}\n   {de['enlace']}" if de
                      else "   FUENTE: no la pude identificar; revísela con más cuidado")
    with open("lista_noticias.txt", "w", encoding="utf-8") as archivo:
        archivo.write("\n".join(lineas) + "\n")


def guardar_descripcion(partes, fecha):
    # Texto aparte para copiar en YouTube, Instagram y TikTok: temas, fuentes y créditos
    fuentes = []
    if os.path.exists("fuentes.json"):
        with open("fuentes.json", encoding="utf-8") as archivo:
            fuentes = json.load(archivo)
    temas = [p["titulo"] for p in partes[1:]]
    medios = list(dict.fromkeys(f["medio"] for f in fuentes))
    lineas = ["===== PARA YOUTUBE (descripción) =====", "", f"Búho Noticias Nacional - {fecha}", "", "En este noticiero:"]
    lineas += ["- " + t for t in temas]
    if fuentes:
        lineas += ["", "Fuentes de las noticias:"] + list(dict.fromkeys(f"- {f['medio']}: {f['enlace']}" for f in fuentes))
    lineas += ["", "Voz creada con inteligencia artificial. Las imágenes son de archivo o ilustrativas.",
               "Imágenes: Pixabay, Pexels, Wikimedia Commons y Openverse."]
    if any(seccion_de(p) == "economia" for p in partes):
        lineas.append("Valores de la cinta: TRM de la Superintendencia Financiera de Colombia (datos.gov.co); "
                      "otras monedas, calculadas con tasas del Banco Central Europeo (frankfurter.dev).")
    if mapas_hechos:
        lineas.append("Mapas: © colaboradores de OpenStreetMap (openstreetmap.org/copyright)")
    if creditos:
        lineas += ["", "Créditos de las fotos:"] + ["- " + c for c in creditos]
    lineas += ["", "", "===== PARA INSTAGRAM Y TIKTOK (texto corto) =====", "", f"Búho Noticias - {fecha}", ""]
    lineas += ["• " + t for t in temas[:6]]
    if medios:
        lineas += ["", "Fuentes: " + ", ".join(medios)]
    lineas += ["Voz con IA. Imágenes de archivo: Pixabay, Wikimedia Commons y Openverse; mapas: OpenStreetMap.", "",
               "#Noticias #Colombia #BuhoNoticias"]
    lineas += ["", "", "===== TEXTO PARA CADA CLIP VERTICAL (TikTok, Reels, Shorts, Facebook) ====="]
    etiquetas = {"nacional": "#Colombia", "internacional": "#Mundo", "deportes_nacional": "#FutbolColombiano",
                 "deportes_internacional": "#Futbol", "economia": "#Economia", "salud": "#Salud", "ciencia": "#Ciencia", "tecnologia": "#Tecnologia",
                 "palabra": "#PalabraDelDia"}
    for n, p in enumerate([x for x in partes[1:] if not x.get("palabra")], 1):
        primera = re.split(r"(?<=[.!?])\s+", p["texto"])[0]
        lineas += ["", f"--- Clip {n:02d} ---", p["titulo"], primera,
                   f"{etiquetas.get(seccion_de(p), '#Actualidad')} #Noticias #BuhoNoticias"]
    with open("descripcion.txt", "w", encoding="utf-8") as archivo:
        archivo.write("\n".join(lineas) + "\n")
    print("Descripción guardada:", len(creditos), "créditos de fotos y", len(fuentes), "fuentes")


# El búho del comienzo (2 segundos, cuando los ojos enfocan) y el del final van como dos tomas más del noticiero:
# así no hay que volver a armar el video y no se puede congelar. Para apagarlos: False
PONER_BUHOS = True
LETRERO_CON_SECCION = False     # el letrero de abajo dice la sección (nacional, internacional, economía...)
BUHO_DEL_COMIENZO = True       # cortico y con transición suave, en los dos (Carlos, 30 de diciembre)


def buho_suave(buho, primera):
    # El búho se acerca y se va convirtiendo, sin corte ni pantalla negra, en la primera imagen del saludo
    try:
        largo, cruce = duracion("toma_intro.mp4"), 0.6
        cuadros = round(largo * FPS)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", primera, "-frames:v", "1", "primer_cuadro.png"], check=True, timeout=60)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "1.0", "-i", "intro.mp4", "-loop", "1", "-framerate", str(FPS), "-i", "primer_cuadro.png",
                        "-filter_complex",
                        f"[0:v]fps={FPS},scale=3840:2160:flags=bicubic,setsar=1,zoompan=z='1+0.30*pow(on/{cuadros},2)':x='iw/2-(iw/zoom/2)':y='ih*0.42-(ih/zoom*0.42)'"
                        f":d=1:s={ANCHO}x{ALTO}:fps={FPS},fade=t=in:st=0:d=0.2,format=gbrp[a];[1:v]scale={ANCHO}:{ALTO},setsar=1,format=gbrp,trim=duration={largo:.3f}[b];"
                        f"[a][b]xfade=transition=fade:duration={cruce}:offset={largo - cruce:.3f},format=yuv420p[v]",
                        "-map", "[v]", "-an", "-frames:v", str(cuadros), "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "toma_buho.mp4"],
                       check=True, timeout=240)
        if duracion("toma_buho.mp4") > largo - 0.1:
            os.replace("toma_buho.mp4", buho)
    except Exception as error:
        print("El búho queda con su entrada normal:", type(error).__name__, str(error)[:150])


def entrada_y_cierre(tomas, audios):
    # (archivo, desde, cuánto dura)
    listas = {}
    for nombre, desde, largo in (("intro", 1.0, 1.6), ("cierre", 0.0, 2.0)):
        if nombre == "intro" and not BUHO_DEL_COMIENZO:
            continue
        try:
            largo = min(largo, duracion(f"{nombre}.mp4") - desde - 0.05)
            cuadros = int(largo * FPS)
            largo = cuadros / FPS
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{desde}", "-i", f"{nombre}.mp4", "-vf",
                            f"fps={FPS},scale={ANCHO}:{ALTO},setsar=1,format=yuv420p,tpad=stop_mode=clone:stop_duration=1,"
                            f"fade=t=in:st=0:d=0.3,fade=t=out:st={largo - 0.4:.3f}:d=0.4", "-an", "-frames:v", str(cuadros),
                            "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", f"toma_{nombre}.mp4"],
                           check=True, timeout=240)
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{desde}", "-i", f"{nombre}.mp4", "-vn", "-af",
                            f"apad,atrim=0:{largo:.4f},afade=t=out:st={largo - 0.4:.3f}:d=0.4", "-ar", "44100", "-ac", "2",
                            "-c:a", "pcm_s16le", f"audio_{nombre}.wav"], check=True, timeout=240)
            if video_sirve(f"toma_{nombre}.mp4"):
                listas[nombre] = (f"toma_{nombre}.mp4", f"audio_{nombre}.wav")
        except Exception as error:
            print("Sigo sin", nombre, type(error).__name__, str(error)[:150])
    if "intro" in listas:
        buho_suave(listas["intro"][0], tomas[0])
        tomas, audios = [listas["intro"][0]] + tomas, [listas["intro"][1]] + audios
    if "cierre" in listas:
        tomas, audios = tomas + [listas["cierre"][0]], audios + [listas["cierre"][1]]
    print("Búho puesto en:", ", ".join(listas) or "ninguna parte")
    return tomas, audios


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
            partes[-2]["sin_despedida"] = partes[-2]["texto"]
            partes[-2]["texto"] += " " + ultima_parte["texto"]
            partes.pop()
            print("La despedida quedó unida a la última noticia")
    segundo = None
    try:
        segundo = alinear(partes, total_voz)
        inicios, cuenta = [], 0
        for p in partes:
            inicios.append(cuenta)
            cuenta += len(palabras_de(p["texto"]))
        cortes = [0.0] + [segundo(n) for n in inicios[1:]] + [total_voz]
        if any(b - a < 1 for a, b in zip(cortes, cortes[1:])):
            raise ValueError("los cortes quedaron muy juntos")
        print("Cortes exactos de las noticias:", [round(x, 1) for x in cortes])
    except Exception as error:
        print("No pude oír la voz, calculo los cortes:", type(error).__name__, str(error)[:200])
        segundo = None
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
    # Primero se consiguen las imágenes de todas las noticias: el comienzo usa las de sus titulares
    materiales = {}
    for indice, parte in enumerate(partes):
        if indice > 0 or ultima == 0:
            materiales[indice] = [] if parte.get("palabra") else material_de_parte(parte, voces[indice][1])
    registros = {}
    avisos = momentos_de_aviso(partes, [v[1] for v in voces])
    for indice, parte in enumerate(partes):
        if indice > 0:
            imagen = f"cortinilla_{indice:02d}.png"
            seccion = seccion_de(parte)
            if parte.get("palabra"):
                tarjeta_palabra(parte["palabra"], "", "", imagen)
            elif parte.get("central"):
                tarjeta_palabra("", "", fecha, imagen, titular=parte["titulo"])
            else:
                cortinilla(parte["titulo"], fecha, imagen, seccion)
            inicio = round(tiempo * FPS)
            tiempo += duracion_transicion
            cuadros = max(1, round(tiempo * FPS) - inicio)
            tomas.append(hacer_cortinilla(numero, imagen, cuadros, "sencilla" if parte.get("central") else seccion))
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
        if indice == 0 and ultima > 0:
            nuevas = hacer_comienzo(numero, partes, materiales, fecha, voces[0][1], segundo)
            tomas += nuevas
            audios.append(voces[0][0])
            tiempo += voces[0][1]
            numero += len(nuevas)
            continue
        capa = f"rotulo_{indice:02d}.png"
        if LETRERO_CON_SECCION:
            rotulo(parte["titulo"], fecha, capa, marca=ETIQUETAS.get(str(parte.get("seccion")), "NOTICIERO"))
        else:
            rotulo(parte["titulo"], fecha, capa)
        nombre_voz, largo = voces[indice]
        aprobados = materiales[indice]
        audios.append(nombre_voz)
        # Tantas tomas como imágenes distintas haya: ninguna se repite
        nuevas = len({(c["tipo"], c["id"]) for c in aprobados if (c["tipo"], c["id"]) not in usados})
        nuevas += (len(parte["lugar"].split(",")) > 1) + len(parte["banderas"])
        # Cuando ella empieza la despedida, sale la pantalla de "suscríbete": las fotos de la última noticia van solo hasta ahí
        largo_despedida = 0
        if parte.get("sin_despedida") and not parte.get("palabra"):
            n1, n2 = len(palabras_de(parte["sin_despedida"])), len(palabras_de(parte["texto"]))
            desde_n = sum(len(palabras_de(p["texto"])) for p in partes[:indice])
            primero = segundo(desde_n + n1) - cortes[indice] if segundo else largo * n1 / n2
            if 1 < primero < largo - 1:
                largo, largo_despedida = primero, largo - primero
        cantidad = max(1, min(round(largo / SEGUNDOS_POR_TOMA), max(nuevas, math.ceil(largo / 8))))
        duraciones = None
        if parte.get("palabra"):
            cantidad = 1
            if parte.get("sin_despedida"):
                # Cuando ella empieza la despedida, sale la pantalla de "suscríbete"
                n1, n2 = len(palabras_de(parte["sin_despedida"])), len(palabras_de(parte["texto"]))
                antes_de = sum(len(palabras_de(p["texto"])) for p in partes[:indice])
                primero = segundo(antes_de + n1) - cortes[indice] if segundo else largo * n1 / n2
                if 1 < primero < largo - 1:
                    cantidad, duraciones = 2, [primero, largo - primero]
        largo_cinta, comienzo_nota = 0, tiempo
        if seccion_de(parte) == "economia":
            largo_cinta = crear_cinta(valores_del_dia(), [p["titulo"] for p in partes[1:] if p is not parte and not p.get("palabra")
                                                            and p["seccion"] != "despedida"])
        antes = sum(len(palabras_de(p["texto"])) for p in partes[:indice])
        plan = planear_tomas(indice, parte, aprobados, cantidad, segundo, antes, cortes[indice], largo)
        if not parte.get("palabra") and segundo:
            try:
                plan, a_tiempo = al_nombrarse(plan, parte.get("momentos") or {}, cantidad, largo)
                if a_tiempo:
                    duraciones, cantidad = a_tiempo, len(a_tiempo)
            except Exception as error:
                print("Dejo las tomas parejas en", parte["titulo"], type(error).__name__, str(error)[:100])
        if not parte.get("palabra"):
            puestas = {id(x) for x in plan.values()}
            sobran = len({(x["tipo"], x["id"]) for x in aprobados if id(x) not in puestas and not x.get("persona") and (x["tipo"], x["id"]) not in usados})
            sobran -= len(duraciones or range(cantidad)) - len(plan)      # las que ya tienen puesto
            plan, duraciones = banderas_cortas(plan, duraciones or [largo / cantidad] * cantidad, sobran)
            cantidad = len(duraciones)
        anterior, por_armar = None, []
        bandera_puesta = any(isinstance(x, str) and "bandera" in x for x in plan.values())
        planeadas = {id(c) for c in plan.values() if isinstance(c, dict)}
        for k in range(cantidad):
            inicio = round(tiempo * FPS)
            tiempo += duraciones[k] if duraciones else largo / cantidad
            cuadros = max(1, round(tiempo * FPS) - inicio)
            tipo, archivo, capa_toma, credito = "foto", None, capa, ""
            if parte.get("palabra") and k == 1:
                archivo = tarjeta_suscribete("suscribete.jpg")
            elif parte.get("palabra"):
                archivo = tarjeta_palabra(parte["palabra"], parte["frase"], parte["autor"], "palabra.jpg")
            elif isinstance(plan.get(k), str):
                archivo = plan[k]
            elif k in plan:
                archivo = bajar(numero, plan[k])
                if not archivo and plan[k].get("persona"):
                    # Esa foto falló: otra de la MISMA persona; si no hay, una de la noticia, sin el nombre de la persona
                    for c in [c for c in aprobados if c.get("persona") == plan[k]["persona"] and (c["tipo"], c["id"]) not in usados]:
                        archivo = bajar(numero, c)
                        if archivo:
                            plan[k] = c
                            break
                    if not archivo:
                        print("Sin otra foto, va una de la noticia:", plan.pop(k)["persona"])
                if archivo and isinstance(plan.get(k), dict):
                    persona = plan[k].get("persona")
                    print(f"Toma {numero}: '{persona or parte['escenas'][plan[k]['escena']]}' cuando se nombra | {str(plan[k].get('id'))[:70]}")
                    tipo, credito = plan[k]["tipo"], plan[k].get("credito", "")
                    if parte.get("cargos", {}).get(persona):
                        capa_toma = con_letrero(capa, persona, parte["cargos"][persona],
                                                f"letrero_{numero:03d}.png", parte["paises"].get(persona, ""))
            if not archivo:
                # Las fotos de personas solo salen con su letrero y cuando las nombran
                otras = [c for c in aprobados if id(c) not in planeadas and not parte.get("cargos", {}).get(c.get("persona"))]
                tipo, archivo = material_de_toma(numero, otras, parte, k)
                credito = ultimo_credito
                if not archivo and not bandera_puesta and (es_colombia(parte["pais"]) or not anterior):
                    bandera_puesta = True
                    archivo = bandera_de(parte, f"bandera_{numero:03d}.jpg")
                    tipo, credito = "foto" if archivo else "color", ""
                if not archivo and not anterior:
                    archivo = globo_dorado(f"bandera_globo_{numero:03d}.jpg")
                    tipo, credito = "foto" if archivo else "color", ""
                if not archivo and anterior:
                    # No hay más fotos: la anterior se queda más tiempo, en vez de repetir una o poner un letrero
                    print(f"Toma {numero}: no quedan fotos nuevas, la anterior dura más")
                    if es_bandera(anterior["archivo"]) and len(por_armar) > 1:
                        # La que se alarga es la imagen de antes, nunca la bandera, que entra un poco después
                        previa = por_armar[-2][0]
                        previa["cuadros"] += cuadros
                        registros[indice][-2]["cuadros"] = previa["cuadros"]
                        por_armar[-1] = (anterior, por_armar[-1][1] + cuadros / FPS)
                    else:
                        anterior["cuadros"] += cuadros
                        registros[indice][-1]["cuadros"] = anterior["cuadros"]
                    anterior["sale_suave"] = k == cantidad - 1 and indice < ultima
                    continue
            quien = plan[k].get("persona") if isinstance(plan.get(k), dict) else ""
            registros.setdefault(indice, []).append(
                {"tipo": tipo, "archivo": archivo, "cuadros": cuadros, "credito": credito if archivo else "",
                 "persona": quien or "", "cargo": parte["cargos"].get(quien, ""), "pais": parte["paises"].get(quien, "")})
            if credito and archivo:
                capa_toma = con_credito(capa_toma, credito, f"credito_{numero:03d}.png")
            if tipo == "foto" and archivo and (quien or (parte.get("equipos") and es_vertical(archivo))):
                archivo = cara_completa(archivo, f"cara_{numero:03d}.jpg", 2880, 1620)
            anterior = {"numero": numero, "tipo": tipo, "archivo": archivo, "cuadros": cuadros, "capa": capa_toma,
                        "entra_suave": k == 0 and indice > 0, "sale_suave": k == cantidad - 1 and indice < ultima}
            # Se arman al final de la noticia, cuando ya se sabe cuánto dura cada una
            por_armar.append((anterior, inicio / FPS - comienzo_nota))
            numero += 1
        for toma, desde in por_armar:
            if parte.get("palabra"):
                tomas.append(hacer_cortinilla(toma["numero"], toma["archivo"], toma["cuadros"],
                                              "suscribete" if toma["archivo"] == "suscribete.jpg" else "palabra"))
                continue
            tomas.append(hacer_toma(**toma))
            if largo_cinta:
                poner_cinta(tomas[-1], desde, toma["cuadros"], largo_cinta)
            if indice in avisos:
                poner_aviso(tomas[-1], toma["cuadros"], desde, *avisos[indice])
        if largo_despedida:
            inicio = round(tiempo * FPS)
            tiempo += largo_despedida
            tomas.append(hacer_cortinilla(numero, tarjeta_suscribete("suscribete.jpg"), max(1, round(tiempo * FPS) - inicio), "suscribete"))
            numero += 1
    if PONER_BUHOS:
        tomas, audios = entrada_y_cierre(tomas, audios)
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
    hacer_clips(partes, registros, voces, cortes, segundo, fecha)
    hacer_miniatura(partes, registros, fecha)
    guardar_lista(partes, fecha)
    guardar_descripcion(partes, fecha)
    if sin_foto:
        print("PERSONAS SIN FOTO LIBRE HOY:", "; ".join(sin_foto))
    print(f"Tiempo total: {(time.time() - INICIO) / 60:.0f} minutos")
    print("Video listo con", len(tomas), "tomas y", len(partes) - 1, "transiciones")


# ---------- Desde aquí es solo del nacional: el internacional lee hasta esta línea ----------
# Carlos pidió (22 de diciembre) la misma línea gráfica en los dos: negro, grafito y dorado. Solo cambia el nombre
with open("internacional/grafica.py", encoding="utf-8") as _f:
    exec(compile(_f.read().replace("INTERNACIONAL", "NACIONAL"), "grafica", "exec"))
LETRERO_CON_SECCION = True
principal()
