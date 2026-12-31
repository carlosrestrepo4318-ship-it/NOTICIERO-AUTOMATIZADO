import os,types,base64,io
os.environ.update(PIXABAY_API_KEY="x",GEMINI_API_KEY="",GROQ_API_KEY="")
src=open('video.py',encoding='utf-8').read(); src=src[:src.index("# ---------- Desde aquí es solo del nacional")]
v=types.ModuleType('v'); v.__file__='video.py'
src=src.rstrip(); src=src[:src.rindex('principal()')] if src.endswith('principal()') else src
exec(compile(src,'video.py','exec'),v.__dict__); v.GROQ=""
casos=[("América de Cali disputará la Copa Libertadores","El América de Cali jugará contra Coquimbo Unido por la Copa Libertadores.","Colombia","deportes_nacional"),
 ("Manchester City empata","El Manchester City empató con Everton.","United Kingdom","deportes_internacional"),
 ("Nacional gana","Atlético Nacional venció a Millonarios.","Colombia","deportes_nacional"),
 ("Real Madrid","El Real Madrid venció al Bayern y River Plate ganó.","Spain","deportes_internacional")]
for titulo,texto,pais,sec in casos:
    parte=v.armar_parte(texto,{"titulo":titulo,"pais":pais,"seccion":sec,"escenas":[]},False,False)
    for e,eq in enumerate(parte["equipos"]):
        l=[{**x,"origen":e,"equipo":True} for x in v.fotos_de_equipo(eq,set(),texto)]
        m=[v.miniatura(c) for c in l]
        ok=[(c,d) for c,d in zip(l,m) if d]
        print("==",eq["buscar"],len(l),"con miniatura",len(ok))
        for c,d in zip(l,m): print("   ",bool(d),c["id"][:110],"|",c["enlace"][:140], "|", c.get("mini"))
        if ok:
            r=v.filtrar_con_clip(parte,[c for c,_ in ok],[d for _,d in ok]); print("   CLIP:",[ok[i][0]["id"][:60] for i in (r or [])])
            im=v.mosaico([d for _,d in ok]).copy() if hasattr(v.mosaico([d for _,d in ok]),"copy") else v.mosaico([d for _,d in ok])
            print("IMG equipo_%s.jpg"%eq["buscar"].replace(" ","_"))
            b=base64.b64encode(im).decode()
            for i in range(0,len(b),4000): print("B64",b[i:i+4000])
