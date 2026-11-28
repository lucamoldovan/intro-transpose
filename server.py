from __future__ import annotations
import os, subprocess, shutil
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse\nfrom fastapi.staticfiles import StaticFiles
import audio_engine as e
from pydantic import BaseModel
app=FastAPI(title="Casa Pâinii Music Prep")
selected=None
preview=None
DEFAULT=Path.home()/"Desktop/ProPresenter/Media/Assets/intro sound.mp3"
class Pick(BaseModel): mode:str
class PathBody(BaseModel): path:str
class KeyBody(BaseModel): path:str; field:str; value:str
def settings(): return e.read_settings()
def save(s): e.write_settings(s)
def current():
 global selected
 if selected is None: selected=Path(settings().get("audio_path",str(DEFAULT))).expanduser()
 return selected
def require():
 p=current()
 if p.suffix.lower()!=".mp3" or not p.is_file() or p.is_symlink(): raise HTTPException(400,"Selected MP3 is missing or unsupported.")
 return p
def known():
 s=settings(); out=[]
 candidates=list(s.get("assets",[])) if isinstance(s.get("assets",[]),list) else []
 if s.get("audio_path"): candidates.append(s["audio_path"])
 for x in candidates:
  try:
   p=Path(x).expanduser().resolve()
   if p.suffix.lower()==".mp3" and p.is_file() and p not in out: out.append(p)
  except (OSError,ValueError,TypeError): pass
 return out
def keydata(p):
 d=settings().get("asset_keys",{}); x=d.get(e.asset_id(p),{}) if isinstance(d,dict) else {}
 t=settings().get("target_keys",{}); return x,t.get(e.asset_id(p),"D Major")
@app.get("/api/state")
def state():
 p=current(); rows=known()
 if p.suffix.lower()==".mp3" and p.is_file() and p not in rows: rows.insert(0,p)
 assets=[]
 for x in rows:
  m,manifest=e.master_status(x); k,t=keydata(x)
  assets.append({"path":str(x),"name":x.name,"master_ready":bool(manifest),"exists":x.is_file(),"original_key":k.get("key","C Major"),"target_key":t,"key_confirmed":bool(k.get("confirmed"))})
 return {"assets":assets,"selected":str(p),"keys":e.KEYS,"status":"Ready when you are."}
@app.post("/api/assets/choose")
def choose(body:Pick):
 global selected,preview
 if not Path("/usr/bin/osascript").exists(): raise HTTPException(501,"The native file picker requires macOS.")
 if body.mode=="files": script='set fs to choose file with prompt "Choose ProPresenter MP3 files" of type {"mp3"} with multiple selections allowed\nset out to ""\nrepeat with f in fs\nset out to out & POSIX path of f & linefeed\nend repeat\nreturn out'
 elif body.mode=="folder": script='set f to choose folder with prompt "Choose ProPresenter media folder"\nreturn POSIX path of f'
 else: raise HTTPException(400,"Invalid picker mode.")
 r=subprocess.run(["/usr/bin/osascript","-e",script],capture_output=True,text=True,timeout=120)
 if r.returncode:
  if "User canceled" in r.stderr: return {"added":0}
  raise HTTPException(400,r.stderr.strip() or "Picker failed.")
 paths=[Path(x).resolve() for x in (r.stdout.strip().splitlines() if body.mode=="files" else [str(p) for p in Path(r.stdout.strip()).glob("*.mp3")])]
 s=settings(); a=known()
 for x in paths:
  if x.suffix.lower()==".mp3" and x.is_file() and not x.is_symlink() and x not in a:a.append(x)
 s["assets"]=[str(x) for x in a]
 if paths:
  selected=next((x for x in paths if x.suffix.lower()==".mp3" and x.is_file()),None)
  if selected:s["audio_path"]=str(selected)
 save(s);preview=None
 return {"added":len(paths)}
@app.post("/api/assets/select")
def select(b:PathBody):
 global selected,preview
 p=Path(b.path).expanduser().resolve()
 if p not in known(): raise HTTPException(403,"Choose this file using the Add MP3 files or Scan folder buttons.")
 selected=p;preview=None;s=settings();s["audio_path"]=str(p);save(s);return {"ok":True}
@app.post("/api/master")
def master():
 p=require()
 if e.master_status(p)[1]: raise HTTPException(409,"Original master already exists.")
 try:e.create_master(p)
 except Exception as x:raise HTTPException(400,str(x))
 return {"ok":True}
@app.post("/api/detect")
def detect():
 p=require();m,manifest=e.master_status(p)
 if not manifest:raise HTTPException(400,"Set the original master first.")
 try:k,c=e.detect_key(m);return {"key":k,"confidence":c}
 except Exception as x:raise HTTPException(400,str(x))
@app.post("/api/keys")
def keys(b:KeyBody):
 global preview
 p=require()
 if str(p)!=b.path or b.field not in ("original_key","target_key") or b.value not in e.KEYS:raise HTTPException(400,"Invalid key selection.")
 s=settings();aid=e.asset_id(p)
 if b.field=="original_key":s.setdefault("asset_keys",{})[aid]={"key":b.value,"confirmed":False}
 else:s.setdefault("target_keys",{})[aid]=b.value
 save(s);preview=None;return {"ok":True}
@app.post("/api/keys/confirm")
def confirm():
 p=require()
 if not e.master_status(p)[1]:raise HTTPException(400,"Set original master first.")
 s=settings();item=s.setdefault("asset_keys",{}).setdefault(e.asset_id(p),{"key":"C Major"});item["confirmed"]=True;save(s);return {"ok":True}
@app.get("/api/audio/original")
def original():
 p=require()
 if p not in known():raise HTTPException(403,"Unregistered audio.")
 m,manifest=e.master_status(p);return FileResponse(m if manifest else p,media_type="audio/mpeg",headers={"Cache-Control":"no-store"})
@app.post("/api/transpose")
def transpose():
 global preview
 p=require();m,manifest=e.master_status(p)
 if not manifest:raise HTTPException(400,"Set the original master first.")
 s=settings();aid=e.asset_id(p);keys=s.get("asset_keys",{}).get(aid,{})
 if not keys.get("confirmed"):raise HTTPException(400,"Confirm the original key first.")
 original=keys.get("key");target=s.get("target_keys",{}).get(aid,"D Major")
 try:
  warning=e.recover_pending_transaction(p,manifest)
  if warning and "needs attention" in warning:raise RuntimeError(warning)
  if e.sha256_file(p)!=e.expected_asset_hash(manifest):raise RuntimeError("The ProPresenter MP3 changed outside this app. No update made.")
  shift=e.transpose_semitones(original,target)
  folder=e.APP_DATA/"Previews"/aid;folder.mkdir(parents=True,exist_ok=True)
  preview=folder/"transposed-preview.mp3"
  if shift==0:shutil.copy2(m,preview);e.validate_audio(preview)
  else:e.render_transposed(m,shift,folder);(folder/"validated-output.mp3").replace(preview)
  return {"preview_url":"/api/audio/preview","status":f"Preview ready · {original} → {target} ({shift:+d} semitones). Listen before updating."}
 except Exception as x:raise HTTPException(400,str(x))
@app.get("/api/audio/preview")
def play_preview():
 if preview is None or not preview.is_file():raise HTTPException(404,"Generate a transposed preview first.")
 return FileResponse(preview,media_type="audio/mpeg",headers={"Cache-Control":"no-store"})
@app.post("/api/replace")
def replace():
 global preview
 p=require();m,manifest=e.master_status(p)
 if not manifest or preview is None or not preview.is_file():raise HTTPException(400,"Generate a preview first.")
 try:
  latest=e.master_status(p)[1]
  if not latest:raise RuntimeError("Protected master is no longer valid.")
  e.replace_asset_transaction(preview,p,latest)
 except Exception as x:raise HTTPException(400,str(x))
 preview=None;return {"ok":True,"status":"ProPresenter updated. Recovery copy saved."}
@app.get("/api/health")
def health():return {"ok":True}


# Serve the built React app from the same local-only FastAPI process.
WEB_DIST = Path(__file__).parent / "webapp" / "dist"
if WEB_DIST.is_dir():
    app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")
