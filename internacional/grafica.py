# ======== GRÁFICA PROPIA DEL NOTICIERO INTERNACIONAL (distinta al nacional) ========
ORO = (201, 166, 82)
ORO_CLARO = (232, 205, 140)
CARBON = (9, 11, 16)
GRAFITO = (20, 24, 32)
GRIS = (150, 156, 168)


def puntos_globo(cx, cy, radio, giro, paso=5):
    # Globo hecho de puntos que gira (estilo "data globe")
    pts = []
    for lat in range(-80, 81, paso):
        r_lat = math.cos(math.radians(lat))
        n = max(6, int(360 / paso * r_lat))
        for k in range(n):
            lon = math.radians(k * 360 / n + giro)
            x = r_lat * math.sin(lon)
            z = r_lat * math.cos(lon)
            y = math.sin(math.radians(lat))
            if z > -0.05:
                pts.append((cx + radio * x, cy - radio * y, z))
    return pts


def dibujar_globo_puntos(capa, cx, cy, radio, giro, color=ORO, k=1):
    d = ImageDraw.Draw(capa)
    for x, y, z in puntos_globo(cx * k, cy * k, radio * k, giro):
        a = int(40 + 200 * max(0, z) ** 1.5)
        r = (1.3 + 2.2 * max(0, z)) * k
        d.ellipse([x - r, y - r, x + r, y + r], fill=(*color, a))
    d.ellipse([cx * k - radio * k, cy * k - radio * k, cx * k + radio * k, cy * k + radio * k],
              outline=(*color, 70), width=2 * k)


def emblema(d, cx, cy, r):
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=ORO, width=S(3))
    d.ellipse([cx - r * 0.45, cy - r, cx + r * 0.45, cy + r], outline=ORO, width=S(2))
    d.line([(cx - r, cy), (cx + r, cy)], fill=ORO, width=S(2))


def rotulo(titulo, fecha, nombre, marca="INTERNACIONAL", logo=True):
    W, H = S(ANCHO), S(ALTO)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sombra_capa = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dc = ImageDraw.Draw(sombra_capa)
    alto_s = S(360)
    for i in range(alto_s):
        dc.line([(0, H - alto_s + i), (W, H - alto_s + i)], fill=(0, 0, 0, int(170 * (i / alto_s) ** 2)))
    img.alpha_composite(sombra_capa)
    d = ImageDraw.Draw(img)
    # Marca arriba a la izquierda, sobre una sombra para que se lea en cualquier foto
    velo = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(velo).rounded_rectangle([S(40), S(40), S(400), S(132)], S(14), fill=(*CARBON, 175))
    img.alpha_composite(velo)
    d = ImageDraw.Draw(img)
    emblema(d, S(92), S(86), S(22))
    texto_espaciado(d, (S(128), S(64)), "BÚHO NOTICIAS", letra("marca", 24), (255, 255, 255, 235), 3)
    texto_espaciado(d, (S(130), S(96)), "INTERNACIONAL", letra("texto", 14), (*ORO_CLARO, 230), 6)
    # Barra de vidrio oscuro a todo lo ancho
    y0, alto = H - S(192), S(118)     # deja libre abajo la franja de la cinta económica
    barra = Image.new("RGBA", (W, alto), (*CARBON, 222))
    img.alpha_composite(barra, (0, y0))
    d = ImageDraw.Draw(img)
    d.rectangle([0, y0, S(520), y0 + S(3)], fill=ORO)
    d.rectangle([S(520), y0, W, y0 + S(1)], fill=(*ORO, 90))
    emblema(d, S(92), y0 + alto / 2, S(26))
    d.line([(S(146), y0 + S(26)), (S(146), y0 + alto - S(26))], fill=(*ORO, 160), width=S(2))
    # Titular en tipo oración, más elegante que en mayúsculas
    texto = titulo[:1].upper() + titulo[1:]
    tam = 50
    ft = letra("titular", tam)
    while d.textlength(texto, font=ft) > W - S(620) and tam > 28:
        tam -= 2
        ft = letra("titular", tam)
    d.text((S(176), y0 + (alto - S(tam)) / 2 - S(6)), texto, font=ft, fill=BLANCO)
    # Fecha a la derecha
    fs = letra("texto", 17)
    fecha_txt = fecha.upper()
    wf = ancho_espaciado(d, fecha_txt, fs, 2)
    texto_espaciado(d, (W - S(60) - wf, y0 + alto / 2 + S(4)), fecha_txt, fs, GRIS, 2)
    marca = "INTERNACIONAL" if marca == "NOTICIERO" else marca
    wl = ancho_espaciado(d, marca, fs, 4)
    texto_espaciado(d, (W - S(60) - wl, y0 + alto / 2 - S(26)), marca, fs, ORO_CLARO, 4)
    img.resize((ANCHO, ALTO), Image.LANCZOS).save(nombre)


def cortinilla(titulo, fecha, nombre, seccion="general"):
    W, H = S(ANCHO), S(ALTO)
    con_video = fondo_de(seccion) is not None
    if con_video:
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        velo = Image.new("RGBA", (W, H), (*CARBON, 0))
        alfa = Image.linear_gradient("L").rotate(90).resize((W, H)).point(lambda a: 240 - a * 150 // 255)
        velo.putalpha(alfa)
        img.alpha_composite(velo)
    else:
        img = degradado_h(W, H, GRAFITO, CARBON)
        luz = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(luz).ellipse([S(1000), S(100), S(1900), S(1000)], fill=(*ORO, 28))
        img.alpha_composite(luz.filter(ImageFilter.GaussianBlur(S(120))))
    d = ImageDraw.Draw(img)
    x = S(140)
    # Línea y etiqueta finas, en dorado
    d.rectangle([x, S(372), x + S(60), S(374)], fill=ORO)
    etiqueta = ETIQUETAS.get(seccion, "INTERNACIONAL")
    if etiqueta in ("NACIONAL", "NOTICIERO"):
        etiqueta = "INTERNACIONAL"
    texto_espaciado(d, (x + S(80), S(358)), etiqueta, letra("marca", 24), ORO_CLARO, 6)
    texto = "Gracias por acompañarnos" if titulo.upper() == "NOTICIERO" else titulo
    texto = texto[:1].upper() + texto[1:]
    tam = 84
    ft = letra("titular", tam)
    while len(partir(d, texto, ft, S(900), 9)) > 3 and tam > 56:
        tam -= 4
        ft = letra("titular", tam)
    y = S(420)
    for linea in partir(d, texto, ft, S(900), 3):
        d.text((x, y), linea, font=ft, fill=BLANCO)
        y += S(tam * 1.15)
    texto_espaciado(d, (x, y + S(30)), fecha.upper(), letra("texto", 22), GRIS, 4)
    if con_video:
        img.resize((ANCHO, ALTO), Image.LANCZOS).save(nombre)
    else:
        img.convert("RGB").resize((ANCHO, ALTO), Image.LANCZOS).save(nombre)


# ======== UN ÍCONO PROPIO, ANIMADO Y EN DORADO, PARA CADA SECCIÓN ========
ETIQUETAS["ciencia"] = "CIENCIA"


def _lienzo(k=2):
    return Image.new("RGBA", (ANCHO * k, ALTO * k), (0, 0, 0, 0))


def icono_salud(t, k=2):
    # Pulso del corazón (electrocardiograma) que se va dibujando dentro de un círculo
    capa = _lienzo(k)
    d = ImageDraw.Draw(capa)
    cx, cy, R = 1480 * k, 560 * k, 360 * k
    d.ellipse([cx - R, cy - R, cx + R, cy + R], outline=(*ORO, 80), width=2 * k)
    forma = [(0, 0), (0.30, 0), (0.36, -0.08), (0.40, 0), (0.45, 0), (0.49, 0.18), (0.53, -0.62),
             (0.57, 0.38), (0.61, 0), (0.70, 0), (0.76, -0.14), (0.82, 0), (1, 0)]
    puntos = [(cx - R * 0.85 + p * R * 1.7, cy + v * R * 0.55) for p, v in forma]
    avance = (t / 1.6) % 1.25
    hasta = int(min(1, avance) * 200)
    tramo = []
    for i in range(201):
        p = i / 200
        for j in range(len(forma) - 1):
            if forma[j][0] <= p <= forma[j + 1][0]:
                a, b = puntos[j], puntos[j + 1]
                f = (p - forma[j][0]) / max(1e-6, forma[j + 1][0] - forma[j][0])
                tramo.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))
                break
    d.line(tramo, fill=(*ORO, 60), width=3 * k)
    if hasta > 1:
        brillo = _lienzo(k)
        ImageDraw.Draw(brillo).line(tramo[:hasta], fill=(*ORO_CLARO, 255), width=8 * k)
        capa.alpha_composite(brillo.filter(ImageFilter.GaussianBlur(10 * k)))
        d = ImageDraw.Draw(capa)
        d.line(tramo[:hasta], fill=(*ORO_CLARO, 255), width=4 * k)
        x, y = tramo[hasta - 1]
        d.ellipse([x - 9 * k, y - 9 * k, x + 9 * k, y + 9 * k], fill=(255, 245, 220, 255))
    # cruz médica fina arriba
    c = 34 * k
    d.rectangle([cx - c / 3, cy - R * 0.62 - c, cx + c / 3, cy - R * 0.62 + c], outline=(*ORO, 200), width=2 * k)
    d.rectangle([cx - c, cy - R * 0.62 - c / 3, cx + c, cy - R * 0.62 + c / 3], outline=(*ORO, 200), width=2 * k)
    return capa.resize((ANCHO, ALTO), Image.LANCZOS)


_red = None


def icono_tecnologia(t, k=2):
    # Red de nodos conectados que gira en 3D, como una red neuronal
    global _red
    import random
    if _red is None:
        azar = random.Random(7)
        nodos = []
        for _ in range(70):
            z = azar.uniform(-1, 1)
            a = azar.uniform(0, 2 * math.pi)
            r = math.sqrt(1 - z * z)
            nodos.append((r * math.cos(a), z, r * math.sin(a)))
        lazos = []
        for i, p in enumerate(nodos):
            dist = sorted(range(len(nodos)), key=lambda j: sum((p[q] - nodos[j][q]) ** 2 for q in range(3)))
            for j in dist[1:4]:
                if (j, i) not in lazos:
                    lazos.append((i, j))
        _red = (nodos, lazos)
    nodos, lazos = _red
    capa = _lienzo(k)
    d = ImageDraw.Draw(capa)
    cx, cy, R = 1480 * k, 560 * k, 360 * k
    g = math.radians(t * 22)
    proy = []
    for x, y, z in nodos:
        x2 = x * math.cos(g) + z * math.sin(g)
        z2 = -x * math.sin(g) + z * math.cos(g)
        proy.append((cx + R * x2, cy - R * y, z2))
    for i, j in lazos:
        zz = (proy[i][2] + proy[j][2]) / 2
        d.line([proy[i][:2], proy[j][:2]], fill=(*ORO, int(40 + 110 * (zz + 1) / 2)), width=max(1, int(1.5 * k)))
    for n, (x, y, z) in enumerate(proy):
        pulso = 0.5 + 0.5 * math.sin(t * 3 + n)
        r = (3 + 4 * (z + 1) / 2 + 2 * pulso) * k
        d.ellipse([x - r, y - r, x + r, y + r], fill=(*ORO_CLARO, int(90 + 160 * (z + 1) / 2)))
    return capa.resize((ANCHO, ALTO), Image.LANCZOS)


def icono_farandula(t, k=2):
    # Estrella de puntos dorados que gira despacio, con destellos que titilan
    import random
    capa = _lienzo(k)
    d = ImageDraw.Draw(capa)
    cx, cy, R = 1480 * k, 560 * k, 340 * k
    giro = math.radians(t * 12)
    vertices = []
    for i in range(10):
        r = R if i % 2 == 0 else R * 0.42
        a = giro - math.pi / 2 + i * math.pi / 5
        vertices.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    for i in range(10):
        a, b = vertices[i], vertices[(i + 1) % 10]
        for s in range(0, 41):
            f = s / 40
            x, y = a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f
            d.ellipse([x - 3 * k, y - 3 * k, x + 3 * k, y + 3 * k], fill=(*ORO_CLARO, 230))
    azar = random.Random(3)
    for n in range(60):
        a = azar.uniform(0, 2 * math.pi)
        r = azar.uniform(0.2, 1.35) * R
        x, y = cx + r * math.cos(a), cy + r * math.sin(a)
        brillo = max(0, math.sin(t * azar.uniform(2, 5) + n))
        if brillo > 0.2:
            L = (4 + 10 * brillo) * k
            col = (255, 240, 200, int(255 * brillo))
            d.line([(x - L, y), (x + L, y)], fill=col, width=k)
            d.line([(x, y - L), (x, y + L)], fill=col, width=k)
    return capa.resize((ANCHO, ALTO), Image.LANCZOS)


def icono_ciencia(t, k=2):
    # Átomo: tres órbitas inclinadas con electrones que giran
    capa = _lienzo(k)
    d = ImageDraw.Draw(capa)
    cx, cy, R = 1480 * k, 560 * k, 360 * k
    for n, ang in enumerate((0, 60, 120)):
        a = math.radians(ang + t * 8)
        orbita = []
        for s in range(121):
            u = 2 * math.pi * s / 120
            x, y = R * math.cos(u), R * 0.32 * math.sin(u)
            orbita.append((cx + x * math.cos(a) - y * math.sin(a), cy + x * math.sin(a) + y * math.cos(a)))
        d.line(orbita, fill=(*ORO, 150), width=2 * k)
        u = t * (2.2 + n * 0.5) + n * 2
        x, y = R * math.cos(u), R * 0.32 * math.sin(u)
        ex, ey = cx + x * math.cos(a) - y * math.sin(a), cy + x * math.sin(a) + y * math.cos(a)
        d.ellipse([ex - 12 * k, ey - 12 * k, ex + 12 * k, ey + 12 * k], fill=(*ORO_CLARO, 255))
    d.ellipse([cx - 40 * k, cy - 40 * k, cx + 40 * k, cy + 40 * k], fill=(*ORO, 255))
    return capa.resize((ANCHO, ALTO), Image.LANCZOS)


def icono(seccion, t):
    especiales = {"salud": icono_salud, "tecnologia": icono_tecnologia,
                  "farandula": icono_farandula, "ciencia": icono_ciencia}
    if seccion in ("palabra", "sencilla"):
        return Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))   # sin dibujo: solo las letras
    if seccion == "economia":
        return icono_economia(t)
    if seccion == "suscribete":
        return icono_campana(t)
    if seccion in especiales:
        return especiales[seccion](t)
    k = 2
    capa = Image.new("RGBA", (ANCHO * k, ALTO * k), (0, 0, 0, 0))
    dibujar_globo_puntos(capa, 1480, 560, 380, t * 25, ORO, k)
    capa = capa.resize((ANCHO, ALTO), Image.LANCZOS)
    if seccion in ("deportes", "deportes_internacional", "deportes_nacional"):
        capa.alpha_composite(icono_balon(t, (1480, 560), 190, (201, 166, 82, 50)))
    return capa
