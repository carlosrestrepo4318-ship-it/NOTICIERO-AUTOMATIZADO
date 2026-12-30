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
ESTILO = ("presentadora de noticiero colombiana, clara, cálida y profesional, con energía y buen ritmo, que engancha: resalta lo más fuerte de cada noticia, cambia el tono de una noticia a otra y nunca suena plana ni aburrida; en las noticias tristes baja la energía y habla con respeto; con acento de Bogotá; pronuncia "
          "completa cada palabra, sin comerse sílabas, y con cuidado los nombres propios y las palabras largas; "
          "si le hace una pregunta al oyente, la dice natural y con la misma voz de las noticias, hace una pausa corta y dice completo "
          "y sin afán lo que sigue")
ESTILO_DESPEDIDA = ESTILO + "; se despide con ánimo y una sonrisa, ágil y cercana, todo seguido y sin pausas largas, y sin sonar a comercial"
URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
CLAVE = os.environ["GEMINI_API_KEY"]

with open("guion.txt", encoding="utf-8") as f:
    texto = f.read()

partes, actual = [], ""         # cada parte: (texto, estilo)
parrafos = [p.strip() for p in texto.split("\n") if p.strip()]
for n, parrafo in enumerate(parrafos):
    # La despedida va aparte, en tono calmado
    despedida = n == len(parrafos) - 1 and "Hasta mañana" in parrafo
    if actual and (despedida or len(actual) + len(parrafo) > LETRAS_POR_PEDIDO):
        partes.append((actual, ESTILO))
        actual = ""
    actual += parrafo + "\n"
if actual:
    partes.append((actual, ESTILO_DESPEDIDA if despedida else ESTILO))

agotados = set()


def pedir_audio(parte, estilo=ESTILO):
    for vuelta in range(3):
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
                    "generation_config": {"speech_config": [{"voice": VOZ}]},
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
                    agotados.add(modelo)
                elif r.status_code == 429 and ("per day" in r.text or re.search(r"retry in \d+h", r.text)):
                    print(f"{modelo} ya no tiene cupo hoy")
                    agotados.add(modelo)
                break
        if len(agotados) == len(MODELOS):
            break
        print("Espero 40 segundos y pruebo otra vez")
        time.sleep(40)
    raise SystemExit("No se pudo crear la voz: se acabó el cupo de hoy en Gemini. Se renueva en la madrugada.")


print(f"El guion tiene {len(texto)} letras; hago {len(partes)} pedidos de voz")
audio = b""
for i, (parte, estilo) in enumerate(partes):
    if i > 0:
        time.sleep(20)
        # Medio segundo de silencio; antes de la despedida, la mitad, para que no se quede callada
        audio += b"\0" * (12000 if estilo == ESTILO_DESPEDIDA else 24000)
    audio += pedir_audio(parte, estilo)

with wave.open("noticiero.wav", "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(24000)
    w.writeframes(audio)

subprocess.run(["ffmpeg", "-y", "-i", "noticiero.wav", "-b:a", "128k", "noticiero.mp3"], check=True)
print("Audio listo")
