#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GALUMIMA - minimální generátor ("na dřeň").
Model nakreslí 6x6 kvadrant -> kód vezme 4x4 roh a zrcadlí 4x do 7x7 dlaždice.
Černobíle (vyplněno=černá, prázdno=bílá), plné krytí. Žádné barvy/Shelly/průhlednost.
Když model nedá platný vzor, slot se PŘESKOČÍ (nikdy se nekreslí náhodně).
"""
import os, sys, json, time, random, struct, zlib, gzip, urllib.request, argparse

# ---- geometrie (stejná jako dřív) ----
W, H = 1920, 1080
TILE = 42
GRID = 7
CELL = TILE // GRID                      # 6 px na buňku
COLS, ROWS = W // TILE, H // TILE         # 45 x 25
PCOLS, PROWS = COLS + 3, ROWS + 3         # prstenec přes okraj
PTOTAL = PCOLS * PROWS
BLACK = (0, 0, 0)
WHITE = (255, 255, 255)

OUT = os.environ.get("GALERIE_OUT") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
CURRENT = os.path.join(OUT, "current.png")
STATUS  = os.path.join(OUT, "status.json")
STATE   = os.path.join(OUT, "state.json")
FB_RAW  = os.path.join(OUT, "canvas.raw.gz")

LLAMA_HOST = os.environ.get("LLAMA_HOST", "127.0.0.1:8090")
CHAT_URL   = "http://%s/v1/chat/completions" % LLAMA_HOST

# ---- framebuffer (bílé plátno) ----
fb = bytearray(WHITE * (W * H))
st = {"idx": 0, "layer": 1, "offx": 0, "offy": 0, "icons": 0}
_hist = []                                # bitové masky posledních vzorů (anti-opakování)
MIN_DIST = 6
HIST_MAX = 1300

# ---- PNG zapisovač (osvědčený, verbatim) ----
def write_png(path, w, h, buf):
    def chunk(typ, data):
        return struct.pack(">I", len(data)) + typ + data + struct.pack(">I", zlib.crc32(typ + data) & 0xffffffff)
    raw = bytearray(); stride = w * 3
    for y in range(h):
        raw.append(0); raw += buf[y * stride:(y + 1) * stride]
    comp = zlib.compress(bytes(raw), 6)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)))
        f.write(chunk(b"IDAT", comp)); f.write(chunk(b"IEND", b""))
    os.replace(tmp, path)

# ---- model: nakreslí kvadrant, vrátí 7x7 mřížku (vyplněno/prázdno) nebo None ----
def _gen_once():
    prompt = ("You paint one mosaic tile. Fresh area, no neighbors. Choose 2 harmonious Pantone "
              "colors that fit the neighbors, then paint a 6x6 quadrant. Reply: line 'colors: <names>' "
              "then 6 lines of 6 chars ('.'=empty, 1-2=color).")
    try:
        body = json.dumps({"messages": [{"role": "user", "content": prompt}], "temperature": 0.9,
                           "top_p": 0.95, "max_tokens": 90, "cache_prompt": True}).encode()
        req = urllib.request.Request(CHAT_URL, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=25) as r:
            txt = json.loads(r.read().decode())["choices"][0]["message"]["content"]
    except Exception as exc:
        print("Chyba modelu:", exc, file=sys.stderr)
        return None
    qrows = []
    for ln in txt.splitlines():
        s = ln.strip()
        if len(s) >= 3 and all(c in '.0123456789' for c in s):
            qrows.append((s + '......')[:6])
    if len(qrows) < 4:
        return None
    g = [[0] * GRID for _ in range(GRID)]
    for y in range(4):                     # levý horní 4x4 roh -> zrcadlo do 7x7
        for x in range(4):
            if qrows[y][x].isdigit() and int(qrows[y][x]) >= 1:
                for sy in (y, GRID - 1 - y):
                    for sx in (x, GRID - 1 - x):
                        g[sy][sx] = 1
    if sum(sum(r) for r in g) < 4:
        return None
    return g

def _bits(g):
    v = 0
    for r in g:
        for c in r:
            v = (v << 1) | (1 if c else 0)
    return v

def _dist(a, b):
    return bin(a ^ b).count("1")

def model_grid():
    """3 pokusy modelu, vyber nejodlišnější. ŽÁDNÝ náhodný doplněk -> None když model nedá nic."""
    best = None; best_d = -1
    for _ in range(3):
        cand = _gen_once()
        if cand is None:
            continue
        d = min((_dist(_bits(cand), h) for h in _hist), default=99)
        if d > best_d:
            best_d = d; best = cand
        if d >= MIN_DIST:
            break
    if best is None:
        return None
    _hist.append(_bits(best))
    if len(_hist) > HIST_MAX:
        del _hist[0]
    return best

# ---- vykreslení dlaždice (černá/bílá, plné krytí) ----
def render_tile(col, row, g, offx, offy):
    bx = col * TILE + offx; by = row * TILE + offy
    for cy in range(GRID):
        for cx in range(GRID):
            color = BLACK if g[cy][cx] else WHITE
            for py in range(cy * CELL, (cy + 1) * CELL):
                y = by + py
                if y < 0 or y >= H:
                    continue
                base = (y * W) * 3
                for px in range(cx * CELL, (cx + 1) * CELL):
                    x = bx + px
                    if x < 0 or x >= W:
                        continue
                    i = base + x * 3
                    fb[i] = color[0]; fb[i + 1] = color[1]; fb[i + 2] = color[2]

# ---- stav + výstupy ----
def save_state():
    with open(STATE + ".tmp", "w") as f:
        json.dump(st, f)
    os.replace(STATE + ".tmp", STATE)

def load_state():
    global fb
    try:
        with open(STATE) as f:
            st.update(json.load(f))
    except Exception:
        pass
    try:
        with gzip.open(FB_RAW, "rb") as f:
            data = f.read(len(fb))            # jen framebuffer (starý formát má za ním ještě pár kB navíc)
        if len(data) == len(fb):
            fb = bytearray(data)
    except Exception:
        pass

def save_fb():
    with gzip.open(FB_RAW + ".tmp", "wb", compresslevel=4) as f:
        f.write(bytes(fb))
    os.replace(FB_RAW + ".tmp", FB_RAW)

def write_status():
    s = {"ts": int(time.time()), "icons": st["icons"], "layer": st["layer"]}
    with open(STATUS + ".tmp", "w") as f:
        json.dump(s, f)
    os.replace(STATUS + ".tmp", STATUS)

def finish_layer():
    st["idx"] = 0
    st["layer"] += 1
    st["offx"] = round((random.random() - 0.5) * TILE)
    st["offy"] = round((random.random() - 0.5) * TILE)

def draw_next(fake=False):
    """Nakreslí jednu VIDITELNOU dlaždici. Vrátí True když se kreslilo, False když model nedostupný."""
    while True:
        if st["idx"] >= PTOTAL:
            finish_layer()
        cell = st["idx"]
        col = cell % PCOLS - 1
        row = cell // PCOLS - 1
        bx = col * TILE + st["offx"]; by = row * TILE + st["offy"]
        if bx >= W or bx + TILE <= 0 or by >= H or by + TILE <= 0:
            st["idx"] += 1
            continue
        if fake:
            g = [[1 if (x + y) % 2 == 0 or x == 0 or y == 0 else 0 for x in range(GRID)] for y in range(GRID)]
        else:
            g = model_grid()
        if g is None:
            return False                   # model dole -> idx se NEposune, zkusíme příště
        render_tile(col, row, g, st["offx"], st["offy"])
        st["idx"] += 1
        st["icons"] += 1
        return True

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--interval", type=float, default=60.0)
    ap.add_argument("--selftest", type=int, default=0, help="nakresli N dlaždic z falešného vzoru (bez modelu) a skonči")
    a = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    load_state()
    if a.selftest:
        for _ in range(a.selftest):
            draw_next(fake=True)
        write_png(CURRENT, W, H, fb); write_status(); save_state(); save_fb()
        print("selftest OK: icons=%d layer=%d -> %s" % (st["icons"], st["layer"], CURRENT))
        return
    while True:
        deadline = time.monotonic() + a.interval
        drew = draw_next()
        if drew:
            write_png(CURRENT, W, H, fb)
            write_status(); save_state(); save_fb()
        time.sleep(max(0, deadline - time.monotonic()))

if __name__ == "__main__":
    main()
