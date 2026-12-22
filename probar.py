import ast, time, calendar, requests, feedparser
from concurrent.futures import ThreadPoolExecutor
arbol = ast.parse(open("internacional/guion.py", encoding="utf-8").read())
ns = {}
import re, os, json, urllib.parse
from datetime import datetime, timedelta
ns.update(re=re, os=os, json=json, urllib=urllib, datetime=datetime, timedelta=timedelta, requests=requests)
fin = max(n.lineno for n in arbol.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "FUENTES")
for n in arbol.body:
    nombres = [n.name] if isinstance(n, ast.FunctionDef) else [getattr(t, "id", "") for t in getattr(n, "targets", [])]
    if isinstance(n, ast.FunctionDef) or (nombres and n.lineno <= fin):
        try:
            exec(compile(ast.Module([n], []), "g", "exec"), ns)
        except Exception as z:
            print("salto", nombres, z)
L = [(s, m, u) for s, _, f in ns["FUENTES"] for m, u in f]
def arc(s, c): return f"https://www.{s}/arc/outboundfeeds/rss/category/{c}/?outputType=xml"
def todo(s): return f"https://www.{s}/arc/outboundfeeds/rss/?outputType=xml"
for x in """RPP2|https://rpp.pe/feed/mundo
RPP3|https://rpp.pe/rss/mundo
Andina PE|https://andina.pe/agencia/rss.aspx
Gestión PE|https://gestion.pe/arcio/rss/category/mundo/
El Comercio PE todo|https://elcomercio.pe/arcio/rss/
El Comercio EC|https://www.elcomercio.com/feed/
Expreso EC|https://www.expreso.ec/rss
El Deber BO|https://eldeber.com.bo/rss
ABI BO|https://abi.bo/feed/
Brújula Digital BO|https://brujuladigital.net/rss
Opinión BO|https://www.opinion.com.bo/rss/
El País UY2|https://www.elpais.com.uy/rss/
la diaria UY|https://ladiaria.com.uy/feeds/articulos/
Montevideo Portal|https://www.montevideo.com.uy/anxml.aspx?59
Cooperativa CL|https://www.cooperativa.cl/noticias/site/tax/port/all/rss_6___1.xml
El Mostrador CL|https://www.elmostrador.cl/feed/
Página 12|https://www.pagina12.com.ar/rss/secciones/el-mundo/notas
Folha principal|https://feeds.folha.uol.com.br/emcimadahora/rss091.xml
Estadão|https://www.estadao.com.br/arc/outboundfeeds/feeds/rss/sections/internacional/?body=%7B%22layout%22:%22google-news%22%7D
El Nacional VE|https://www.elnacional.com/feed/
Tal Cual VE|https://talcualdigital.com/feed/
La Prensa NI|https://www.laprensani.com/feed/
La Prensa HN|https://www.laprensa.hn/rss
Criterio HN|https://criterio.hn/feed/
El Faro SV|https://elfaro.net/rss
Listín RD|https://listindiario.com/rss
CRHoy|https://www.crhoy.com/feed/
Semanario Universidad CR|https://semanariouniversidad.com/feed/
La Estrella PA|https://www.laestrella.com.pa/rss
14ymedio|https://www.14ymedio.com/rss/
El Financiero MX|https://www.elfinanciero.com.mx/arc/outboundfeeds/rss/?outputType=xml
Animal Político MX|https://animalpolitico.com/feed
Proceso MX|https://www.proceso.com.mx/rss/feed.html
Euronews2|https://es.euronews.com/rss?level=theme&name=news
Euronews3|https://www.euronews.com/rss?format=mrss&level=theme&name=news
Swissinfo2|https://www.swissinfo.ch/spa/feed/
Swissinfo3|https://www.swissinfo.ch/eng/feed/
RTS Suiza|https://www.rts.ch/info/monde/?format=rss/news
BBC World|https://feeds.bbci.co.uk/news/world/rss.xml
Sky News|https://feeds.skynews.com/feeds/rss/world.xml
Financial Times|https://www.ft.com/world?format=rss
The Economist|https://www.economist.com/international/rss.xml
Washington Post|https://feeds.washingtonpost.com/rss/world
PBS|https://www.pbs.org/newshour/feeds/rss/world
RTVE2|https://www.rtve.es/rss/temas_mundo.xml
EFE|https://efe.com/feed/
Tagesschau|https://www.tagesschau.de/ausland/index~rss2.xml
ANSA|https://www.ansa.it/sito/notizie/mondo/mondo_rss.xml
Corriere|https://www.corriere.it/dynamic-feed/rss/section/Esteri.xml
Iran International|https://www.iranintl.com/en/feed
RFE/RL Irán|https://www.rferl.org/api/zkbqpe$ttq
IranWire2|https://iranwire.com/en/rss/
Radio Farda|https://en.radiofarda.com/api/
Shafaq Irak|https://shafaq.com/rss/en/All-News
Iraqi News|https://www.iraqinews.com/feed/
Hong Kong Free Press|https://hongkongfp.com/feed/
China Digital Times|https://chinadigitaltimes.net/feed/
Focus Taiwan|https://focustaiwan.tw/rss
NHK|https://www3.nhk.or.jp/rss/news/cat6.xml
Yonhap|https://en.yna.co.kr/RSS/news.xml
Times of Israel|https://www.timesofisrael.com/feed/
Daily Maverick|https://www.dailymaverick.co.za/dmrss/
Premium Times Nigeria|https://www.premiumtimesng.com/feed""".split("\n"):
    m, u = x.split("|", 1); L.append(("REPUESTO", m, u))
H = ns.get("NAVEGADOR", {"User-Agent": "Mozilla/5.0"})
def uno(x):
    s, m, u = x
    try:
        r = requests.get(u, headers=H, timeout=20); e = feedparser.parse(r.content).entries
        h = []
        for i in e:
            t = i.get("published_parsed") or i.get("updated_parsed")
            if t: h.append((time.time() - calendar.timegm(t)) / 3600)
        n24 = sum(-14 < a < 24 for a in h); n12 = sum(-14 < a < 12 for a in h)
        est = "BIEN" if r.status_code == 200 and n24 else "SINFECHA" if r.status_code == 200 and e and not h else "VIEJO" if e and r.status_code == 200 else "MAL"
        return f"@@{est}|{s[:22]}|{m}|{r.status_code}|{len(e)}|24h {n24}|12h {n12}|min {min(h):.1f}h|" .replace("min inf", "") + (e[0].get("title", "")[:60] if e else "") if h else f"@@{est}|{s[:22]}|{m}|{r.status_code}|{len(e)}|{u}"
    except Exception as z:
        return f"@@MAL|{s[:22]}|{m}|{type(z).__name__}|{u}"
print("medios:", len(L), flush=True)
with ThreadPoolExecutor(16) as g:
    for y in g.map(uno, L): print(y, flush=True)
