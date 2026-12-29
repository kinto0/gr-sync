#!/usr/bin/env python3
import os, json, time, subprocess, shutil, sys
BASE=os.environ.get("GR_SYNC_HOME", os.path.dirname(os.path.abspath(__file__)))
INC=os.environ.get("GR_INCOMING", os.path.join(BASE,"incoming"))
ARC=os.environ.get("GR_ARCHIVE", os.path.join(BASE,"archive"))
RCLONE_REMOTE=os.environ.get("GR_RCLONE_REMOTE","gphotos")
RCLONE_ALBUM=os.environ.get("GR_RCLONE_ALBUM","GR-Camera")
STATE=os.path.join(BASE,"uploaded.json"); LOG=os.path.join(BASE,"upload.log")
EXTS={".jpg",".jpeg",".dng",".mp4",".mov"}
def log(m):
    line=f"{time.strftime('%Y-%m-%d %H:%M:%S')} {m}"
    print(line,flush=True)
    with open(LOG,"a") as f: f.write(line+"\n")
def load_state():
    try: return json.load(open(STATE))
    except Exception: return {}
def save_state(s):
    tmp=STATE+".tmp"; json.dump(s,open(tmp,"w"),indent=1); os.replace(tmp,STATE)
def rclone_ready():
    try:
        out=subprocess.run(["rclone","listremotes"],capture_output=True,text=True,timeout=30)
        return f"{RCLONE_REMOTE}:" in out.stdout
    except Exception: return False
def stable(path):
    try:
        s1=os.path.getsize(path); time.sleep(5); return s1==os.path.getsize(path) and s1>0
    except OSError: return False
def main():
    os.makedirs(INC,exist_ok=True); os.makedirs(ARC,exist_ok=True)
    log("grsync watcher started")
    warned=False
    while True:
        if not rclone_ready():
            if not warned: log(f"rclone remote {RCLONE_REMOTE!r} not configured yet; idling, retry every 5 min"); warned=True
            time.sleep(300); continue
        warned=False
        state=load_state()
        for root,dirs,files in os.walk(INC):
            for name in sorted(files):
                if os.path.splitext(name)[1].lower() not in EXTS: continue
                path=os.path.join(root,name); rel=os.path.relpath(path,INC)
                try: size=os.path.getsize(path)
                except OSError: continue
                key=f"{rel}:{size}"
                if key in state:
                    # already uploaded; move to archive if still here
                    dest=os.path.join(ARC,rel); os.makedirs(os.path.dirname(dest),exist_ok=True)
                    try: shutil.move(path,dest)
                    except OSError: pass
                    continue
                if not stable(path): continue
                log(f"uploading {rel} ({size} bytes)")
                r=subprocess.run(["rclone","copy",path,f"{RCLONE_REMOTE}:album/{RCLONE_ALBUM}","--log-level","INFO"],
                                 capture_output=True,text=True)
                if r.returncode==0:
                    state[key]={"uploaded":time.strftime("%Y-%m-%d %H:%M:%S"),"size":size}
                    save_state(state)
                    dest=os.path.join(ARC,rel); os.makedirs(os.path.dirname(dest),exist_ok=True)
                    try: shutil.move(path,dest)
                    except OSError as e: log(f"archive move failed {rel}: {e}")
                    log(f"done {rel}")
                else:
                    log(f"FAILED {rel}: {(r.stderr or r.stdout)[-500:]}")
        time.sleep(60)
if __name__=="__main__": main()
