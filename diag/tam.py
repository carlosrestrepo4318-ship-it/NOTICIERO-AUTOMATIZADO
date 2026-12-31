import requests,time
H={"User-Agent":"NoticieroAutomatizado/1.0 (https://github.com/carlosrestrepo4318-ship-it)"}
import re
s=open('video.py',encoding='utf-8').read(); m=re.search(r'^CABECERA = (\{.*?\})',s,re.M|re.S); H=eval(m.group(1)) if m else H
b="https://thumb.wikimedia.org/wikipedia/commons/thumb/9/96/Am%C3%A9rica_de_Cali_-_Macar%C3%A1_-_Mayo_de_2026.jpg/{}px-Am%C3%A9rica_de_Cali_-_Macar%C3%A1_-_Mayo_de_2026.jpg"
for host in ("thumb","upload"):
    for w in (330,500,640,960,1280,1920):
        r=requests.get(b.replace("//thumb.","//"+host+".").format(w),headers=H,timeout=30); print("TAM",host,w,r.status_code,len(r.content),r.text[:160].replace("\n"," ") if r.status_code!=200 else ""); time.sleep(1)
