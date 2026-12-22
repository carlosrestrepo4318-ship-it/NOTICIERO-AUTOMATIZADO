# Voz del noticiero internacional: el mismo programa del nacional, con acento latino neutro
import os

os.chdir(os.path.dirname(os.path.abspath(__file__)))
with open("../voz.py", encoding="utf-8") as _f:
    fuente_voz = _f.read()
for antes, despues in (("presentadora de noticiero colombiana", "presentadora de noticiero internacional"),
                       ("periodista colombiano", "periodista internacional"),
                       ("con acento de Bogotá", "con acento latino neutro")):
    if antes not in fuente_voz:
        print("AVISO, no encontré para cambiar:", antes)
    fuente_voz = fuente_voz.replace(antes, despues)
exec(compile(fuente_voz, "voz_nacional", "exec"))
