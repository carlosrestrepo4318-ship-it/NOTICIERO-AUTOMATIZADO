import subprocess,glob,base64,sys
from PIL import Image,ImageDraw
subprocess.run(["ffmpeg","-loglevel","error","-i",sys.argv[1],"-vf","fps=1/2.5,scale=360:-2","-q:v","4","fr_%04d.jpg"],check=True)
f=sorted(glob.glob("fr_*.jpg")); W,H=Image.open(f[0]).size
for h in range(0,len(f),40):
    m=Image.new("RGB",(W*5,H*8))
    for i,x in enumerate(f[h:h+40]):
        m.paste(Image.open(x),(i%5*W,i//5*H)); s=int((h+i)*2.5); ImageDraw.Draw(m).text((i%5*W+4,i//5*H+4),f"{s//60}:{s%60:02d}",fill="yellow",stroke_width=2,stroke_fill="black")
    m.save("h.jpg",quality=72); print(f"IMG hoja_{h//40+1:02d}.jpg"); b=base64.b64encode(open("h.jpg","rb").read()).decode()
    for i in range(0,len(b),4000): print("B64",b[i:i+4000])
