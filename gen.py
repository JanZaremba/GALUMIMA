#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Generátor vrstvené mozaiky GALUMIMA. Model navrhuje vzor a barvu,
příkon ze Shelly ovlivňuje krytí. Každá dokončená vrstva má vlastní
snímek a záznamy o dlaždicích. Večer vzniká samostatný denní otisk.
"""
import os, sys, json, time, math, random, struct, zlib, gzip, urllib.request, argparse, datetime
# Pantone paleta (barvy laděné k sousedům). Kvůli pythonu -I přidáme cestu ke skriptu ručně.
try:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import pantone as PT
except Exception as _e:
    PT = None
    print("Pantone nedostupne, padam na stary vyber barev:", _e, file=sys.stderr)

# ---- konfigurace ----
W, H = 1920, 1080
TILE, SPR = 42, 20
PX = TILE // SPR
COLS, ROWS = W // TILE, H // TILE
TOTAL = COLS * ROWS
PCOLS, PROWS = COLS + 3, ROWS + 3  # kreslíme i prstenec přes okraj (posun vrstvy ±půl dlaždice) -> plné pokrytí
PTOTAL = PCOLS * PROWS
TARIFF = 6.0                      # Kč/kWh
SHELLY_URL = os.environ.get("SHELLY_URL")
BG = (12, 13, 18)                 # #0c0d12
OUT = os.environ.get("GALERIE_OUT") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
GAL = os.path.join(OUT, "galerie")
STATE = os.path.join(OUT, "state.json")
GALJSON = os.path.join(OUT, "gallery.json")
FB_RAW = os.path.join(OUT, "canvas.raw.gz")   # framebuffer pro obnovu
TILESJSON = os.path.join(OUT, "tiles.json")   # rodokmeny dlaždic (veřejné, pro viewer)
SNAP_HOUR = 22
USE_SHELLY = True                 # demo ho vypne, ať nečeká na síťový timeout
USE_MODEL  = True                 # Gemma 270M SÁM dělá dlaždici: kreslí vzor i vybírá barvu
LLAMA_HOST = os.environ.get("LLAMA_HOST", "127.0.0.1:8090")
LLAMA_URL  = "http://%s/completion" % LLAMA_HOST           # kreslení vzoru 7×7
CHAT_URL   = "http://%s/v1/chat/completions" % LLAMA_HOST  # výběr barvy
GRID = 7                          # model kreslí ikonu v mřížce 7×7
COLORS = {"red":(222,84,90),"vermilion":(228,108,80),"orange":(230,134,78),"amber":(226,166,82),
          "gold":(214,196,92),"yellow":(222,212,96),"lime":(176,204,92),"chartreuse":(150,200,96),
          "green":(96,190,110),"emerald":(80,188,142),"teal":(72,182,176),"aqua":(90,196,206),
          "cyan":(96,178,216),"sky":(104,160,222),"azure":(96,140,214),"blue":(94,124,210),
          "indigo":(120,118,206),"violet":(146,112,200),"purple":(168,108,196),"magenta":(198,102,178),
          "pink":(220,112,164),"rose":(222,112,136),"coral":(226,122,112),"slate":(150,160,180)}

# ---- framebuffer (bytearray RGB) ----
fb = bytearray(BG * (W * H))

def put(x, y, rgb, a):
    if x < 0 or y < 0 or x >= W or y >= H:
        return
    i = (y * W + x) * 3
    r, g, b = rgb
    fb[i]   = int(fb[i]   * (1 - a) + r * a)
    fb[i+1] = int(fb[i+1] * (1 - a) + g * a)
    fb[i+2] = int(fb[i+2] * (1 - a) + b * a)

def fill_tile(bx, by, rgb):
    for yy in range(TILE):
        y = by + yy
        if 0 <= y < H:
            base = (y * W + bx) * 3
            for xx in range(TILE):
                x = bx + xx
                if 0 <= x < W:
                    j = base + xx*3
                    fb[j], fb[j+1], fb[j+2] = rgb

# ---- barvy (HSL -> RGB), jako v maketě ----
def hsl(h, s, l):
    s/=100.0; l/=100.0
    c=(1-abs(2*l-1))*s; x=c*(1-abs((h/60.0)%2-1)); m=l-c/2
    if   h<60:  r,g,b=c,x,0
    elif h<120: r,g,b=x,c,0
    elif h<180: r,g,b=0,c,x
    elif h<240: r,g,b=0,x,c
    elif h<300: r,g,b=x,0,c
    else:       r,g,b=c,0,x
    return (int((r+m)*255), int((g+m)*255), int((b+m)*255))

def icon_colors():
    base=random.random()*360; sat=48+random.random()*42
    def c(dh,l,s): return hsl(((base+dh)%360+360)%360, s, l)
    c1=c(0,38+random.random()*34,sat)
    if random.random()<0.5: dh2=(1 if random.random()<0.5 else -1)*(20+random.random()*50)
    else: dh2=(180 if random.random()<0.5 else 120)+(random.random()-0.5)*30
    c2=c(dh2,46+random.random()*28,sat) if random.random()<0.7 else None
    c3=c((random.random()-0.5)*160,60+random.random()*22,40+random.random()*40) if random.random()<0.4 else None
    return c1,c2,c3

def canon(mode,x,y,S):
    if mode==0: return (min(x,S-1-x),y)
    if mode==1: return (x,min(y,S-1-y))
    if mode==2: return (min(x,S-1-x),min(y,S-1-y))
    if mode==3: a,b=min(x,y),max(x,y); return (a,b)
    return (x,y)

# ---- model SÁM kreslí ikonu: mřížka 7×7, raw /completion, few-shot (promíchaný) ----
_HEAD=("Tiny 7x7 pixel icons. '#'=filled, '.'=empty. 7 lines of 7 chars. "
       "Each icon is different. Patterns may be asymmetric.\n\n")
_EXAMPLES=[
"#.#.#.#\n.#.#.#.\n#.#.#.#\n.#.#.#.\n#.#.#.#\n.#.#.#.\n#.#.#.#",
"##...##\n##...##\n..#.#..\n...#...\n..#.#..\n##...##\n##...##",
"#.....#\n.#####.\n.#...#.\n.#.#.#.\n.#...#.\n.#####.\n#.....#",
"###.###\n#.....#\n#.###.#\n...#...\n#.###.#\n#.....#\n###.###",
"..#.#..\n.#####.\n##.#.##\n#.#.#.#\n##.#.##\n.#####.\n..#.#..",
".##.##.\n#######\n#.....#\n#.###.#\n#.....#\n#######\n.##.##.",
"#..#..#\n.#.#.#.\n..###..\n#######\n..###..\n.#.#.#.\n#..#..#",
"###.###\n###.###\n.......\n#######\n.......\n###.###\n###.###",
"#.###.#\n..#.#..\n#.#.#.#\n.#####.\n#.#.#.#\n..#.#..\n#.###.#",
".#.#.#.\n#.....#\n.#####.\n#.#.#.#\n.#####.\n#.....#\n.#.#.#.",
"##.#.##\n#.#.#.#\n#.###.#\n#..#..#\n#.###.#\n#.#.#.#\n##.#.##",
"#..#..#\n.#.#.#.\n#.....#\n#.###.#\n#.....#\n.#.#.#.\n#..#..#",
"...#...\n.#.#.#.\n#.#.#.#\n#######\n#.#.#.#\n.#.#.#.\n...#...",
".#####.\n#.....#\n#.###.#\n#.#.#.#\n#.###.#\n#.....#\n.#####.",
"#......\n##.....\n###....\n####...\n#####..\n######.\n#######",
"#######\n......#\n....###\n..##.#.\n###....\n#......\n#######",
"..####.\n.#...#.\n#....#.\n#...##.\n#..#...\n.##....\n#......",
"#.#.#..\n.#.#.#.\n#.#.#.#\n.#.#.#.\n..#.#.#\n...#.#.\n....#.#",
"####...\n#...#..\n#..#.#.\n#.#..##\n##....#\n#.....#\n#######",
".#....#\n.##..#.\n.#.##..\n.#..#..\n.#.#...\n.##....\n.#.....",
"###..##\n#.#..#.\n#.#.##.\n#..##..\n.##.#..\n#..#.##\n##...#.",
"#......\n#.#....\n#.##...\n#.#.#..\n#..#.#.\n#...#.#\n#....##",
]
def _rand_grid():
    g=[[0]*GRID for _ in range(GRID)]
    for y in range(GRID):
        for x in range(GRID):
            if random.random()<0.42: g[y][x]=1
    return g
def build_prompt():                        # tohle doslova jde do modelu (raw /completion)
    exs=random.sample(_EXAMPLES,4)         # 4 náhodné příklady, promíchané
    return _HEAD+"".join("Icon:\n"+e+"\n\n" for e in exs)+"Icon:\n"

def _gen_once():
    # NOVÝ MOTOR: dotrénovaná Gemma nakreslí 6×6 kvadrant; vezmeme levý horní 4×4 roh
    # a zrcadlíme do 7×7 (4-násobná symetrie). Zbytek (barva, rodokmen, kreslení) beze změny.
    prompt=("You paint one mosaic tile. Fresh area, no neighbors. Choose 2 harmonious Pantone "
            "colors that fit the neighbors, then paint a 6x6 quadrant. Reply: line 'colors: <names>' "
            "then 6 lines of 6 chars ('.'=empty, 1-2=color).")
    try:
        body=json.dumps({"messages":[{"role":"user","content":prompt}],"temperature":0.9,
            "top_p":0.95,"max_tokens":90,"cache_prompt":False}).encode()
        req=urllib.request.Request(CHAT_URL,data=body,headers={"Content-Type":"application/json"})
        with urllib.request.urlopen(req,timeout=25) as r:
            txt=json.loads(r.read().decode())["choices"][0]["message"]["content"]
    except Exception as exc:
        print("Chyba modelu:",exc,file=sys.stderr)
        return None
    qrows=[]
    for ln in txt.splitlines():
        s=ln.strip()
        if len(s)>=3 and all(c in '.0123456789' for c in s):
            qrows.append((s+'......')[:6])
    if len(qrows)<4: return None
    g=[[0]*GRID for _ in range(GRID)]
    for y in range(4):                     # levý horní 4×4 roh -> zrcadlo do 7×7
        for x in range(4):
            if qrows[y][x].isdigit() and int(qrows[y][x])>=1:
                for sy in (y,GRID-1-y):
                    for sx in (x,GRID-1-x): g[sy][sx]=1
    if sum(sum(r) for r in g)<4: return None
    return g
def _bits(g):                                # vzor -> bitová maska (49 bitů) pro rychlé porovnání
    v=0
    for r in g:
        for c in r: v=(v<<1)|(1 if c else 0)
    return v
def _dist(a,b): return bin(a^b).count("1")   # Hammingova vzdálenost = počet odlišných políček
MIN_DIST=6                                    # min. odlišnost od VŠECH dřívějších vzorů (0=shodné; max 49)
GRIDS_MAX=1300                               # pamatuj ~celou vrstvu zpět (kontrola proti opakování)

def _mindist(cf, hist): return min((_dist(cf,h) for h in hist), default=99)

_tmeta={"src":"r","tries":0,"dist":0}        # rodokmen posledního vzoru (odkud, kolik pokusů, unikátnost)
def model_grid():
    hist=st["grids"]
    best=None; best_d=-1; src="r"; tries=0
    if USE_MODEL:
        for _ in range(3):                   # kousky z modelu: max 3 pokusy (šetří čas i teplo)
            tries+=1
            cand=_gen_once()
            if cand is None: continue
            cf=_bits(cand); d=_mindist(cf,hist)
            if d>best_d: best_d=d; best=cand; src="m"
            if d>=MIN_DIST: break
    if best is None or best_d<MIN_DIST:       # model se opakuje -> doplň z náhodných (víc variety)
        for _ in range(20):
            cand=_rand_grid(); cf=_bits(cand); d=_mindist(cf,hist)
            if d>best_d: best_d=d; best=cand; src="r"
            if d>=MIN_DIST: break
    if best is None: best=_rand_grid(); src="r"
    _tmeta.update(src=src,tries=tries,dist=max(0,min(49,best_d)))
    st["grids"].append(_bits(best))
    if len(st["grids"])>GRIDS_MAX: del st["grids"][0]
    return best

def shade(rgb,f):
    return tuple(max(0,min(255,int(c*f))) for c in rgb)

# ---- model vybírá barvu dlaždice (z kultivované palety, anti-repeat) ----
_col_hist=[]
_last_color={"name":None,"hue":None}          # jméno + odstín poslední barvy (pro rodokmen a sousedy)
def color_prompt():                        # tohle jde do modelu pro výběr barvy (chat)
    names=list(COLORS)
    av=", ".join(_col_hist[-8:]) if _col_hist else "none"
    ex=", ".join(random.sample(names,6))
    return ("Example colors: %s.\nPick ONE DIFFERENT color from this list: %s.\n"
            "Do NOT pick (recent): %s. Answer with ONE word only:")%(ex,", ".join(names),av)
def pick_color():
    names=list(COLORS)
    r=None
    if USE_MODEL:
        try:
            body=json.dumps({"messages":[{"role":"user","content":color_prompt()}],"temperature":1.5,
                "top_p":0.98,"max_tokens":8,"cache_prompt":False}).encode()
            req=urllib.request.Request(CHAT_URL,data=body,headers={"Content-Type":"application/json"})
            with urllib.request.urlopen(req,timeout=20) as rr:
                t=json.loads(rr.read().decode())["choices"][0]["message"]["content"].lower()
            hit=[o for o in names if o in t]; r=hit[0] if hit else None
        except Exception as exc:
            print("Chyba modelu:",exc,file=sys.stderr)
            r=None
    if r is None or r in _col_hist[-8:]:
        cand=[o for o in names if o not in _col_hist[-8:]]
        r=random.choice(cand if cand else names)
    _col_hist.append(r)
    if len(_col_hist)>16: del _col_hist[0]
    _last_color["name"]=r
    return COLORS[r]

def _neighbor_hues(col,row):                   # odstíny už hotových sousedů v TÉŽE vrstvě
    out=[]
    cell=(row+1)*PCOLS+(col+1)
    for nc in (cell-1, cell-PCOLS, cell-PCOLS-1, cell-PCOLS+1):   # vlevo, nahoře, dvě horní diagonály
        rec=tiles.get(str(nc))
        if rec and rec.get("layer")==st["layer"] and rec.get("hue") is not None:
            out.append(rec["hue"])
    return out
def _cmean(hs):                                # kruhový průměr odstínů
    x=sum(math.cos(math.radians(h)) for h in hs); y=sum(math.sin(math.radians(h)) for h in hs)
    return math.degrees(math.atan2(y,x))%360
def pick_color_neighbors(col,row):             # barva laděná k sousedům (Pantone) + drift + fresh jumpy
    if PT is None:
        return pick_color()                    # pojistka: když Pantone chybí, starý výběr
    hs=_neighbor_hues(col,row)
    if hs and random.random()>0.05:
        h0=(_cmean(hs)+random.uniform(-14,14))%360   # navázání na sousedy + malý drift
    else:
        h0=random.uniform(0,360)                     # start vrstvy / nová barevná oblast
    sel,_base=PT.pick(h0,1)
    name,rgb,hue=sel[0]
    _last_color["name"]=name; _last_color["hue"]=round(hue,1)
    _col_hist.append(name)
    if len(_col_hist)>16: del _col_hist[0]
    return tuple(int(c) for c in rgb)

def generate_tile(col,row):                    # DRAHÉ (model): vzor + barva (dle sousedů) + rodokmen
    g=model_grid(); c1=pick_color_neighbors(col,row)
    meta={"g":_bits(g),"s":_tmeta["src"],"a":_tmeta["tries"],"d":_tmeta["dist"],
          "c":_last_color["name"],"h":"#%02x%02x%02x"%tuple(c1),"hue":_last_color.get("hue")}
    return g,c1,meta

def render_tile(col,row,g,c1,v,offx,offy):     # LEVNÉ: jen vykreslení do plátna, žádný model
    bx=col*TILE+offx; by=row*TILE+offy
    fg=shade(c1,1.14); bg=shade(c1,0.5); alpha=0.52+v*0.38
    for ty in range(TILE):
        gr=g[ty*GRID//TILE]
        for tx in range(TILE):
            put(bx+tx, by+ty, fg if gr[tx*GRID//TILE] else bg, alpha)

def write_png(path, w, h, buf):
    def chunk(typ,data):
        return struct.pack(">I",len(data))+typ+data+struct.pack(">I",zlib.crc32(typ+data)&0xffffffff)
    raw=bytearray(); stride=w*3
    for y in range(h):
        raw.append(0); raw+=buf[y*stride:(y+1)*stride]
    comp=zlib.compress(bytes(raw),6)
    tmp=path+".tmp"
    with open(tmp,"wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(chunk(b"IHDR",struct.pack(">IIBBBBB",w,h,8,2,0,0,0)))
        f.write(chunk(b"IDAT",comp)); f.write(chunk(b"IEND",b""))
    os.replace(tmp,path)   # atomický zápis

def downscale(w,h,buf,tw):
    th=round(tw*h/w); out=bytearray(tw*th*3)
    for ty in range(th):
        sy=ty*h//th
        for tx in range(tw):
            sx=tx*w//tw; s=(sy*w+sx)*3; d=(ty*tw+tx)*3
            out[d:d+3]=buf[s:s+3]
    return tw,th,out

# ---- Shelly ----
def read_shelly():                         # REÁLNÉ měření: (příkon W, celková energie Wh z HW počítadla)
    if not USE_SHELLY or not SHELLY_URL:
        return None, None
    try:
        with urllib.request.urlopen(SHELLY_URL,timeout=4) as r:
            d=json.loads(r.read().decode())
        p=float(d.get("apower"))
        if not math.isfinite(p): raise ValueError("Neplatný příkon")
        e=d.get("aenergy",{}).get("total")
        return p, (float(e) if e is not None else None)
    except Exception as exc:
        print("Chyba měření nebo modelu:",exc,file=sys.stderr)
        return None, None
st={"idx":0,"layer":1,"offx":0,"offy":0,"icons":0,"wh":0.0,"snap_day":"","grids":[],"e0":None}
tiles={}                                       # rodokmeny: klíč = buňka (str), hodnota = záznam dlaždice
def save_state():
    # Jeden soubor obsahuje obraz, počítadla i rodokmeny.
    with open(FB_RAW+".tmp","wb") as raw:
        with gzip.GzipFile(fileobj=raw,mode="wb",compresslevel=3) as f:
            f.write(fb)
            f.write(json.dumps([st,tiles],separators=(",",":")).encode())
        raw.flush()
        os.fsync(raw.fileno())
    os.replace(FB_RAW+".tmp",FB_RAW)
    with open(STATE+".tmp","w") as f: json.dump(st,f)
    os.replace(STATE+".tmp",STATE)

def load_state():
    if not os.path.exists(FB_RAW) and not os.path.exists(STATE):
        return False
    with gzip.open(FB_RAW,"rb") as f:
        data=f.read(len(fb))
        metadata=f.read()
    if len(data)!=len(fb):
        raise ValueError("Neúplné plátno")
    if metadata:
        state,records=json.loads(metadata)
        tiles.update(records)
    else:
        with open(STATE) as f: state=json.load(f)
        load_tiles()
    if "last_wh" not in state and state.get("e0") is not None:
        state["last_wh"]=state["e0"]+state["wh"]-state.get("wh_base",0)
    for record in tiles.values():
        record.setdefault("layer",state["layer"])
    st.update(state)
    fb[:]=data
    return True

def meter(total):
    if total is None or not math.isfinite(total) or total<0:
        return
    previous=st.get("last_wh")
    if previous is not None and total>=previous:
        st["wh"]+=total-previous
    st["last_wh"]=total

def finish_layer():
    name="vrstva-%06d"%st["layer"]
    path=os.path.join(GAL,name)
    with open(path+".json.tmp","w") as f:
        json.dump({"layer":st["layer"],"tiles":{k:r for k,r in tiles.items() if r["layer"]==st["layer"]},"icons":st["icons"],
                   "offset":[st["offx"],st["offy"]]},f)
    os.replace(path+".json.tmp",path+".json")
    write_png(path+".png",W,H,fb)
    update_gallery_json()
    st["idx"]=0
    st["layer"]+=1
    st["offx"]=round((random.random()-0.5)*TILE)
    st["offy"]=round((random.random()-0.5)*TILE)
    save_state()

def tile_timestamp():
    # On a machine without an RTC the boot clock can still show yesterday.
    if os.environ.get("GALERIE_REQUIRE_SYNC") == "1" and not os.path.exists("/run/systemd/timesync/synchronized"):
        return None
    return int(time.time())

def record_tile(cell,bx,by,m,p,v):             # ulož rodokmen právě vykreslené dlaždice
    tiles[str(cell)]={"layer":st["layer"],"k":str(cell),"n":st["icons"],"t":tile_timestamp(),
        "x":bx,"y":by,"g":m["g"],"s":m["s"],"a":m["a"],"d":m["d"],
        "c":m["c"],"h":m["h"],"hue":m.get("hue"),"w":(round(p,1) if p is not None else None),"v":round(v,2)}
def write_tiles():                             # veřejný soubor pro viewer (bez tajností)
    data={"tile":TILE,"w":W,"h":H,"items":list(tiles.values())}
    with open(TILESJSON+".tmp","w") as f: json.dump(data,f,separators=(",",":"))
    os.replace(TILESJSON+".tmp",TILESJSON)
def load_tiles():
    try:
        with open(TILESJSON) as f: d=json.load(f)
        for it in d.get("items",[]):
            if "k" in it: tiles[it["k"]]=it
    except FileNotFoundError:
        pass

def read_cpu_temp():
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            return round(int(f.read().strip())/1000.0, 1)
    except Exception as exc:
        print("Chyba měření nebo modelu:",exc,file=sys.stderr)
        return None

def write_status(extra, simulated=False):
    s={"simulated":simulated,"extra_w":None if extra is None else round(extra,1),"wh":round(st["wh"],3),
       "czk":round(st["wh"]/1000*TARIFF,5),"icons":st["icons"],
       "run_min":int(st.get("runtime",0)//60),"layer":st["layer"],"cpu_c":read_cpu_temp(),"ts":int(time.time())}
    s["energy_since"]=st.get("energy_since")
    s["tariff_czk_kwh"]=TARIFF
    if "runtime" in st:
        s["recorded_min"]=int((st["runtime"]+st.get("history_seconds",0))//60)
        s["timed_from"]=st.get("timed_from")
    with open(os.path.join(OUT,"status.json")+".tmp","w") as f: json.dump(s,f)
    os.replace(os.path.join(OUT,"status.json")+".tmp",os.path.join(OUT,"status.json"))

def update_gallery_json():
    files=sorted([f for f in os.listdir(GAL) if f.endswith(".png")],reverse=True)
    arr=[{"day":("Vrstva "+str(int(f[7:-4])) if f.startswith("vrstva-") else f[6:-4]),"file":"galerie/"+f} for f in files]
    with open(GALJSON+".tmp","w") as f: json.dump(arr,f)
    os.replace(GALJSON+".tmp",GALJSON)

def snapshot():
    tw,th,buf=downscale(W,H,fb,640)
    day=datetime.date.today().isoformat()
    write_png(os.path.join(GAL,"otisk-%s.png"%day),tw,th,buf)
    update_gallery_json()

# ---- simulace příkonu (když Shelly nedosáhneme) ----
_sim={"phase":random.random()*6.28,"pw":0.4}
def sim_value():
    _sim["phase"]+=0.02; day=0.45+0.28*math.sin(_sim["phase"])
    if random.random()<0.06: _sim["pw"]=random.random()
    else: _sim["pw"]+=(day-_sim["pw"])*0.08+(random.random()-0.5)*0.06
    _sim["pw"]=max(0.05,min(1,_sim["pw"])); return _sim["pw"]

def power_to_v(p):
    if p is None: return sim_value()
    return max(0.0,min(1.0,(p-10.0)/20.0))   # 10 W -> 0, 30 W -> 1 (laditelné)

def draw_next(simulate):
    """Use the same visible cells, offsets and provenance in demo and live mode."""
    while True:
        if st["idx"]>=PTOTAL:
            finish_layer()
        cell=st["idx"]
        col=cell%PCOLS-1; row=cell//PCOLS-1          # rozšířená mřížka vč. prstence za okrajem
        bx=col*TILE+st["offx"]; by=row*TILE+st["offy"]
        if bx>=W or bx+TILE<=0 or by>=H or by+TILE<=0:  # úplně mimo plátno -> přeskoč, žádný model
            st["idx"]+=1; continue
        g,c1,tmeta=generate_tile(col,row)             # vygeneruj JEDNU dlaždici (+ rodokmen) -> hned se zobrazí
        st["idx"]+=1
        p,etot=read_shelly()                          # REÁLNÉ měření: příkon (W) + HW počítadlo (Wh)
        if p is not None:
            st["last_power"]=p
        v=sim_value() if simulate else power_to_v(st.get("last_power",20.0))
        render_tile(col, row, g, c1, v, st["offx"], st["offy"])
        st["icons"]+=1
        record_tile(cell, bx, by, tmeta, p, v)        # zapiš rodokmen dlaždice (kdy/jak/proč)
        return p,etot

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--demo",type=int,default=0,help="počet rychlých iterací a konec (test)")
    ap.add_argument("--sim",action="store_true",help="nečíst Shelly, jen simulace")
    ap.add_argument("--interval",type=float,default=60.0,help="sekund mezi přidáním kousku na web (naživo 60)")
    ap.add_argument("--batch",type=int,default=5,help="zachováno pro kompatibilitu, bez účinku")
    ap.add_argument("--no-model",action="store_true",help="nepoužít model, kreslit náhodně z téže sady")
    a=ap.parse_args()
    global USE_SHELLY, USE_MODEL
    if a.no_model: USE_MODEL=False
    os.makedirs(GAL,exist_ok=True)
    load_state()
    if a.demo:
        USE_SHELLY=False; USE_MODEL=False   # demo: rychlé, bez sítě i bez modelu
        for _ in range(a.demo): draw_next(True)
        write_png(os.path.join(OUT,"current.png"),W,H,fb); write_tiles(); write_status(None, True); save_state()
        if not os.listdir(GAL): snapshot()
        update_gallery_json()
        print("demo hotovo: icons=%d layer=%d -> %s"%(st["icons"],st["layer"],OUT)); return
    if a.sim: USE_SHELLY=False
    update_gallery_json()
    if a.interval<=0: ap.error("Interval musí být kladný")
    started=time.monotonic()
    elapsed=st.get("runtime",0)
    while True:
        deadline=time.monotonic()+a.interval
        p,etot=draw_next(a.sim)
        meter(etot)
        st["runtime"]=elapsed+time.monotonic()-started
        save_state()
        write_png(os.path.join(OUT,"current.png"),W,H,fb)
        write_tiles(); write_status(p, a.sim)
        today=datetime.date.today().isoformat()
        if tile_timestamp() is not None and datetime.datetime.now().hour>=SNAP_HOUR and st["snap_day"]!=today:
            snapshot(); st["snap_day"]=today; save_state()
        time.sleep(max(0,deadline-time.monotonic()))

if __name__=="__main__":
    main()
