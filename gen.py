#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GALUMIMA - čisté generování kostiček ("na dřeň" jen GENEROVÁNÍ).
Model nakreslí 6x6 kvadrant -> kód vezme celý 6x6 roh a zrcadlí 4x do 11x11 dlaždice.
Černobíle (vyplněno=černá, prázdno=bílá), plné krytí. Žádné barvy/Shelly/průhlednost.
Když model nedá platný vzor, slot se PŘESKOČÍ (nikdy se nekreslí náhodně).
Časová/archivní data zůstávají: rodokmen s časem, archiv vrstvy, denní otisk, gallery.json.
"""
import os, sys, json, time, math, random, struct, zlib, gzip, urllib.request, argparse, datetime

# ---- geometrie (stejná jako dřív) ----
W, H = 1920, 1080
TILE = 66
GRID = 11
CELL = TILE // GRID                       # 6 px na buňku
COLS, ROWS = W // TILE, H // TILE          # 29 x 16
PCOLS, PROWS = COLS + 3, ROWS + 3          # prstenec přes okraj
PTOTAL = PCOLS * PROWS
SNAP_HOUR = 22
TARIFF = 6.0                               # Kč/kWh (jen pro report)
SHELLY_URL = os.environ.get("SHELLY_URL")  # měření příkonu pro report (vzhled kostiček neovlivní)
BLACK = (0, 0, 0)
WHITE = (255, 255, 255)

OUT = os.environ.get("GALERIE_OUT") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
GAL = os.path.join(OUT, "galerie")
CURRENT = os.path.join(OUT, "current.png")
STATUS  = os.path.join(OUT, "status.json")
STATE   = os.path.join(OUT, "state.json")
FB_RAW  = os.path.join(OUT, "canvas.raw.gz")
TILESJSON = os.path.join(OUT, "tiles.json")
GALJSON   = os.path.join(OUT, "gallery.json")

LLAMA_HOST = os.environ.get("LLAMA_HOST", "127.0.0.1:8090")
CHAT_URL   = "http://%s/v1/chat/completions" % LLAMA_HOST

# ---- framebuffer (bílé plátno) ----
fb = bytearray(WHITE * (W * H))
st = {"idx": 0, "layer": 1, "offx": 0, "offy": 0, "icons": 0, "snap_day": "",
      "wh": 0.0, "last_wh": None, "runtime": 0.0}
tiles = {}                                # rodokmeny dlaždic (čas, pozice, vzor)
_hist = []
MIN_DIST = 10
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

def downscale(w, h, buf, tw):
    th = round(tw * h / w); out = bytearray(tw * th * 3)
    for ty in range(th):
        sy = ty * h // th
        for tx in range(tw):
            sx = tx * w // tw; s = (sy * w + sx) * 3; d = (ty * tw + tx) * 3
            out[d:d + 3] = buf[s:s + 3]
    return tw, th, out

# ---- model: nakreslí kvadrant, vrátí 11x11 mřížku nebo None ----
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
    if len(qrows) < 6:
        return None
    g = [[0] * GRID for _ in range(GRID)]
    for y in range(6):                     # levý horní 6x6 roh -> zrcadlo do 11x11
        for x in range(6):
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

# ---- čas, rodokmen, stav, archivy ----
def tile_timestamp():
    if os.environ.get("GALERIE_REQUIRE_SYNC") == "1" and not os.path.exists("/run/systemd/timesync/synchronized"):
        return None
    return int(time.time())

def record_tile(cell, bx, by, g):
    tiles[str(cell)] = {"layer": st["layer"], "k": str(cell), "n": st["icons"], "t": tile_timestamp(),
                        "x": bx, "y": by, "g": _bits(g), "s": "m", "c": "black", "h": "#000000"}

def write_tiles():
    data = {"tile": TILE, "w": W, "h": H, "items": list(tiles.values())}
    with open(TILESJSON + ".tmp", "w") as f:
        json.dump(data, f, separators=(",", ":"))
    os.replace(TILESJSON + ".tmp", TILESJSON)

def load_tiles():
    try:
        with open(TILESJSON) as f:
            for it in json.load(f).get("items", []):
                if "k" in it:
                    tiles[it["k"]] = it
    except Exception:
        pass

def update_gallery_json():
    files = sorted([f for f in os.listdir(GAL) if f.endswith(".png")], reverse=True)
    arr = [{"day": ("Vrstva " + str(int(f[7:-4])) if f.startswith("vrstva-") else f[6:-4]),
            "file": "galerie/" + f} for f in files]
    with open(GALJSON + ".tmp", "w") as f:
        json.dump(arr, f)
    os.replace(GALJSON + ".tmp", GALJSON)

def snapshot():                            # denní otisk (zmenšený), 1x/den
    tw, th, buf = downscale(W, H, fb, 640)
    day = datetime.date.today().isoformat()
    write_png(os.path.join(GAL, "otisk-%s.png" % day), tw, th, buf)
    update_gallery_json()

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
            data = f.read(len(fb))          # jen framebuffer (starý formát má za ním ještě pár kB navíc)
        if len(data) == len(fb):
            fb = bytearray(data)
    except Exception:
        pass

def save_fb():
    with gzip.open(FB_RAW + ".tmp", "wb", compresslevel=4) as f:
        f.write(bytes(fb))
    os.replace(FB_RAW + ".tmp", FB_RAW)

def read_cpu_temp():
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            return round(int(f.read().strip()) / 1000.0, 1)
    except Exception:
        return None

def read_shelly():                         # (příkon W, celková energie Wh z HW počítadla) - jen pro report
    if not SHELLY_URL:
        return None, None
    try:
        with urllib.request.urlopen(SHELLY_URL, timeout=4) as r:
            d = json.loads(r.read().decode())
        p = float(d.get("apower"))
        if not math.isfinite(p):
            raise ValueError("neplatny prikon")
        e = d.get("aenergy", {}).get("total")
        return p, (float(e) if e is not None else None)
    except Exception as exc:
        print("Shelly nedostupne:", exc, file=sys.stderr)
        return None, None

def meter(total):                          # přičti přírůstek energie z HW počítadla
    if total is None or not math.isfinite(total) or total < 0:
        return
    prev = st.get("last_wh")
    if prev is not None and total >= prev:
        st["wh"] += total - prev
    st["last_wh"] = total

def write_status(extra):
    s = {"ts": int(time.time()), "icons": st["icons"], "layer": st["layer"], "cpu_c": read_cpu_temp(),
         "simulated": not SHELLY_URL,
         "extra_w": (None if extra is None else round(extra, 1)),
         "wh": round(st.get("wh", 0.0), 3),
         "czk": round(st.get("wh", 0.0) / 1000 * TARIFF, 5),
         "recorded_min": int(st.get("runtime", 0.0) // 60),
         "tariff_czk_kwh": TARIFF}
    with open(STATUS + ".tmp", "w") as f:
        json.dump(s, f)
    os.replace(STATUS + ".tmp", STATUS)

def finish_layer():                        # archiv dokončené vrstvy -> pak posun na další
    write_png(os.path.join(GAL, "vrstva-%06d.png" % st["layer"]), W, H, fb)
    update_gallery_json()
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
        record_tile(cell, bx, by, g)
        return True

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--interval", type=float, default=60.0)
    ap.add_argument("--selftest", type=int, default=0, help="nakresli N dlaždic z falešného vzoru (bez modelu) a skonči")
    a = ap.parse_args()
    os.makedirs(GAL, exist_ok=True)
    load_state(); load_tiles()
    if a.selftest:
        for _ in range(a.selftest):
            draw_next(fake=True)
        write_png(CURRENT, W, H, fb); write_status(None); write_tiles(); save_state(); save_fb()
        print("selftest OK: icons=%d layer=%d items=%d -> %s" % (st["icons"], st["layer"], len(tiles), CURRENT))
        return
    while True:
        t0 = time.monotonic()
        deadline = t0 + a.interval
        drew = draw_next()
        p, etot = read_shelly()                # jen pro report, ne pro vzhled
        meter(etot)
        if drew:
            write_png(CURRENT, W, H, fb)
            write_tiles(); save_fb()
        write_status(p)                        # report se obnovuje i když model stojí
        save_state()
        if drew and tile_timestamp() is not None and datetime.datetime.now().hour >= SNAP_HOUR and st["snap_day"] != datetime.date.today().isoformat():
            snapshot(); st["snap_day"] = datetime.date.today().isoformat(); save_state()
        time.sleep(max(0, deadline - time.monotonic()))
        st["runtime"] = st.get("runtime", 0.0) + (time.monotonic() - t0)

if __name__ == "__main__":
    main()
