import array
import os
import re
import time
import wave
import base64
import subprocess
import requests

# Cada modelo de voz de Gemini tiene su propio cupo gratis (unos 10 pedidos al día).
# Si uno se agota, se sigue con el siguiente; la voz siempre es la misma
MODELOS = ["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts", "gemini-3.1-flash-tts-preview"]
LETRAS_POR_PEDIDO = 3000     # pedazos grandes: menos pedidos por noticiero
VOZ = "Kore"
ESTILO = ("presentadora de noticiero colombiana, clara, cálida y profesional, con acento de Bogotá; pronuncia "
          "completa cada palabra, sin comerse sílabas, y con cuidado los nombres propios y las palabras largas; "
          "si le hace una pregunta al oyente, la dice natural y con la misma voz de las noticias, hace una pausa corta y dice completo "
          "y sin afán lo que sigue")
# La palabra del día la lee un compañero, con el mismo acento de ella
VOZ_PALABRA = "Charon"
ESTILO_PALABRA = ("periodista colombiano, voz de hombre profunda, natural y sencilla, con acento de Bogotá; lee ágil y seguido, al mismo ritmo "
                  "de un noticiero, sin dramatizar, sin alargar las palabras y sin pausas largas; pronuncia completa cada palabra")
RITMO_PALABRA = 17.5     # letras por segundo, un poco más ágil que ella. Si él lee más despacio, se acelera sin cambiar el tono
ESTILO_DESPEDIDA = ESTILO + "; se despide en tono calmado, cercano y elegante, sin afán y sin sonar a comercial"
URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
CLAVE = os.environ["GEMINI_API_KEY"]

with open("guion.txt", encoding="utf-8") as f:
    texto = f.read()

partes, actual = [], ""         # cada parte: (texto, voz, estilo)
for parrafo in texto.split("\n"):
    parrafo = parrafo.strip()
    if not parrafo:
        continue
    es_palabra = parrafo.startswith("La palabra del día es ")
    if actual and (es_palabra or len(actual) + len(parrafo) > LETRAS_POR_PEDIDO):
        partes.append((actual, VOZ, ESTILO))
        actual = ""
    if es_palabra:
        partes.append((parrafo + "\n", VOZ_PALABRA, ESTILO_PALABRA))
        continue
    actual += parrafo + "\n"
if actual:
    # Lo que queda después de la palabra del día es la despedida
    partes.append((actual, VOZ, ESTILO_DESPEDIDA if partes and partes[-1][1] == VOZ_PALABRA else ESTILO))

agotados = set()


def pedir_audio(parte, voz=VOZ, estilo=ESTILO):
    # Con la voz del compañero se prueba una vez con cada modelo; si no se puede, devuelve None y la lee ella
    otra = voz != VOZ
    for vuelta in range(1 if otra else 3):
        for modelo in MODELOS:
            if modelo in agotados:
                continue
            for con_estilo in (True, False):
                contenido = {"type": "text", "text": parte}
                if con_estilo:
                    contenido["annotations"] = [{"type": "speech_metadata", "style": estilo}]
                cuerpo = {
                    "model": modelo,
                    "input": [{"type": "user_input", "content": [contenido]}],
                    "response_format": {"type": "audio", "mime_type": "audio/l16", "sample_rate": 24000},
                    "generation_config": {"speech_config": [{"voice": voz}]},
                }
                try:
                    r = requests.post(URL, headers={"x-goog-api-key": CLAVE}, json=cuerpo, timeout=400)
                except requests.RequestException as error:
                    print(f"{modelo} no respondió:", type(error).__name__)
                    break
                if r.status_code == 200:
                    for paso in r.json().get("steps", []):
                        for c in paso.get("content", []) or []:
                            if c.get("type") == "audio":
                                sonido = base64.b64decode(c["data"])
                                segundos = len(sonido) / 48000
                                # Una voz normal lee unas 15 letras por segundo: si dura muy poco, llegó cortada
                                if segundos < len(parte) / 28:
                                    print(f"{modelo}: el audio llegó cortado ({segundos:.0f} s)")
                                    break
                                print(f"Voz lista con {modelo}: {len(parte)} letras, {segundos:.0f} segundos")
                                return sonido
                    print(f"{modelo}: no llegó audio completo")
                    break
                print(f"{modelo} respondió", r.status_code, r.text[:300])
                if r.status_code == 400 and con_estilo:
                    continue  # puede que ese modelo no acepte el estilo: se prueba sin él
                if r.status_code in (400, 401, 403, 404):
                    if not otra:
                        agotados.add(modelo)
                elif r.status_code == 429 and ("per day" in r.text or re.search(r"retry in \d+h", r.text)):
                    print(f"{modelo} ya no tiene cupo hoy")
                    agotados.add(modelo)
                break
        if otra or len(agotados) == len(MODELOS):
            break
        print("Espero 40 segundos y pruebo otra vez")
        time.sleep(40)
    if otra:
        return None
    raise SystemExit("No se pudo crear la voz: se acabó el cupo de hoy en Gemini. Se renueva en la madrugada.")


def fuerza(sonido):
    # Qué tan duro suena, sin contar los silencios
    muestras = [abs(x) for x in array.array("h", sonido) if abs(x) > 300]
    return sum(muestras) / len(muestras) if muestras else 0


def igualar(sonido, referencia, letras=0):
    # Un poco más de graves para que suene profundo, y al mismo volumen de ella
    segundos = len(sonido) / 48000
    prisa = min(1.3, max(1.0, RITMO_PALABRA * segundos / letras)) if letras else 1.0
    if prisa > 1.02:
        print(f"La palabra del día va {prisa:.2f} veces más rápido")
    r = subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "s16le", "-ar", "24000", "-ac", "1", "-i", "-",
                        "-af", f"atempo={prisa:.3f},volume=0.7,bass=g=4:f=130", "-f", "s16le", "-ar", "24000", "-ac", "1", "-"],
                       input=sonido, capture_output=True)
    nuevo = r.stdout if r.returncode == 0 and len(r.stdout) > len(sonido) / prisa * 0.9 else sonido
    if fuerza(nuevo) and referencia:
        factor = min(2.5, max(0.4, referencia / fuerza(nuevo)))
        nuevo = array.array("h", (max(-32000, min(32000, int(x * factor))) for x in array.array("h", nuevo[:len(nuevo) // 2 * 2]))).tobytes()
    return nuevo


print(f"El guion tiene {len(texto)} letras; hago {len(partes)} pedidos de voz")
audio, volumen = b"", 0
for i, (parte, voz, estilo) in enumerate(partes):
    if i > 0:
        time.sleep(20)
        cambia = voz != VOZ or partes[i - 1][1] != VOZ
        audio += b"\0" * (28800 if cambia else 24000)  # medio segundo de silencio, y un poquito más al cambiar de voz
    sonido = pedir_audio(parte, voz, estilo)
    if voz != VOZ and sonido is None:
        print("La voz del compañero no se pudo hoy: la palabra del día la lee ella")
        sonido = pedir_audio(parte)
    elif voz != VOZ:
        print("La palabra del día la lee", voz)
        sonido = igualar(sonido, volumen, len(parte))
    volumen = volumen or fuerza(sonido)
    audio += sonido

with wave.open("noticiero.wav", "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(24000)
    w.writeframes(audio)

subprocess.run(["ffmpeg", "-y", "-i", "noticiero.wav", "-b:a", "128k", "noticiero.mp3"], check=True)
print("Audio listo")
