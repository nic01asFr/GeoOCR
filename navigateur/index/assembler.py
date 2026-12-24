import os,json,zlib,base64,glob,tarfile
os.chdir("/tmp/essai_nav")
c={os.path.relpath(f,"reg"):base64.b64encode(open(f,"rb").read()).decode() for f in glob.glob("reg/cache/contours/*/*.wkb")}
open("nav/contours.json.z","wb").write(zlib.compress(json.dumps(c).encode(),9))
with tarfile.open("nav/reference.tgz","w:gz") as t:
    for f in ["essai.txt","court.pdf","padd.pdf"]+glob.glob("sref_*")+glob.glob("ref_*.out"): t.add(f)
pos={}; k=0
with open("nav.tout","wb") as s:
    for f in sorted(glob.glob("nav/*")):
        n=os.path.getsize(f); pos[os.path.basename(f)]=[k,n]; k+=n
        with open(f,"rb") as e:
            while b:=e.read(1<<24): s.write(b)
json.dump(pos,open("nav.json","w")); print(json.dumps(pos)); print(os.path.getsize("nav.tout"))
