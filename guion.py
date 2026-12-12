import os
import urllib.parse
import feedparser
import requests

COLOMBIA = "&hl=es-419&gl=CO&ceid=CO:es-419"
MUNDO = "&hl=es-419&gl=US&ceid=US:es-419"
TEMA = "https://news.google.com/rss/headlines/section/topic/"

def busqueda(sitios, region=COLOMBIA):
    consulta = " OR ".join("site:" + s for s in sitios) + " when:1d"
    return "https://news.google.com/rss/search?q=" + urllib.parse.quote(consulta) + region

NACIONALES = busqueda(["redmas.com.co", "eltiempo.com", "elespectador.com", "lasillavacia.com"])
INTERNACIONALES = busqueda(["bbc.com/mundo", "dw.com/es", "france24.com/es", "efe.com"])
DEPORTES_COLOMBIA = TEMA + "SPORTS?" + COLOMBIA[1:]
DEPORTES_MUNDO = TEMA + "SPORTS?" + MUNDO[1:]
SALUD = TEMA + "HEALTH?" + COLOMBIA[1:]
TECNOLOGIA = TEMA + "TECHNOLOGY?" + COLOMBIA[1:]
FARANDULA = TEMA + "ENTERTAINMENT?" + COLOMBIA[1:]

def titulares(url, cantidad):
    return "\n".join("- " + e.title for e in feedparser.parse(url).entries[:cantidad])

lista_nacional = titulares(NACIONALES, 6)
lista_internacional = titulares(INTERNACIONALES, 4)
lista_dep_nacional = titulares(DEPORTES_COLOMBIA, 2)
lista_dep_internacional = titulares(DEPORTES_MUNDO, 2)
lista_otros = "\n".join([
    titulares(SALUD, 3),
    titulares(TECNOLOGIA, 3),
    titulares(FARANDULA, 3),
])

prompt = f"""Eres el redactor de un noticiero colombiano serio. Con estos titulares
escribe un guion para leer en voz alta de unos 3 a 4 minutos, en español.
Orden: saludo, noticias nacionales, noticias internacionales,
deportes nacionales, deportes internacionales, otros temas y despedida.
Escoge las 5 nacionales y las 3 internacionales más importantes.
En "otros temas" escoge solo las una o dos noticias más fuertes del día
entre salud, tecnología y farándula; ignora las demás.
Cuando sea útil, menciona el medio que dio la noticia.
No inventes datos que no estén en los titulares.
Usa frases cortas. Si dos titulares hablan de lo mismo, menciónalo una sola vez.
Escribe solo el texto que se va a leer, sin acotaciones.

Noticias nacionales:
{lista_nacional}

Noticias internacionales:
{lista_internacional}

Deportes nacionales:
{lista_dep_nacional}

Deportes internacionales:
{lista_dep_internacional}

Otros temas (salud, tecnología y farándula):
{lista_otros}"""

modelo = os.environ.get("GEMINI_MODEL", "gemini-flash-latest")
url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"
respuesta = requests.post(
    url,
    headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
    json={"contents": [{"parts": [{"text": prompt}]}]},
    timeout=120,
)
respuesta.raise_for_status()
guion = respuesta.json()["candidates"][0]["content"]["parts"][0]["text"]

with open("guion.txt", "w", encoding="utf-8") as f:
    f.write(guion)
print(guion)
