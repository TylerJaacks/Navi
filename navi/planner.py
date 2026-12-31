"""Trip planner: a small web page for drawing a route the virtual car then drives.

    python -m navi.server --tcp 5500 --rom game.nds --gui 8600
    then open http://127.0.0.1:8600/

The page shows the map the navi emulator is serving. Click to drop waypoints,
press Start, and the emulator reports the car moving along that line in its
periodic status, so the game follows it.  Standard library only.
"""
from __future__ import annotations

import json
import math
import queue
import re
import struct
import threading
import urllib.parse
import urllib.request
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import audio, geo

TILE = 256                           # planner map tile, world pixels
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
PX_PER_SECOND_PER_KMH = 1 / 7.03     # the game counts a map pixel as 2000/1024 m


class Trip:
    """Shared between the web page (sets the route) and the emulator (asks where the car is)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.points: list[tuple[float, float]] = []     # world pixels
        self.speed = 40.0                               # km/h
        self.probe: dict = {}       # status fields forced for experiments (/control action "probe")
        self.revision = 0           # goes up whenever the route changes
        self.loop = False
        self.mode = "demo"          # "demo": replay the cartridge's drive; "trip": follow points
        self.running = False
        self._seg, self._along = 0, 0.0
        self.pos: tuple[float, float] | None = None     # last reported car position, world pixels
        self.heading = 0
        self.now_speed = 0
        self.link = False
        self.requests = 0
        self.save_path: str | None = None       # the drawn route is kept here between runs

    def _save(self) -> None:
        if self.save_path:
            try:
                with open(self.save_path, "w", encoding="utf-8") as f:
                    json.dump({"points": self.points, "speed": self.speed, "loop": self.loop,
                               "pos": self.pos if self.mode == "trip" else None}, f)
            except OSError:
                pass

    def load(self, path: str) -> None:
        """Restore the last drawn route (parked at its start) and keep saving to `path`."""
        self.save_path = path
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            pts = [(float(p[0]), float(p[1])) for p in data.get("points", [])]
        except (OSError, ValueError, TypeError, IndexError):
            return
        if pts:
            self.set_route(pts, data.get("speed"), data.get("loop"))
        elif data.get("pos"):
            self.place(*data["pos"][:2])

    # -- from the web page ---------------------------------------------------
    def set_route(self, points, speed=None, loop=None) -> None:
        with self._lock:
            new = [(float(x), float(y)) for x, y in points]
            # Adding or removing pins ahead of the car must not send it back to the start:
            # keep the progress while everything up to the leg being driven is unchanged.
            driven = self._seg + 2
            keep = (self.mode == "trip" and len(new) >= 2 and len(self.points) >= driven
                    and new[:driven] == self.points[:driven])
            arrived = (self.mode == "trip" and len(self.points) >= 2
                       and self._seg >= len(self.points) - 1
                       and new[:len(self.points)] == self.points)
            was_running = self.running
            if new != self.points:
                self.revision += 1
            self.points = new
            if speed is not None:
                self.speed = max(0.0, min(180.0, float(speed)))
            if loop is not None:
                self.loop = bool(loop)
            self.mode = "trip"
            if arrived and len(new) > self._seg + 1:
                self._along = 0.0           # parked at the old goal: carry on from there when started
            elif not keep:
                self.running = False
                self._seg, self._along = 0, 0.0
                if self.points:
                    self.pos = self.points[0]
                self.now_speed = 0
            else:
                self.running = was_running
            self._save()

    def control(self, action: str, speed=None, loop=None) -> None:
        with self._lock:
            if speed is not None:
                self.speed = max(0.0, min(180.0, float(speed)))
            if loop is not None:
                self.loop = bool(loop)
            if action == "start" and len(self.points) >= 2:
                self.mode = "trip"
                if self._seg >= len(self.points) - 1:       # finished: start over
                    self._seg, self._along = 0, 0.0
                self.running = True
            elif action == "pause":
                self.running = False
                self.now_speed = 0
            elif action == "restart":
                self._seg, self._along = 0, 0.0
                self.running = False
                self.now_speed = 0
                if self.points:
                    self.pos = self.points[0]
            elif action == "demo":
                self.mode, self.running = "demo", False

    def place(self, x: float, y: float) -> None:
        """Put the car down at a world pixel, parked, with no route."""
        with self._lock:
            if self.points:
                self.revision += 1
            self.points, self.mode, self.running = [], "trip", False
            self._seg, self._along = 0, 0.0
            self.pos, self.now_speed = (float(x), float(y)), 0
            self._save()

    # -- from the emulator ---------------------------------------------------
    def guidance(self, limit: int = 16):
        """The route as the navi would guide it: (start, [points to pass, ending at the goal],
        metres still to drive).

        None when there is no route to follow or the car has reached its end.  The game
        takes at most 16 points, so a longer route is thinned out evenly, keeping the goal.
        """
        with self._lock:
            if self.mode != "trip" or len(self.points) < 2:
                return None
            if self._seg >= len(self.points) - 1 and not self.loop:
                return None
            ahead = self.points[1:]
            if len(ahead) > limit:
                step = (len(ahead) - 1) / (limit - 1)
                ahead = [ahead[round(i * step)] for i in range(limit)]
            left = math.dist(self.pos or self.points[0], self.points[min(self._seg + 1, len(self.points) - 1)])
            left += sum(math.dist(a, b) for a, b in zip(self.points[self._seg + 1:], self.points[self._seg + 2:]))
            return self.points[0], ahead, left * geo.METRES_PER_PIXEL

    def advance(self, dt: float):
        """Move the car; returns (x, y, heading, speed) in trip mode, None in demo mode."""
        with self._lock:
            if self.mode != "trip" or not (self.points or self.pos):
                return None
            if not self.points:             # put down somewhere, no route yet
                return self.pos[0], self.pos[1], self.heading, 0
            pts = self.points
            if self.running and len(pts) >= 2:
                left = self.speed * PX_PER_SECOND_PER_KMH * max(0.0, min(dt, 5.0))
                while left > 0 and self.running:
                    (x0, y0), (x1, y1) = pts[self._seg], pts[self._seg + 1]
                    seg_len = math.hypot(x1 - x0, y1 - y0)
                    if self._along + left < seg_len:
                        self._along += left
                        left = 0
                    else:
                        left -= seg_len - self._along
                        self._along = 0.0
                        self._seg += 1
                        if self._seg >= len(pts) - 1:
                            if self.loop:
                                self._seg = 0
                            else:               # arrived: park on the last point
                                self._seg = len(pts) - 1
                                self.running = False
                if self._seg < len(pts) - 1:
                    (x0, y0), (x1, y1) = pts[self._seg], pts[self._seg + 1]
                    seg_len = math.hypot(x1 - x0, y1 - y0) or 1.0
                    f = self._along / seg_len
                    self.pos = (x0 + (x1 - x0) * f, y0 + (y1 - y0) * f)
                    self.heading = round(math.degrees(math.atan2(x1 - x0, -(y1 - y0)))) % 360
                else:
                    self.pos = pts[-1]
            self.now_speed = round(self.speed) if self.running else 0
            x, y = self.pos or pts[0]
            return x, y, self.heading, self.now_speed

    def report(self, x: float, y: float, heading: int, speed: int) -> None:
        """The emulator tells us where the car is (used to draw it in demo mode)."""
        with self._lock:
            if self.mode == "demo":
                self.pos, self.heading, self.now_speed = (x, y), heading, speed

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "points": self.points, "speed": self.speed, "loop": self.loop,
                "mode": self.mode, "running": self.running,
                "pos": self.pos, "heading": self.heading, "nowSpeed": self.now_speed,
                "link": self.link, "requests": self.requests,
                "arrived": self.mode == "trip" and len(self.points) >= 2
                           and self._seg >= len(self.points) - 1,
            }


def _png(w: int, h: int, rgb: bytes) -> bytes:
    raw = b"".join(b"\0" + rgb[y * w * 3:(y + 1) * w * 3] for y in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def default_palette() -> list[tuple[int, int, int]]:
    """Stand-in colours when no ROM is given (indices used by maps.TestPattern)."""
    pal = [(250, 243, 221)] * 256
    pal[1], pal[4], pal[6], pal[5], pal[21] = (60, 60, 60), (250, 243, 221), (214, 168, 90), (240, 200, 110), (170, 220, 240)
    return pal


PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Kuruma de DS trip planner</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root{--bg:#f6f3ea;--panel:#fffdf7;--ink:#2b2a26;--muted:#6f6a5e;--line:#ddd6c4;--accent:#e8731a;--go:#3f9b3a;--car:#1f8fd6}
@media (prefers-color-scheme:dark){:root{--bg:#1d1c19;--panel:#272521;--ink:#eee9dc;--muted:#a59f90;--line:#3b3832;--accent:#ff9440;--go:#62c25c;--car:#5bb8f5}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 system-ui,"Segoe UI",sans-serif}
main{display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:16px;padding:16px;height:100vh}
#stage{position:relative;overflow:hidden;border:1px solid var(--line);border-radius:10px;background:#cfc8b6;cursor:crosshair;touch-action:none}
canvas{position:absolute;inset:0;width:100%;height:100%;image-rendering:pixelated}
aside{display:flex;flex-direction:column;gap:14px;overflow:auto}
section{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px}
h1{font-size:18px;margin:0 0 2px}h2{font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--muted);margin:0 0 10px;font-weight:600}
p{margin:0;color:var(--muted);font-size:13px}
.row{display:flex;gap:8px;flex-wrap:wrap}
button{font:inherit;padding:8px 12px;border-radius:8px;border:1px solid var(--line);background:var(--panel);color:var(--ink);cursor:pointer}
button:hover{border-color:var(--muted)}button:disabled{opacity:.45;cursor:default}
button.go{background:var(--go);border-color:var(--go);color:#fff;font-weight:600;flex:1}
button.stop{background:var(--accent);border-color:var(--accent);color:#fff;font-weight:600;flex:1}
label{display:flex;align-items:center;gap:8px;font-size:14px}
input[type=range]{flex:1;accent-color:var(--accent)}
input:not([type]){flex:1;min-width:0;font:inherit;padding:8px 10px;border-radius:8px;border:1px solid var(--line);background:var(--panel);color:var(--ink)}
#stage::after{content:"";position:absolute;left:50%;top:50%;width:14px;height:14px;margin:-7px;pointer-events:none;background:linear-gradient(#0008,#0008) center/2px 100% no-repeat,linear-gradient(#0008,#0008) center/100% 2px no-repeat}
dl{display:grid;grid-template-columns:auto 1fr;gap:4px 12px;margin:0;font-size:14px}dt{color:var(--muted)}dd{margin:0;text-align:right;font-variant-numeric:tabular-nums}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:#b33;margin-right:6px}.dot.on{background:var(--go)}
.hint{position:absolute;left:12px;bottom:12px;background:rgba(0,0,0,.62);color:#fff;padding:6px 10px;border-radius:8px;font-size:12.5px;pointer-events:none}
@media (max-width:760px){main{grid-template-columns:1fr;height:auto}#stage{height:70vh}}
</style></head><body><main>
<div id="stage"><canvas id="c"></canvas><div class="hint">Click: add waypoint &nbsp;·&nbsp; Drag: pan &nbsp;·&nbsp; Wheel: zoom</div></div>
<aside>
<section><h1>Trip planner</h1><p>Draw a route on the navi's map. The virtual car drives it and the game follows.</p></section>
<section><h2>Drive</h2>
<div class="row" style="margin-bottom:10px"><button id="start" class="go">Start</button><button id="pause" class="stop">Pause</button></div>
<div class="row" style="margin-bottom:12px"><button id="restart">Back to start</button><button id="demo">Demo drive</button></div>
<label>Speed <input id="speed" type="range" min="5" max="120" step="5" value="40"><span id="speedv" style="min-width:64px;text-align:right">40 km/h</span></label>
<label style="margin-top:8px"><input id="loop" type="checkbox"> Loop the route</label>
<label style="margin-top:8px"><input id="sound" type="checkbox"> Play the game's sound here</label></section>
<section><h2>Route</h2>
<dl><dt>Waypoints</dt><dd id="n">0</dd><dt>Length</dt><dd id="len">0 m</dd><dt>Time at speed</dt><dd id="eta">–</dd></dl>
<div class="row" style="margin-top:12px"><button id="undo">Undo point</button><button id="clear">Clear</button><button id="center">Find car</button></div></section>
<section id="gosec"><h2>Go to</h2>
<form id="gof" class="row"><input id="goq" placeholder="35.6812, 139.7671 or a place name" autocomplete="off"><button>Go</button></form>
<p id="gomsg" style="margin-top:8px"></p>
<div class="row" style="margin-top:10px"><button id="carhere">Put the car at the map centre</button></div></section>
<section><h2>Status</h2>
<dl><dt>Game link</dt><dd><span id="linkdot" class="dot"></span><span id="link">waiting</span></dd>
<dt>Map data</dt><dd id="mapst">–</dd><dt>Mode</dt><dd id="mode">–</dd><dt>Car speed</dt><dd id="cs">–</dd><dt>Heading</dt><dd id="hd">–</dd><dt>Position</dt><dd id="pos">–</dd></dl></section>
</aside></main>
<script>
const cv=document.getElementById('c'),ctx=cv.getContext('2d'),stage=document.getElementById('stage');
let info=null,pts=[],st=null,view={x:0,y:0,z:1.5},dirty=true,centered=false;
const T=256,tiles=new Map();let loading=0;
function inMap(cx,cy){return !info.bounded||(cx*T<info.x0+info.w&&(cx+1)*T>info.x0&&cy*T<info.y0+info.h&&(cy+1)*T>info.y0)}
function tile(cx,cy){const k=cx+','+cy;let t=tiles.get(k);
 if(!t){if(tiles.size>600){for(const [k2,t2] of tiles){if(!t2.busy){tiles.delete(k2);if(tiles.size<=450)break}}}t={bmp:null,busy:false,pending:true,at:0};tiles.set(k,t)}
 if(t.pending&&!t.busy&&loading<6&&Date.now()-t.at>2500){t.busy=true;loading++;t.at=Date.now();
  fetch('/tile?x='+cx+'&y='+cy).then(async r=>{if(!r.ok)throw 0;t.pending=r.headers.get('X-Pending')=='1';t.bmp=await createImageBitmap(await r.blob())}).catch(()=>{}).finally(()=>{t.busy=false;loading--;dirty=true})}
 return t}
function lat(y){return (67108864-y)*33/2/921600}function lon(x){return x*20/921600}
const $=id=>document.getElementById(id);
async function api(path,body){const r=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:undefined);return r.json()}
function resize(){const r=stage.getBoundingClientRect(),d=devicePixelRatio||1;cv.width=r.width*d;cv.height=r.height*d;dirty=true}
function toScreen(p){return[(p[0]-info.x0-view.x)*view.z,(p[1]-info.y0-view.y)*view.z]}
function toWorld(sx,sy){return[sx/view.z+view.x+info.x0,sy/view.z+view.y+info.y0]}
function draw(){if(!info)return;const d=devicePixelRatio||1;ctx.setTransform(d,0,0,d,0,0);ctx.clearRect(0,0,cv.width,cv.height);
 ctx.imageSmoothingEnabled=view.z*d%1>0.01;ctx.imageSmoothingQuality='high';{const r=stage.getBoundingClientRect(),wx=view.x+info.x0,wy=view.y+info.y0,z=view.z;
  for(let cy=Math.floor(wy/T);cy*T<wy+r.height/z;cy++)for(let cx=Math.floor(wx/T);cx*T<wx+r.width/z;cx++){if(!inMap(cx,cy))continue;const t=tile(cx,cy);
   const x=Math.round((cx*T-wx)*z*d)/d,y=Math.round((cy*T-wy)*z*d)/d,x2=Math.round(((cx+1)*T-wx)*z*d)/d,y2=Math.round(((cy+1)*T-wy)*z*d)/d;
   if(t.bmp)ctx.drawImage(t.bmp,x,y,x2-x,y2-y);else{ctx.fillStyle='#e9e2cf';ctx.fillRect(x,y,x2-x,y2-y)}}}
 if(pts.length){ctx.lineJoin='round';ctx.lineCap='round';ctx.beginPath();pts.forEach((p,i)=>{const s=toScreen(p);i?ctx.lineTo(s[0],s[1]):ctx.moveTo(s[0],s[1])});
  ctx.strokeStyle='rgba(255,255,255,.9)';ctx.lineWidth=7;ctx.stroke();ctx.strokeStyle='#e8731a';ctx.lineWidth=4;ctx.stroke();
  pts.forEach((p,i)=>{const s=toScreen(p),last=i==pts.length-1&&i>0;ctx.beginPath();ctx.arc(s[0],s[1],last?8:6,0,7);ctx.fillStyle=i==0?'#3f9b3a':last?'#c0261c':'#e8731a';ctx.fill();ctx.lineWidth=2;ctx.strokeStyle='#fff';ctx.stroke();
   ctx.fillStyle='#fff';ctx.font='bold 10px system-ui';ctx.textAlign='center';ctx.textBaseline='middle';ctx.fillText(i==0?'S':last?'G':i,s[0],s[1]+.5)})}
 if(st&&st.pos){const s=toScreen(st.pos);ctx.save();ctx.translate(s[0],s[1]);ctx.rotate(st.heading*Math.PI/180);ctx.beginPath();ctx.moveTo(0,-13);ctx.lineTo(9,10);ctx.lineTo(0,5);ctx.lineTo(-9,10);ctx.closePath();
  ctx.fillStyle='#1f8fd6';ctx.fill();ctx.lineWidth=2.5;ctx.strokeStyle='#fff';ctx.stroke();ctx.restore()}
 dirty=false}
function loop(){if(dirty)draw();requestAnimationFrame(loop)}
function routeStats(){let L=0;for(let i=1;i<pts.length;i++)L+=Math.hypot(pts[i][0]-pts[i-1][0],pts[i][1]-pts[i-1][1]);const m=L*2,v=+$('speed').value;
 $('n').textContent=pts.length;$('len').textContent=m>=1000?(m/1000).toFixed(2)+' km':Math.round(m)+' m';
 const t=m/(v/3.6);$('eta').textContent=pts.length>1?(t>=60?Math.floor(t/60)+' min '+Math.round(t%60)+' s':Math.round(t)+' s'):'–'}
function sendRoute(){api('/route',{points:pts,speed:+$('speed').value,loop:$('loop').checked});routeStats();dirty=true}
function centerOn(p){const r=stage.getBoundingClientRect();view.x=p[0]-info.x0-r.width/2/view.z;view.y=p[1]-info.y0-r.height/2/view.z;dirty=true}
async function poll(){try{st=await api('/state');
 $('linkdot').className='dot'+(st.link?' on':'');$('link').textContent=st.link?'connected':'waiting for the game';
 $('mode').textContent=st.mode=='demo'?'demo drive':st.running?'driving the route':st.arrived?'arrived':'parked';
 $('cs').textContent=st.nowSpeed+' km/h';$('hd').textContent=st.heading+'°';
 $('pos').textContent=st.pos?lat(st.pos[1]).toFixed(5)+', '+lon(st.pos[0]).toFixed(5):'–';
 $('mapst').textContent=st.mapQueue==null?'built in':st.mapQueue?'downloading '+st.mapQueue+' area'+(st.mapQueue>1?'s':''):'up to date';
 $('start').disabled=pts.length<2||st.running;$('pause').disabled=!st.running;
 if(!centered&&st.pos){centerOn(st.pos);centered=true}dirty=true}catch(e){$('link').textContent='planner offline';$('linkdot').className='dot'}}
let drag=null;
stage.addEventListener('pointerdown',e=>{drag={x:e.clientX,y:e.clientY,vx:view.x,vy:view.y,moved:false};stage.setPointerCapture(e.pointerId)});
stage.addEventListener('pointermove',e=>{if(!drag)return;const dx=e.clientX-drag.x,dy=e.clientY-drag.y;if(Math.abs(dx)+Math.abs(dy)>4)drag.moved=true;if(drag.moved){view.x=drag.vx-dx/view.z;view.y=drag.vy-dy/view.z;dirty=true}});
stage.addEventListener('pointerup',e=>{if(drag&&!drag.moved){const r=stage.getBoundingClientRect(),w=toWorld(e.clientX-r.left,e.clientY-r.top);
  if(!info.bounded||w[0]>=info.x0&&w[1]>=info.y0&&w[0]<info.x0+info.w&&w[1]<info.y0+info.h){pts.push([Math.round(w[0]),Math.round(w[1])]);sendRoute()}}drag=null});
stage.addEventListener('wheel',e=>{e.preventDefault();const r=stage.getBoundingClientRect(),sx=e.clientX-r.left,sy=e.clientY-r.top,w=toWorld(sx,sy);
 view.z=Math.max(info.bounded?.4:.5,Math.min(6,view.z*(e.deltaY<0?1.2:1/1.2)));view.x=w[0]-info.x0-sx/view.z;view.y=w[1]-info.y0-sy/view.z;dirty=true},{passive:false});
$('speed').oninput=()=>{$('speedv').textContent=$('speed').value+' km/h';routeStats();api('/control',{action:'set',speed:+$('speed').value,loop:$('loop').checked})};
let player=null;$('sound').onchange=()=>{if(player){player.pause();player.src='';player=null}if($('sound').checked){player=new Audio('/sound.wav?'+Date.now());player.play().catch(()=>{$('sound').checked=false})}};
$('loop').onchange=()=>api('/control',{action:'set',speed:+$('speed').value,loop:$('loop').checked});
$('start').onclick=()=>api('/control',{action:'start',speed:+$('speed').value,loop:$('loop').checked}).then(poll);
$('pause').onclick=()=>api('/control',{action:'pause'}).then(poll);
$('restart').onclick=()=>api('/control',{action:'restart'}).then(poll);
$('demo').onclick=()=>api('/control',{action:'demo'}).then(poll);
$('undo').onclick=()=>{pts.pop();sendRoute()};
$('clear').onclick=()=>{pts=[];sendRoute()};
$('center').onclick=()=>{if(st&&st.pos)centerOn(st.pos)};
$('gof').onsubmit=async e=>{e.preventDefault();$('gomsg').textContent='Looking…';try{const r=await api('/goto',{q:$('goq').value});
 if(r.x==null)$('gomsg').textContent=r.error||'Not found';else{centerOn([r.x,r.y]);$('gomsg').textContent=r.name||''}}catch(x){$('gomsg').textContent='Search failed'}};
$('carhere').onclick=()=>{const r=stage.getBoundingClientRect(),w=toWorld(r.width/2,r.height/2);pts=[];api('/control',{action:'place',x:w[0],y:w[1]}).then(()=>{routeStats();poll()})};
addEventListener('resize',resize);
(async()=>{info=await api('/info');if(info.bounded)$('gosec').style.display='none';setInterval(()=>dirty=true,1000);const s=await api('/state');pts=s.points.map(p=>[p[0],p[1]]);
 $('speed').value=s.speed;$('speedv').textContent=s.speed+' km/h';$('loop').checked=s.loop;resize();routeStats();poll();setInterval(poll,150);loop()})();
</script></body></html>
"""


def find_place(query: str) -> dict:
    """'lat, lon' in degrees, or a place name looked up with OpenStreetMap's Nominatim."""
    m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*[, ]\s*(-?\d+(?:\.\d+)?)\s*", query)
    if m:
        la, lo, name = float(m.group(1)), float(m.group(2)), ""
    else:
        url = NOMINATIM_URL + "?" + urllib.parse.urlencode({"q": query[:200], "format": "jsonv2", "limit": 1})
        req = urllib.request.Request(url, headers={"User-Agent": "kuruma-navi-bridge/0.1"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            hits = json.load(resp)
        if not hits:
            return {"error": "Nothing found for that name"}
        la, lo, name = float(hits[0]["lat"]), float(hits[0]["lon"]), hits[0].get("display_name", "")
    if not (-80 < la < 80 and -180 <= lo <= 180):
        return {"error": "That is not a latitude, longitude pair"}
    x, y = geo.to_pixel(geo.deg(la), geo.deg(lo))
    return {"x": x, "y": y, "name": name}


def start(trip: Trip, source, palette, origin: tuple[int, int], size: tuple[int, int], port: int,
          bounded: bool = True, sound=None):
    """Serve the planner page in a background thread; returns the HTTP server.

    A bounded map is one fixed window (the cartridge's sample map); otherwise the page
    scrolls anywhere and tiles are drawn as they come into view.
    """
    x0, y0 = origin
    w, h = size
    cache: dict[tuple[int, int], bytes] = {}
    table = [bytes(c) for c in palette]

    def tile(cx: int, cy: int) -> tuple[bytes, bool]:
        pending = hasattr(source, "ready") and not source.ready(cx * TILE, cy * TILE,
                                                                (cx + 1) * TILE, (cy + 1) * TILE)
        png = None if pending else cache.get((cx, cy))
        if png is None:
            px = source.render(cx * TILE, cy * TILE, TILE, TILE)
            png = _png(TILE, TILE, b"".join(table[v] for v in px))
            if not pending:
                if len(cache) > 2000:
                    cache.clear()
                cache[(cx, cy)] = png
        return png, pending

    version = [getattr(source, "version", 0)]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):      # keep the protocol log readable
            pass

        def _send(self, code: int, ctype: str, body: bytes, extra=()) -> None:
            self.send_response(code)
            for k, v in extra:
                self.send_header(k, v)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _sound(self) -> None:
            """The game's sound as a WAV that never ends, with silence while the game is quiet."""
            listener = sound.listen()
            quiet = bytes(2 * (audio.RATE // 5))
            try:
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(audio.wav_header())
                while True:
                    try:
                        block = listener.get(timeout=0.2)
                    except queue.Empty:
                        block = quiet
                    self.wfile.write(block)
                    self.wfile.flush()
            except OSError:
                pass                        # the page was closed
            finally:
                sound.leave(listener)

        def _json(self, obj) -> None:
            self._send(200, "application/json", json.dumps(obj).encode())

        def do_GET(self) -> None:
            path = self.path.split("?")[0]
            if path == "/":
                self._send(200, "text/html; charset=utf-8", PAGE.encode())
            elif path == "/sound.wav" and sound is not None:
                self._sound()
            elif path == "/info":
                self._json({"x0": x0, "y0": y0, "w": w, "h": h, "bounded": bounded})
            elif path == "/state":
                snap = trip.snapshot()
                snap["mapQueue"] = source.pending() if hasattr(source, "pending") else None
                self._json(snap)
            elif path == "/tile":
                try:
                    q = urllib.parse.parse_qs(self.path.partition("?")[2])
                    cx, cy = int(q["x"][0]), int(q["y"][0])
                except (KeyError, ValueError, IndexError):
                    self._send(400, "text/plain", b"bad tile")
                    return
                if getattr(source, "version", 0) != version[0]:     # new map data: redraw
                    version[0] = source.version
                    cache.clear()
                png, pending = tile(cx, cy)
                self._send(200, "image/png", png, [("X-Pending", "1" if pending else "0")])
            else:
                self._send(404, "text/plain", b"not found")

        def do_POST(self) -> None:
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n > 1 << 20:
                    raise ValueError("too large")
                data = json.loads(self.rfile.read(n) or b"{}")
                if self.path == "/route":
                    pts = [(float(p[0]), float(p[1])) for p in data.get("points", [])][:500]
                    trip.set_route(pts, data.get("speed"), data.get("loop"))
                    if hasattr(source, "prefetch_route"):
                        source.prefetch_route(pts)
                elif self.path == "/goto":
                    if bounded:
                        raise ValueError("this map has no other places")
                    try:
                        self._json(find_place(str(data.get("q", ""))))
                    except OSError as exc:
                        self._json({"error": f"Search failed ({exc})"})
                    return
                elif self.path == "/control" and data.get("action") == "probe":
                    trip.probe = {str(k): int(v) for k, v in (data.get("fields") or {}).items()}
                    self._json({"probe": trip.probe})
                    return
                elif self.path == "/control" and data.get("action") == "place":
                    trip.place(float(data["x"]), float(data["y"]))
                    if hasattr(source, "prefetch"):
                        source.prefetch(int(data["x"]), int(data["y"]))
                elif self.path == "/control":
                    trip.control(str(data.get("action", "")), data.get("speed"), data.get("loop"))
                else:
                    self._send(404, "text/plain", b"not found")
                    return
                self._json(trip.snapshot())
            except (ValueError, TypeError, KeyError, IndexError) as exc:
                self._send(400, "text/plain", str(exc).encode())

    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def map_window(start_lat: int, start_lon: int, tile_w: int, tile_h: int) -> tuple[int, int]:
    """Top-left world pixel of the map copy that contains the starting position."""
    x, y = geo.to_pixel(start_lat, start_lon)
    return x - x % tile_w, y - y % tile_h
