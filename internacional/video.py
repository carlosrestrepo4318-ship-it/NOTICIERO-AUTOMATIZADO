# NOTICIERO INTERNACIONAL. Usa el mismo programa del nacional (../video.py), con su propio diseño negro y dorado,
# noticias del mundo, la entrada y el cierre con el búho. Lo que se mejore en el nacional también le sirve a este.
import os

AQUI = os.path.dirname(os.path.abspath(__file__))
os.chdir(AQUI)
if os.path.isdir("../personas") and not os.path.exists("personas"):
    os.symlink("../personas", "personas")

with open("../video.py", encoding="utf-8") as _f:
    fuente_video = _f.read()
fuente_video = fuente_video[:fuente_video.rindex("principal()")]


def cambiar(antes, despues, obligatorio=True):
    global fuente_video
    if antes not in fuente_video:
        if obligatorio:
            raise SystemExit("El nacional cambió y no encuentro esta parte: " + antes[:80])
        print("AVISO, no encontré para cambiar:", antes[:80])
    fuente_video = fuente_video.replace(antes, despues)


# ---------- Colores: negro, grafito y dorado ----------
cambiar("ROJO = (225, 6, 44)", "ROJO = (164, 124, 44)")
cambiar("ROJO_OSCURO = (150, 0, 24)", "ROJO_OSCURO = (112, 82, 26)")
cambiar("AZUL_NOCHE = (6, 12, 26)", "AZUL_NOCHE = (9, 11, 16)")
cambiar("AZUL_TINTA = (10, 22, 48)", "AZUL_TINTA = (20, 24, 32)")
for azul, negro in {"(22, 52, 112, 255)": "(14, 17, 23, 255)", "(22, 52, 112)": "(20, 24, 32)", "(24, 52, 104)": "(38, 40, 48)",
                    "(26, 54, 108)": "(38, 40, 48)", "(20, 44, 92)": "(40, 40, 44)", "(16, 34, 72)": "(24, 28, 36)",
                    "(16, 40, 96)": "(14, 17, 23)", "(8, 18, 48)": "(9, 11, 16)", "(6, 16, 40)": "(9, 11, 16)",
                    "(255, 205, 60)": "(232, 205, 140)", "(255, 212, 0)": "(218, 184, 104)",
                    "(90, 140, 225, 200)": "(150, 156, 168, 200)", "(70, 130, 255, 60)": "(201, 166, 82, 50)",
                    "(255, 90, 110)": "(232, 205, 140)", "0x0b2447": "0x090b10"}.items():
    cambiar(azul, negro, obligatorio=False)

# ---------- Palabras y reglas: noticias del mundo ----------
cambiar("un noticiero colombiano", "un noticiero internacional en español")
cambiar('("Colombia" para el saludo, la despedida y toda noticia nacional)', '("World" para el saludo y la despedida)')
cambiar('"nacional", "internacional", "economia", "deportes_nacional", "deportes_internacional",',
        '"internacional", "economia", "deportes_internacional",')
cambiar("TODOS los países que nombra el párrafo distintos de Colombia, máximo 4", "TODOS los países que nombra el párrafo, máximo 4")
cambiar('str(p.get("pais") or "Colombia")', 'str(p.get("pais") or "World")')
cambiar('cortinilla("Búho Noticias", fecha, "comienzo.png", "nacional")',
        'cortinilla("Búho Noticias Internacional", fecha, "comienzo.png", "internacional")')
cambiar('hacer_cortinilla(numero, "comienzo.png", marcas[0], "nacional")',
        'hacer_cortinilla(numero, "comienzo.png", marcas[0], "internacional")')
cambiar('not bandera_puesta and (es_colombia(parte["pais"]) or not anterior)', '(not anterior or (not bandera_puesta and parte["banderas"]))')
# El mapa chiquito del país va a la derecha, porque a la izquierda está el logo
cambiar("mapa.paste(chico, (90, 90))", "mapa.paste(chico, (1420, 90))")
cambiar("d.rectangle([84, 84, 495, 495], outline=BLANCO, width=6)", "d.rectangle([1414, 84, 1825, 495], outline=BLANCO, width=6)")
cambiar('d.text((1500, 180), "© OpenStreetMap"', 'd.text((1600, 820), "© OpenStreetMap"')
cambiar("Búho Noticias Nacional", "Búho Noticias Internacional")
cambiar("#Noticias #Colombia #BuhoNoticias", "#Noticias #Mundo #BuhoNoticias")
cambiar("Valores de la cinta: TRM de la Superintendencia Financiera de Colombia (datos.gov.co); ", "Valores de la cinta: ")
cambiar("otras monedas, calculadas con tasas del", "tasas de cambio del")
# La entrada y el cierre con el búho van como dos tomas más: así no hay que volver a armar el video
cambiar('    with open("lista.txt", "w") as lista:\n', '    tomas, audios = entrada_y_cierre(tomas, audios)\n    with open("lista.txt", "w") as lista:\n')

exec(compile(fuente_video, "video_nacional", "exec"))
with open("grafica.py", encoding="utf-8") as _f:
    exec(compile(_f.read(), "grafica", "exec"))

_groq_original, _del_lugar_original = preguntar_groq, es_del_lugar


def preguntar_groq(contenido, *a, **k):
    # El cupo de Groq para mirar fotos es uno solo y lo necesita el nacional de las 7: aquí las revisa CLIP
    return None if isinstance(contenido, list) else _groq_original(contenido, *a, **k)


def es_del_lugar(c, parte):
    return True if parte["pais"] == "World" else _del_lugar_original(c, parte)


def bandera_de(parte, salida):
    # La bandera del primer país que nombra; si no nombra ninguno, el globo dorado del noticiero
    codigo = str((parte["banderas"] or [{}])[0].get("codigo") or "")
    archivo = toma_bandera(codigo, salida) if len(codigo) == 2 else None
    if archivo:
        return archivo
    img = degradado_h(ANCHO, ALTO, GRAFITO, CARBON).convert("RGBA")
    globo = Image.new("RGBA", (ANCHO * 2, ALTO * 2), (0, 0, 0, 0))
    dibujar_globo_puntos(globo, 960, 460, 360, 40, ORO, 2)
    img.alpha_composite(globo.resize((ANCHO, ALTO), Image.LANCZOS))
    img.convert("RGB").save(salida, quality=95)
    return salida


def con_credito(capa, credito, salida):
    # Arriba a la derecha, porque a la izquierda va el logo
    texto = texto_credito(credito)
    img = Image.open(capa).convert("RGBA")
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(ruta_fuente("texto"), 22)
    w = d.textlength(texto, font=f)
    d.rectangle([ANCHO - 84 - w, 56, ANCHO - 60, 92], fill=(0, 0, 0, 130))
    d.text((ANCHO - 72 - w, 60), texto, font=f, fill=(255, 255, 255, 230))
    img.save(salida)
    return salida


def valores_del_dia():
    # Para un público de todo el mundo: cuánto vale un dólar en las monedas más usadas (Banco Central Europeo)
    try:
        r = requests.get(MONEDAS, headers=CABECERA, timeout=30,
                         params={"base": "USD", "symbols": "EUR,GBP,JPY,CNY,MXN,BRL"}).json()
        hoy = datetime.datetime.now(ZoneInfo("America/Bogota")).date()
        if not 0 <= (hoy - datetime.datetime.strptime(r["date"], "%Y-%m-%d").date()).days <= 6:
            return []

        def numero(v):
            return f"{v:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
        valores = [(nombre, numero(1 / r["rates"][codigo]) + " DÓLARES", 0)
                   for codigo, nombre in (("EUR", "1 EURO"), ("GBP", "1 LIBRA")) if r["rates"].get(codigo)]
        valores += [("1 DÓLAR", numero(r["rates"][codigo]) + " " + nombre, 0)
                    for codigo, nombre in (("JPY", "YENES"), ("CNY", "YUANES"), ("MXN", "PESOS MEXICANOS"), ("BRL", "REALES"))
                    if r["rates"].get(codigo)]
        print("Cinta:", valores)
        return valores
    except Exception as error:
        print("Cinta: no pude leer las monedas:", type(error).__name__, str(error)[:100])
        return []


def entrada_y_cierre(tomas, audios):
    # (archivo, desde, cuánto dura)
    listas = {}
    for nombre, desde, largo in (("intro", 0.0, 3.0), ("cierre", 0.0, 3.0)):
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
        tomas, audios = [listas["intro"][0]] + tomas, [listas["intro"][1]] + audios
    if "cierre" in listas:
        tomas, audios = tomas + [listas["cierre"][0]], audios + [listas["cierre"][1]]
    print("Búho puesto en:", ", ".join(listas) or "ninguna parte")
    return tomas, audios


if __name__ == "__main__":
    principal()
