import os
import requests

VOZ_ID = os.environ.get("VOZ_ID", "JBFqnCBsd6RMkjVDRZzb")

with open("guion.txt", encoding="utf-8") as f:
    texto = f.read()

url = f"https://api.elevenlabs.io/v1/text-to-speech/{VOZ_ID}"
respuesta = requests.post(
    url,
    headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"]},
    json={"text": texto, "model_id": "eleven_multilingual_v2"},
    timeout=300,
)
if respuesta.status_code != 200:
    print("Error de ElevenLabs:", respuesta.status_code, respuesta.text)
respuesta.raise_for_status()

with open("noticiero.mp3", "wb") as f:
    f.write(respuesta.content)
print("Audio listo")
