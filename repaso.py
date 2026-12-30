# Último repaso del guion, compartido por los dos noticieros (guion.py y internacional/guion.py).
# Aquí no se pregunta nada a ninguna IA: son las reglas de Carlos que NO se pueden mover.
import re
import unicodedata

DESPEDIDA_TERMINA = "Hasta mañana"
DE_COLOMBIA = (r"\b(?:colombia\w*|bogota\w*|medellin|antioquia|antioqueñ\w+|cali|valle del cauca|barranquilla\w*|cartagena de indias|bucaramanga|cucuta|pereira|manizales|ibague|"
               r"neiva|villavicencio|santa marta|valledupar|monteria|sincelejo|popayan|tunja|boyaca|cundinamarca|cauca|nariño|tolima|huila|caqueta|"
               r"putumayo|arauca|casanare|catatumbo|norte de santander|choco|quindio|risaralda|guaviare|guajira|magdalena medio|uraba|tumaco|buenaventura|soacha|"
               r"de la espriella|petro|ecopetrol|dian|banco de la republica|casa de nariño|transmilenio|icbf|clan del golfo|disidencias|eln|dane|"
               r"departamento del? (?:santander|cordoba|bolivar|sucre|atlantico|cesar|meta|magdalena|caldas|vaupes|vichada|guainia|amazonas|san andres))\b")
# Los clubes se buscan con sus mayúsculas: "fichajes millonarios" no es Millonarios, ni "Vinícius Júnior" es el Junior, ni "Colón de Santa Fe" es Santa Fe
CLUBES_COLOMBIA = (r"\b(?:Atletico Nacional|Millonarios|America de Cali|Deportivo Cali|Independiente Santa Fe|(?:[Ee]l|[Aa]l|[Dd]el|ante|contra|vs) Santa Fe|"
                   r"(?:[Ee]l|[Aa]l|[Dd]el|ante|contra|vs|Atletico) Junior|Junior de Barranquilla|Junior FC|Independiente Medellin|Once Caldas|Deportes Tolima|"
                   r"Deportivo Pereira|Atletico Bucaramanga|Deportivo Pasto|Boyaca Chico|Union Magdalena|Aguilas Doradas|Envigado|Fortaleza CEIF|Llaneros|"
                   r"Cucuta Deportivo|Real Cartagena|[Ll]iga BetPlay|Dimayor|[Ss]eleccion [Cc]olombia(?:na)?)\b")
# Lugares que también son apellidos o quedan en otros países: solos no bastan para decir que una noticia es de Colombia
DUDOSOS = r"\b(?:pereira|antioquia|santa marta|cali|huila|buenaventura|neiva|cauca|petro|eln|dian|dane|disidencias|magdalena medio)\b"
# Cosas de plata que solo pasan aquí, aunque no digan "Colombia"
ECONOMIA_DE_AQUI = r"\b(?:trm|superfinanciera|superintendencia (?:financiera|de sociedades|de industria)|colcap|colpensiones|minhacienda|corabastos|fenalco|andi|acopi|fedegan|icetex)\b"
DEPORTE = (r"\b(?:futbol\w*|delanter[oa]s?|arquer[oa]s?|guardameta|mediocampista|goles|goleador\w*|director tecnico|copa libertadores|copa sudamericana|champions|"
           r"futbolistic\w+|ciclis\w+|tenista\w*|formula (?:uno|1)|baloncesto|beisbol|criquet|juegos olimpicos|patinador\w*|boxeador\w*|liga (?:betplay|premier)|premier league|"
           r"laliga|serie a|bundesliga)\b")
# Estas solas no prueban nada ("Liga Árabe", "club nocturno", "refuerzos militares"): tienen que ir dos distintas
DEPORTE_FLOJO = (r"\b(?:liga|club|torneo|campeonato|fichaje|refuerzos?|jugador\w*|estadio|entrenador\w*|volante|porter[oa]|gol|equipo|partido|tenis|atleta\w*|olimpic\w+|"
                 r"camiseta|hinchas?|temporada|tecnico)\b")
TRAGEDIA = (r"\b(?:muert[oea]s?|muri\w+|muere\w*|fallec\w+|asesin\w+|homicidi\w+|feminicidi\w+|masacre\w*|victimas?(?! y restitucion)|herid[oa]s?|secuestr\w+|bombarde\w+|"
            r"misil(?:es)?|guerra(?! comercial| arancelaria)|tropas|militares|ofensiva militar|terremoto|perdi(?:o|eron) la vida|sin vida|mato|mataron|atentados?|cadaver(?:es)?|"
            r"tiroteos?|balead\w+|decesos?|explosivos|combates|invasion|abatid\w+|desaparecid\w+)\b|ataques? (?:aereo|militar|con drones|armado|terrorista)|"
            r"\b(?:atac(?:o|aron) (?:con|a|contra))\b")
PREGUNTA = r"\b(?:usted(?:es)?|opinas?|opinan|piensas?|piensan|crees|creen|le parece)\b"


def plano(texto):
    # Minúsculas y sin tildes, pero con la ñ
    return "".join(x for x in unicodedata.normalize("NFD", texto.lower().replace("ñ", "\0")) if not unicodedata.combining(x)).replace("\0", "ñ")


def frases(texto):
    return [x for x in re.split(r"(?<=[.!?…])\s+(?=[¿¡\"“«A-ZÁÉÍÓÚÑ0-9])", texto.strip()) if x]


def sin_tildes_ni_mas(texto):
    # Sin tildes, pero con sus mayúsculas
    return "".join(x for x in unicodedata.normalize("NFD", texto) if not unicodedata.combining(x))


def sin_apellidos(texto):
    # "Vítor Pereira" es una persona, no la ciudad
    return re.sub(r"\b(?!En |De |Desde |Deportivo |Hacia |Para |Sobre )[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+ (?:Pereira|Petro|Antioquía)\b(?<!Gustavo Petro)", " ", texto)


def es_nacional(texto):
    return bool(re.search(DE_COLOMBIA, plano(sin_apellidos(texto))))


def nombra_club_de_aqui(texto):
    return bool(re.search(CLUBES_COLOMBIA, sin_tildes_ni_mas(texto)))


def es_deporte(texto):
    t = plano(texto)
    return bool(re.search(DEPORTE, t)) or nombra_club_de_aqui(texto) or len(set(re.findall(DEPORTE_FLOJO, t))) >= 2


def trata_de_colombia(texto):
    # No basta con que nombre a Colombia de pasada: tiene que decirlo de entrada o varias veces
    return es_nacional((frases(texto) or [""])[0]) or len(re.findall(DE_COLOMBIA, plano(sin_apellidos(texto)))) >= 2


def es_de_colombia_en_el_mundo(texto):
    # Para el internacional: ¿esta noticia es nacional? Un deportista colombiano que juega afuera sí puede salir
    primera = (frases(texto) or [""])[0]
    if es_deporte(texto):
        # El club tiene que ser de quien se habla, no un equipo donde jugó antes
        if nombra_club_de_aqui(primera):
            return True
        texto, primera = (re.sub(r"(?i)\bcolombian[oa]s?\b", "", x) for x in (texto, primera))
    seguras = re.findall(DE_COLOMBIA, re.sub(DUDOSOS, " ", plano(sin_apellidos(texto))))
    dudosas = set(re.findall(DUDOSOS, plano(sin_apellidos(primera))))
    return bool(re.search(DE_COLOMBIA, re.sub(DUDOSOS, " ", plano(primera)))) or len(seguras) >= 2 or bool(dudosas and seguras) or len(dudosas) >= 2


def arreglar_final(parrafo):
    # Un párrafo sin punto final NO se borra (por eso se perdió la noticia central el 26 y el 30 de diciembre): se le arregla el final
    parrafo = parrafo.strip()
    if re.search(r"[.?!…][\"”»')]*$", parrafo):
        return parrafo
    limpio = re.sub(r"[\s,;:\-–—]+$", "", parrafo)
    partes = frases(limpio)
    ultima = partes[-1] if partes else ""
    cortada = re.search(r"(?i)(?:^|\s)(?:el|la|los|las|un|una|unos|unas|de|del|al|a|en|con|por|para|sin|y|e|o|que|su|sus|como|entre|sobre|tras|desde|hasta)$", limpio) \
        or (ultima.startswith("¿") and "?" not in ultima)
    if cortada:
        # Se quedó a media frase: se quita solo esa frase. Si era la única, se le quitan las palabras sueltas del final
        if len(partes) > 1:
            return " ".join(partes[:-1]).strip()
        while re.search(r"(?i)\s(?:el|la|los|las|un|una|de|del|al|a|en|con|por|para|sin|y|e|o|que|su|sus|como|entre|sobre|tras|desde|hasta)$", limpio):
            limpio = limpio.rsplit(" ", 1)[0]
    return limpio + "."


def en_orden(guion):
    # Devuelve [saludo con sus titulares, noticia, noticia..., despedida], sin renglones sueltos y sin perder ninguna noticia
    parrafos = [p.strip() for p in guion.split("\n") if p.strip()]
    # Titulares que llegaron en renglones aparte: van con el saludo
    while len(parrafos) > 4 and len(titulares_del_saludo(parrafos[0])) < 3 and \
            (re.search(r"titulares[.:]$", parrafos[0]) or (len(parrafos) > 16 and len(parrafos[1]) < 130)):
        parrafos[0] += " " + (parrafos[1] if parrafos[1][-1] in ".?!" else parrafos[1] + ".")
        parrafos.pop(1)
    buenos = [parrafos[0]]
    for p in parrafos[1:-1]:
        arreglado = arreglar_final(p)
        if len(arreglado) < 40:
            print("Quito un renglón suelto del guion:", p[:80])
            continue
        if arreglado != p:
            print("Arreglo el final de una noticia (no se borra):", "..." + p[-60:], "->", "..." + arreglado[-60:])
        buenos.append(arreglado)
    return buenos + [parrafos[-1]]


def titulares_del_saludo(saludo):
    return [t for t in frases(re.split(r"titulares[.:]", saludo)[-1]) if len(t) > 15 and "Bienvenidos" not in t and not t.startswith("Hoy es")]


def noticia_de(titular, parrafos, raices, hasta):
    propias = raices(titular)
    notas = [(len(propias & raices(parrafos[n])), -n) for n in range(1, min(hasta, len(parrafos) - 2) + 1)]
    mejor = max(notas, default=(0, 0))
    return -mejor[1] if mejor[0] >= 3 else None


def tiene_pregunta(parrafo):
    return any("¿" in f and re.search(PREGUNTA, plano(f)) for f in frases(parrafo)) or "comentenos" in plano(parrafo)


def buscar_central(parrafos, raices, puesto):
    # Se mira en el guion original, ANTES del revisor, que a veces pasa la pregunta a otra noticia
    tope = min(8, len(parrafos) - 2)
    candidatas = [n for n in range(1, tope + 1) if tiene_pregunta(parrafos[n])]
    dichos = titulares_del_saludo(parrafos[0])
    por_titular = noticia_de(dichos[0], parrafos, raices, tope) if dichos else None
    if por_titular and (por_titular in candidatas or len(candidatas) != 1):
        return por_titular
    return candidatas[0] if candidatas else min(puesto, tope)


def una_sola_pregunta(parrafos, central):
    # Solo la central lleva pregunta, y siempre la lleva. Con muertos o guerra no se piden comentarios
    nuevos = list(parrafos)
    for n in range(1, len(parrafos) - 1):
        partes = frases(parrafos[n])
        es_pregunta = ["¿" in f and bool(re.search(PREGUNTA, plano(f))) for f in partes]
        pide = [bool(re.match(r"^\W*(?:(?:dejenos|dejanos|escribanos)?\W*comentenos|cuentenos|(?:dejenos|dejanos) (?:sus|tus) comentarios)\b", plano(f))) for f in partes]
        if n != central:
            if any(es_pregunta) or any(pide):
                print(f"Le quito la pregunta a la noticia {n}, que no es la central")
                nuevos[n] = " ".join(f for f, a, b in zip(partes, es_pregunta, pide) if not a and not b)
            continue
        triste = bool(re.search(TRAGEDIA, plano(" ".join(f for f, a in zip(partes, es_pregunta) if not a))))
        cuerpo, primera = [], None
        for f, a, b in zip(partes, es_pregunta, pide):
            if b or (a and primera is not None):
                continue      # el "Coméntenos" se pone al final, y nunca dos preguntas
            if a:
                primera = len(cuerpo)
            cuerpo.append(f)
        explicada = primera is not None and primera < len(cuerpo) - 1
        if primera is not None and not explicada and re.search(r"significa|afecta|cambia", plano(cuerpo[primera])):
            cuerpo.pop(primera)      # preguntó qué significa y no lo explicó
            primera = None
        if triste and primera is not None and not explicada:
            cuerpo.pop(primera)
        elif not triste:
            if primera is None:
                print("La central venía sin pregunta: se la pongo")
                cuerpo.append("¿Y usted qué piensa?")
            cuerpo.append("Coméntenos.")
        nuevos[n] = " ".join(cuerpo)
    return nuevos


def orden_nacional(parrafos, central, raices):
    """Orden INAMOVIBLE (Carlos, 30 de diciembre de 2026): nacionales (con la económica), internacionales, deporte nacional,
    deporte internacional, medicina, ciencia y tecnología. La central va lo más al centro que se pueda SIN romper ese orden:
    si es de Colombia cierra las nacionales; si es del mundo va de segunda en las internacionales."""
    noticias = list(enumerate(parrafos[1:-1], 1))
    fin = max(0, len(noticias) - 3)
    cola, cuerpo = noticias[fin:], noticias[:fin]       # las tres últimas: medicina, ciencia y tecnología
    # Desde que empiezan los deportes, lo que sigue es deporte aunque no lo diga ("Lionel Messi, nominado a Rey de América")
    empiezan = next((x[0] for x in cuerpo if x[0] > 6 and x[0] != central and es_deporte(x[1])), 99)
    deportes = [x for x in cuerpo if x[0] != central and (x[0] >= empiezan or (x[0] > 5 and es_deporte(x[1])))]
    generales = [x for x in cuerpo if x not in deportes]
    nacionales = [x for x in generales if trata_de_colombia(x[1]) or (x[0] <= 3 and es_nacional(x[1])) or re.search(ECONOMIA_DE_AQUI, plano(x[1]))]
    mundo = [x for x in generales if x not in nacionales]
    mitad = (len(deportes) + 1) // 2
    de_aqui = [x for k, x in enumerate(deportes) if nombra_club_de_aqui(x[1]) or (k < mitad and es_nacional(x[1]))]
    de_afuera = [x for x in deportes if x not in de_aqui]
    # La del segundo titular abre, si es nacional
    dichos = titulares_del_saludo(parrafos[0])
    segunda = noticia_de(dichos[1], parrafos, raices, 8) if len(dichos) > 1 else None
    nacionales.sort(key=lambda x: (x[0] == central, x[0] != segunda, x[0]))
    suya = [x for x in mundo if x[0] == central]
    if suya and len(mundo) > 1:
        mundo = [x for x in mundo if x[0] != central]
        mundo.insert(1, suya[0])
    orden = nacionales + mundo + de_aqui + de_afuera + cola
    print(f"Orden del nacional: {len(nacionales)} nacionales, {len(mundo)} internacionales, {len(de_aqui)} de deporte nacional, "
          f"{len(de_afuera)} de deporte internacional y {len(cola)} de medicina, ciencia y tecnología")
    if not nacionales or not mundo:
        print("AVISO: falta un bloque entero (nacionales o internacionales)")
    return [parrafos[0]] + [p for _, p in orden] + [parrafos[-1]], 1 + [n for n, _ in orden].index(central)


def orden_internacional(parrafos, central, raices, puesto):
    # INAMOVIBLE: en el internacional nunca van noticias de Colombia. La central va en el centro y la del segundo titular abre
    noticias = [[n, p] for n, p in enumerate(parrafos)][1:-1]
    fuera = [x for x in noticias if es_de_colombia_en_el_mundo(x[1])]
    for _, p in fuera:
        print("Fuera del internacional, es noticia de Colombia:", p[:90])
    noticias = [x for x in noticias if x not in fuera]
    mia = next((x for x in noticias if x[0] == central), None)
    dichos = titulares_del_saludo(parrafos[0])
    segunda = noticia_de(dichos[1], parrafos, raices, 8) if len(dichos) > 1 else None
    abre = next((x for x in noticias if x[0] == segunda and x is not mia and segunda < 8), None)
    if abre:
        noticias.remove(abre)
        noticias.insert(0, abre)
    destino = min(puesto, len(noticias)) - 1
    if mia:
        noticias.remove(mia)
        noticias.insert(destino, mia)
    return [parrafos[0]] + [p for _, p in noticias] + [parrafos[-1]], destino + 1


def guardar_central(parrafos, central):
    # Para que el video sepa cuál es, aunque no lleve pregunta (cuando es de muertos o guerra)
    with open("central.txt", "w", encoding="utf-8") as f:
        f.write(parrafos[central][:80])
    print(f"Noticia central, en el puesto {central}:", parrafos[central][:90])
