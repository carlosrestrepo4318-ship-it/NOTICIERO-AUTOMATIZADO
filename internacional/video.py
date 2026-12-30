# NOTICIERO INTERNACIONAL. Usa el mismo programa del nacional (../video.py), con el mismo diseño negro y dorado,
# noticias del mundo, la entrada y el cierre con el búho. Lo que se mejore en el nacional también le sirve a este.
import os

AQUI = os.path.dirname(os.path.abspath(__file__))
os.chdir(AQUI)
if os.path.isdir("../personas") and not os.path.exists("personas"):
    os.symlink("../personas", "personas")

with open("../video.py", encoding="utf-8") as _f:
    fuente_video = _f.read()
fuente_video = fuente_video[:fuente_video.index("# ---------- Desde aquí es solo del nacional")]


def cambiar(antes, despues, obligatorio=True):
    global fuente_video
    if antes not in fuente_video:
        if obligatorio:
            raise SystemExit("El nacional cambió y no encuentro esta parte: " + antes[:80])
        print("AVISO, no encontré para cambiar:", antes[:80])
    fuente_video = fuente_video.replace(antes, despues)


# ---------- Lo que cambia ----------
cambiar("PUESTO_CENTRAL = 6", "PUESTO_CENTRAL = 7")
# ---------- Palabras y reglas: noticias del mundo ----------
cambiar("un noticiero colombiano", "un noticiero internacional en español")
cambiar('("Colombia" para el saludo, la despedida y toda noticia nacional)', '("World" para el saludo y la despedida)')
cambiar('"nacional", "internacional", "economia", "deportes_nacional", "deportes_internacional",',
        '"internacional", "economia", "deportes_internacional",')
cambiar("TODOS los países que nombra el párrafo distintos de Colombia, máximo 4", "TODOS los países que nombra el párrafo, máximo 4")
cambiar('str(p.get("pais") or "Colombia")', 'str(p.get("pais") or "World")')
cambiar('cortinilla("Búho Noticias", fecha, "comienzo.png", "nacional")',
        'cortinilla("Búho Noticias Internacional", fecha, "comienzo.png", "internacional")')
cambiar('hacer_cortinilla(numero, "comienzo.png", marcas[0], "nacional", ',
        'hacer_cortinilla(numero, "comienzo.png", marcas[0], "internacional", ')
cambiar('not bandera_puesta and (es_colombia(parte["pais"]) or not anterior)', '(not anterior or (not bandera_puesta and parte["banderas"]))')
cambiar("Búho Noticias Nacional", "Búho Noticias Internacional")
cambiar("#Noticias #Colombia #BuhoNoticias", "#Noticias #Mundo #BuhoNoticias")
cambiar("Valores de la cinta: TRM de la Superintendencia Financiera de Colombia (datos.gov.co); ", "Valores de la cinta: ")
cambiar("otras monedas, calculadas con tasas del", "tasas de cambio del")
exec(compile(fuente_video, "video_nacional", "exec"))
with open("grafica.py", encoding="utf-8") as _f:
    exec(compile(_f.read(), "grafica", "exec"))

_groq_original, _del_lugar_original = preguntar_groq, es_del_lugar


fotos_con_groq = 0
MAXIMO_FOTOS_CON_GROQ = 16      # el cupo del día es uno solo para los dos noticieros: se deja de sobra para el nacional


def preguntar_groq(contenido, *a, **k):
    global fotos_con_groq
    if isinstance(contenido, list):
        fotos_con_groq += 1
        if fotos_con_groq > MAXIMO_FOTOS_CON_GROQ:
            return None      # de ahí en adelante las revisa CLIP
    return _groq_original(contenido, *a, **k)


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


if __name__ == "__main__":
    principal()
