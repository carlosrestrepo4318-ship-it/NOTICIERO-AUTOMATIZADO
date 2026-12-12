import os
import feedparser
import requests

FUENTES = [
    "https://news.google.com/rss?hl=es-419&gl=CO&ceid=CO:es-419",
]

noticias = []
for url in FUENTES:
    for entrada in feedparser.parse(url).entries[:8]:
        noticias.append("- " + entrada.title)
lista = "\n".join(noticias)

prompt = f"""Eres el redactor de un noticiero colombiano. Con estos titulares
escribe un guion para leer en voz alta de unos 2 minutos, en español,
con saludo, las noticias en frases cortas y una despedida.
Escribe solo el texto que se va a leer, sin acotaciones.

Titulares:
{lista}"""

modelo = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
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
print(guion)import os
import feedparser
import requests

FUENTES = [
    "https://news.google.com/rss?hl=es-419&gl=CO&ceid=CO:es-419",
]

noticias = []
for url in FUENTES:
    for entrada in feedparser.parse(url).entries[:8]:
        noticias.append("- " + entrada.title)
lista = "\n".join(noticias)

prompt = f"""Eres el redactor de un noticiero colombiano. Con estos titulares
escribe un guion para leer en voz alta de unos 2 minutos, en español,
con saludo, las noticias en frases cortas y una despedida.
Escribe solo el texto que se va a leer, sin acotaciones.

Titulares:
{lista}"""

modelo = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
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
print(guion)import os
import feedparser
import requests

FUENTES = [
    "https://news.google.com/rss?hl=es-419&gl=CO&ceid=CO:es-419",
]

noticias = []
for url in FUENTES:
    for entrada in feedparser.parse(url).entries[:8]:
        noticias.append("- " + entrada.title)
lista = "\n".join(noticias)

prompt = f"""Eres el redactor de un noticiero colombiano. Con estos titulares
escribe un guion para leer en voz alta de unos 2 minutos, en español,
con saludo, las noticias en frases cortas y una despedida.
Escribe solo el texto que se va a leer, sin acotaciones.

Titulares:
{lista}"""

modelo = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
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
print(guion)import os
import feedparser
import requests

FUENTES = [
    "https://news.google.com/rss?hl=es-419&gl=CO&ceid=CO:es-419",
]

noticias = []
for url in FUENTES:
    for entrada in feedparser.parse(url).entries[:8]:
        noticias.append("- " + entrada.title)
lista = "\n".join(noticias)

prompt = f"""Eres el redactor de un noticiero colombiano. Con estos titulares
escribe un guion para leer en voz alta de unos 2 minutos, en español,
con saludo, las noticias en frases cortas y una despedida.
Escribe solo el texto que se va a leer, sin acotaciones.

Titulares:
{lista}"""

modelo = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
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
print(guion)import os
import feedparser
import requests

FUENTES = [
    "https://news.google.com/rss?hl=es-419&gl=CO&ceid=CO:es-419",
]

noticias = []
for url in FUENTES:
    for entrada in feedparser.parse(url).entries[:8]:
        noticias.append("- " + entrada.title)
lista = "\n".join(noticias)

prompt = f"""Eres el redactor de un noticiero colombiano. Con estos titulares
escribe un guion para leer en voz alta de unos 2 minutos, en español,
con saludo, las noticias en frases cortas y una despedida.
Escribe solo el texto que se va a leer, sin acotaciones.

Titulares:
{lista}"""

modelo = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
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
print(guion)import os
import feedparser
import requests

FUENTES = [
    "https://news.google.com/rss?hl=es-419&gl=CO&ceid=CO:es-419",
]

noticias = []
for url in FUENTES:
    for entrada in feedparser.parse(url).entries[:8]:
        noticias.append("- " + entrada.title)
lista = "\n".join(noticias)

prompt = f"""Eres el redactor de un noticiero colombiano. Con estos titulares
escribe un guion para leer en voz alta de unos 2 minutos, en español,
con saludo, las noticias en frases cortas y una despedida.
Escribe solo el texto que se va a leer, sin acotaciones.

Titulares:
{lista}"""

modelo = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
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
