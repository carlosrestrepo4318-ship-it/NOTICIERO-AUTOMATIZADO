import os
import time
import wave
import base64
import subprocess
import requests

MODELO = "gemini-3.8-flash-tts"
VOZ = "Kore"
ESTILO = "presentadora de noticiero, clara, cálida y profesional"
URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
CLAVE = os.environ["GEMINI_API_KEY"]

with open("guion.txt", encoding="utf-8") as f:
    texto = f.read()

partes, actual = [], ""
for parrafo in texto.split("\n"):
    parrafo = parrafo.strip()
    if not parrafo:
        continue
    if actual and len(actual) + len(parrafo) > 1500:
        partes.append(actual)
        actual = ""
    actual += parrafo + "\n"
if actual:
    partes.append(actual)

def pedir_audio(parte):
    cuerpo = {
        "model": MODELO,
        "input": [{
            "type": "user_input",
            "content": [{
                "type": "text",
                "text": parte,
                "annotations": [{"type": "speech_metadata", "style": ESTILO}],
            }],
        }],
        "response_format": {"type": "audio", "mime_type": "audio/l16", "sample_rate": 24000},
        "generation_config": {"speech_config": [{"voice": VOZ}]},
    }
    for intento in range(4):
        r = requests.post(URL, headers={"x-goog-api-key": CLAVE}, json=cuerpo, timeout=300)
        if r.status_code == 200:
            for paso in r.json().get("steps", []):
                for c in paso.get("content", []) or []:
                    if c.get("type") == "audio":
                        return base64.b64decode(c["data"])
            print("No llego audio:", r.text[:500])
        else:
            print("Error de Gemini:", r.status_code, r.text[:500])
        time.sleep(40)
    raise SystemExit("No se pudo crear la voz")

audio = b""
for i, parte in enumerate(partes):
    if i > 0:
        time.sleep(35)
    audio += pedir_audio(parte)

with wave.open("noticiero.wav", "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(24000)
    w.writeframes(audio)

subprocess.run(["ffmpeg", "-y", "-i", "noticiero.wav", "-b:a", "128k", "noticiero.mp3"], check=True)
print("Audio listo")
