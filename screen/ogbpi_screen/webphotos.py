"""Photos on a phone: the mirror's web server also serves the vault's photos, read-only,
so the phone's own pinch-zoom works on the full-size preview.

Same access as the mirror (Tailscale devices, or a device paired with the mirror code).
Only files listed in a session's manifest (proven copies) are ever served; nothing on
the vault is written. Keep / Reject from the phone go where the rig's own marks go
(boot card, then the session's review notes on the vault, append-only).
"""

import json
import os

from . import geotag, imagecheck, marks
from .model import session_files, sessions
from .thumbs import preview_bytes


class PhotoSource:
    def __init__(self, shell):
        self.shell = shell

    # ---- what there is ----------------------------------------------------------------

    def vault(self):
        v = (self.shell.status or {}).get("vault") or {}
        return v.get("path")

    def marks_root(self):
        return os.path.join(self.shell.data_dir, "apps", "photos", "marks")

    def sessions(self):
        vp = self.vault()
        if not vp:
            return []
        out = []
        for s in sessions(vp):
            out.append({"rel": s["rel"], "at": s["at"], "owner": s["owner"], "card": s["card"],
                        "files": s["files"]})
        return out

    def known_session(self, rel):
        vp = self.vault()
        return vp and rel and any(s["rel"] == rel for s in sessions(vp))

    def session(self, rel):
        """Photos of a session with what the checks found and the marks."""
        vp = self.vault()
        if not self.known_session(rel):
            return None
        files = session_files(vp, rel)
        d = self.shell.checks_dir()
        chk = self.shell.checks.get(rel) or {}
        img = imagecheck.load(d, rel) if d else None
        flags = imagecheck.flags(img, chk.get("burst_stems")) if img else {}
        places = ((geotag.load(d, rel) or {}).get("places") or {}) if d else {}
        mk = marks.load(self.marks_root(), self.shell.vault_id(), rel)
        mf = {os.path.splitext(f)[0] for f in chk.get("manual_focus") or []}
        photos, seen = [], {}
        for f in files:
            st = os.path.splitext(f)[0]
            if st in seen:
                photos[seen[st]]["files"].append(f)
                continue
            seen[st] = len(photos)
            photos.append({"stem": st, "files": [f], "flags": flags.get(st, []), "place": places.get(st),
                           "edge": ((img or {}).get("photos", {}).get(st) or {}).get("edge"),
                           "mark": mk.get(st), "mf": st in mf})
        for p in photos:  # show the JPEG of a pair (smaller, no TIFF to parse)
            p["files"].sort(key=lambda f: 0 if f.lower().endswith((".jpg", ".jpeg")) else 1)
        return {"rel": rel, "photos": photos, "measured": len((img or {}).get("photos") or {})}

    def file_path(self, rel, name):
        """The photo's path on the vault, only if the session's manifest lists it."""
        vp = self.vault()
        if not self.known_session(rel) or name not in session_files(vp, rel):
            return None
        return os.path.join(vp, rel, name)

    def image(self, rel, name, kind):
        """(content type, bytes) or None. kind: grid, view, full (the embedded full-size JPEG)."""
        p = self.file_path(rel, name)
        if not p:
            return None
        if kind == "full":
            data = preview_bytes(p)
            return ("image/jpeg", data) if data else None
        im = self.shell.thumb(p, "view" if kind == "view" else "grid")
        if im is None:
            return None
        import io
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
        return ("image/jpeg", buf.getvalue())

    def mark(self, rel, stem, value):
        if value not in (marks.KEEP, marks.REJECT, None):
            return False
        vp = self.vault()
        if not self.known_session(rel) or not any(os.path.splitext(f)[0] == stem for f in session_files(vp, rel)):
            return False
        vid = self.shell.vault_id()
        m = marks.load(self.marks_root(), vid, rel)
        if value is None:
            m.pop(stem, None)
        else:
            m[stem] = value
        marks.save(self.marks_root(), vid, rel, m)
        self.shell.review_sync(rel)
        return True


PAGE = r"""<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>OGBpi photos</title>
<style>
body{margin:0;background:#000;color:#fff;font:15px -apple-system,sans-serif}
header{position:sticky;top:0;background:#111;padding:10px 12px;display:flex;gap:8px;align-items:center;z-index:2}
header b{flex:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
button{background:#0060e6;color:#fff;border:1px solid #96c8ff;border-radius:10px;padding:8px 12px;font:inherit}
button.on{background:#fff;color:#000;border-color:#fff}
.row{padding:12px;border-bottom:1px solid #222}.row small{color:#c4cdda}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(110px,1fr));gap:4px;padding:4px}
.t{position:relative}.t img{width:100%;aspect-ratio:3/2;object-fit:cover;border-radius:6px;display:block}
.t.rej img{opacity:.35}
.b{position:absolute;left:4px;top:4px;font:bold 11px sans-serif;padding:2px 5px;border-radius:5px;color:#000}
.best{background:#28e66e}.soft,.shake{background:#ffb400}.blown{background:#ff4848;color:#fff}.dark{background:#343a46;color:#fff}
.m{position:absolute;right:4px;bottom:4px;font:bold 14px sans-serif}
#v{display:none}#v img{width:100%;display:block}
#info{padding:10px 12px;color:#e6e6e6}#info span{margin-right:10px}
.bar{display:flex;gap:8px;padding:8px 12px;position:sticky;bottom:0;background:#111}
.bar button{flex:1}
</style></head><body>
<header><button id="back" onclick="up()">‹</button><b id="title">Backups</b>
<button id="flt" onclick="toggleFlagged()" style="display:none">Flagged</button></header>
<div id="list"></div>
<div id="v"><div id="info"></div><img id="full" alt="">
<div class="bar"><button onclick="step(-1)">‹ Prev</button><button id="keep" onclick="mark('keep')">Keep</button>
<button id="rej" onclick="mark('reject')">Reject</button><button onclick="step(1)">Next ›</button></div></div>
<script>
const $=id=>document.getElementById(id);let sess=null,data=null,shown=[],idx=0,flagged=false;
const q=o=>Object.entries(o).map(([k,v])=>k+'='+encodeURIComponent(v)).join('&');
const img=(f,k)=>'img?'+q({s:sess,f:f,k:k});
const label={best:'★ BEST',soft:'SOFT',shake:'SHAKE?',blown:'BLOWN',dark:'DARK'};
async function j(u,o){const r=await fetch(u,o);if(r.status==403){document.body.innerHTML='<p>Not allowed: pair with the mirror code first.</p>';throw 0;}return r.json();}
async function home(){sess=null;$('v').style.display='none';$('list').style.display='';$('flt').style.display='none';
  $('title').textContent='Backups';const ss=await j('api/sessions');
  $('list').innerHTML=ss.length?'':'<p class="row">No vault, or no backups yet.</p>';
  for(const s of ss){const d=document.createElement('div');d.className='row';
    const t=new Date(s.at*1000);d.innerHTML='<b>'+t.toLocaleDateString()+' '+t.toTimeString().slice(0,5)+
      '</b> · '+s.owner+'<br><small>'+(s.files!=null?s.files+' files':'')+(s.card?' · card '+s.card:'')+'</small>';
    d.onclick=()=>open_(s.rel);$('list').appendChild(d);}}
async function open_(rel){sess=rel;data=await j('api/session?'+q({s:rel}));$('flt').style.display='';grid();}
function grid(){$('v').style.display='none';$('list').style.display='';$('flt').style.display='';
  shown=data.photos.filter(p=>!flagged||p.flags.some(f=>f!='best'));
  $('title').textContent=sess.split('/').pop().slice(0,15)+' · '+shown.length;$('flt').className=flagged?'on':'';
  const g=document.createElement('div');g.className='grid';
  shown.forEach((p,i)=>{const d=document.createElement('div');d.className='t'+(p.mark=='reject'?' rej':'');
    const f=['shake','soft','blown','dark','best'].find(x=>p.flags.includes(x));
    d.innerHTML='<img loading="lazy" src="'+img(p.files[0],'grid')+'">'+(f?'<span class="b '+f+'">'+label[f]+'</span>':'')+
      (p.mark?'<span class="m">'+(p.mark=='keep'?'✅':'❌')+'</span>':'');
    d.onclick=()=>view(i);g.appendChild(d);});
  $('list').innerHTML='';$('list').appendChild(g);}
function toggleFlagged(){flagged=!flagged;grid();}
function view(i){idx=i;const p=shown[i];$('list').style.display='none';$('v').style.display='block';$('flt').style.display='none';
  $('title').textContent=p.files[0].split('/').pop()+' · '+(i+1)+'/'+shown.length;
  const full=$('full');full.src=img(p.files[0],'view');const hi=new Image();hi.onload=()=>{if(shown[idx]===p)full.src=hi.src};
  hi.src=img(p.files[0],'full');
  $('info').innerHTML=p.flags.map(f=>'<span>'+label[f]+'</span>').join('')+(p.mf?'<span>Manual focus</span>':'')+
    (p.edge?'<span>focus: edges '+p.edge.toFixed(1)+' px'+(p.edge>%s?' (in focus 2-3)':'')+'</span>':'')+
    (p.place?'<span>📍 '+p.place[0].toFixed(5)+', '+p.place[1].toFixed(5)+'</span>':'')+
    '<span style="color:#888">pinch to zoom · full size</span>';
  $('keep').className=p.mark=='keep'?'on':'';$('rej').className=p.mark=='reject'?'on':'';window.scrollTo(0,0);}
function step(d){if(shown.length)view((idx+d+shown.length)%shown.length);}
async function mark(v){const p=shown[idx];const nv=p.mark==v?null:v;
  const r=await j('api/mark',{method:'POST',body:JSON.stringify({s:sess,stem:p.stem,mark:nv})});
  if(r.ok){p.mark=nv;view(idx);}}
function up(){if($('v').style.display!='none')grid();else home();}
home();
</script></body></html>"""
PAGE = PAGE.replace("p.edge>%s", f"p.edge>{imagecheck.SOFT_EDGE}")



def handle_get(src, path, params):
    """(status, content type, body) for /photos/..., or None if not a photos path."""
    if path == "/photos/":
        return 200, "text/html; charset=utf-8", PAGE.encode()
    if path == "/photos/api/sessions":
        return 200, "application/json", json.dumps(src.sessions()).encode()
    if path == "/photos/api/session":
        r = src.session(params.get("s", ""))
        return (200, "application/json", json.dumps(r).encode()) if r else (404, "text/plain", b"no such backup")
    if path == "/photos/img":
        r = src.image(params.get("s", ""), params.get("f", ""), params.get("k", "grid"))
        return (200, r[0], r[1]) if r else (404, "text/plain", b"not found")
    return None


def handle_post(src, path, body):
    if path != "/photos/api/mark":
        return None
    try:
        b = json.loads(body)
        ok = src.mark(b.get("s", ""), b.get("stem", ""), b.get("mark"))
    except (ValueError, AttributeError, OSError):
        ok = False
    return 200, "application/json", json.dumps({"ok": ok}).encode()
