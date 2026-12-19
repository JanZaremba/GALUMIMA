#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GALUMIMA - čisté generování kostiček ("na dřeň" jen GENEROVÁNÍ).
Model nakreslí 6x6 kvadrant -> kód vezme celý 6x6 roh a zrcadlí 4x do 12x12 dlaždice.
Černobíle; krytí (alfa) dlaždice podle okamžité spotřeby ze Shelly (víc wattů = solidnější).
Když model nedá platný vzor, slot se PŘESKOČÍ (nikdy se nekreslí náhodně).
Časová/archivní data zůstávají: rodokmen s časem, archiv vrstvy, denní otisk, gallery.json.
"""
import os, sys, json, time, math, random, struct, zlib, gzip, urllib.request, argparse, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # kvůli python3 -I
from pathlib import Path
import pantone                                                   # kuratorovaná Pantone paleta (barvu volí KÓD)

# ---- geometrie (stejná jako dřív) ----
W, H = 1920, 1080
TILE = 84                                 # 2x stara dlaždice (42) -> velke navazuji na mřížku malych
GRID = 12
CELL = TILE // GRID                       # 7 px na buňku
COLS, ROWS = W // TILE, H // TILE          # 22 x 12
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

# ---- rodokmen: kterým modelem je dílek kreslen + doplnění historie ----
MODEL_TAG = "ft"           # aktuálně kreslí doladěná Gemma (gemma3-270m-ikony); "base" = základní gemma-3-270m-it
# Hranice pro doplnění gn/ml u STARÝCH dílků bez těchto polí (epoch, CET; z historie llama-serveru a velikostí mřížky):
_GRID_B1 = 1797614849      # 18.12. 18:27:29  mřížka 7×7 -> 11×11
_GRID_B2 = 1797615852      # 18.12. 18:44:12  mřížka 11×11 -> 12×12
_MODEL_CUT = 1797592528    # 18.12. 12:15:28  základní -> doladěná Gemma

# ---- framebuffer (bílé plátno) ----
fb = bytearray(WHITE * (W * H))
st = {"idx": 0, "px": 0, "py": 0, "ox": 0, "oy": 0, "layer": 1, "offx": 0, "offy": 0, "icons": 0, "snap_day": "",
      "wh": 0.0, "last_wh": None, "runtime": 0.0}
tiles = {}                                # rodokmeny dlaždic (čas, pozice, vzor)
_hist = []
_last_dist = None                         # odlišnost posledního vzoru (Hamming vs historie) -> do karty
MIN_DIST = 10
HIST_MAX = 1300

# ---- krytí (alfa) dlaždice podle okamžité spotřeby ze Shelly ----
P_IDLE = 14.0                 # W: klid (modem+Pi v klidu) -> nejsvětlejší
P_FULL = 19.0                 # W: plný výpočet (+~4 W) -> plná černá
A_MIN, A_MAX = 0.85, 1.0      # rozsah krytí barvy nad bílou (0=neviditelné; nízko=pastel). 0.85 = barva vždy sytá, watty modulují jemně

# ---- vrstvy jako koláž: od 3. vrstvy posun mřížky + plnohodnotná ikonka (průhledné Pantone pozadí) ----
LAYER_FULLICON = 3            # od této vrstvy: barevné (průhledné) pozadí dlaždice + posun vůči spodní vrstvě
A_BG = 0.22                   # krytí pozadí dlaždice (nízké = průhledné, spodní vrstva prosvítá)
OFF_MIN, OFF_MAX = TILE // 4, (TILE * 3) // 4   # rozsah posunu mřížky nové vrstvy (px), ať to NENÍ zarovnané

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

# ---- model: nakreslí kvadrant, vrátí 12x12 mřížku nebo None ----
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
    for y in range(6):                     # levý horní 6x6 roh -> zrcadlo do 12x12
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
    globals()["_last_dist"] = best_d if _hist else None   # odlišnost zvoleného vzoru -> do karty
    _hist.append(_bits(best))
    if len(_hist) > HIST_MAX:
        del _hist[0]
    return best

def power_alpha(p):
    """Spotřeba (W) -> krytí dlaždice. None = plná černá (bezpečný default)."""
    if p is None:
        return A_MAX
    f = (p - P_IDLE) / (P_FULL - P_IDLE)
    f = max(0.0, min(1.0, f))
    return A_MIN + f * (A_MAX - A_MIN)

# ---- výběr barvy dlaždice podle hotových SOUSEDŮ (čistě v kódu; model/prompt beze změny) ----
NEIGH_DRIFT = 12.0            # ± drift odstínu od sousedů (°)
FRESH_JUMP  = 0.05            # pravděpodobnost nové barevné oblasti i při sousedech
def pick_color_neighbors(bx, by):
    """Vrátí (rgb, hue, name). Odstín laděný ke spotřebovaným sousedům v téže vrstvě."""
    hs = []
    for nx, ny in ((bx - TILE, by), (bx, by - TILE), (bx - TILE, by - TILE)):
        it = tiles.get("%d,%d" % (nx, ny))
        if it and it.get("layer") == st["layer"] and it.get("hue") is not None:
            hs.append(it["hue"])
    if hs and random.random() >= FRESH_JUMP:
        cx = sum(math.cos(math.radians(h)) for h in hs)
        cy = sum(math.sin(math.radians(h)) for h in hs)
        h0 = (math.degrees(math.atan2(cy, cx)) + (random.random() - 0.5) * 2 * NEIGH_DRIFT) % 360
    else:
        h0 = random.random() * 360             # začátek vrstvy / fresh skok -> náhodná barva
    sel, _ = pantone.pick(h0, 1)
    name, rgb, hue = sel[0]
    return rgb, hue, name

def pick_bg(hue):
    """Druhá, harmonická Pantone barva k odstínu vzoru -> průhledné pozadí dlaždice."""
    sel, _ = pantone.pick(hue, 2)          # [base ~hue, harmonický partner] z kurátorované Pantone palety
    return sel[-1][1]                      # (jméno, rgb, hue) -> rgb partnera

# ---- vykreslení dlaždice na pixelové pozici (barva s krytím dle spotřeby; prázdné buňky průhledné) ----
def _blend_rect(bx, by, w, h, rgb, alpha):
    """Barevný obdélník přes plátno s krytím alpha (spodní vrstva prosvítá); ořez na plátno."""
    if alpha <= 0:
        return
    inv = 1.0 - alpha
    r, gg, b = rgb
    for yy in range(h):
        y = by + yy
        if y < 0 or y >= H:
            continue
        base = y * W * 3
        for xx in range(w):
            x = bx + xx
            if x < 0 or x >= W:
                continue
            i = base + x * 3
            fb[i] = int(fb[i] * inv + r * alpha); fb[i + 1] = int(fb[i + 1] * inv + gg * alpha); fb[i + 2] = int(fb[i + 2] * inv + b * alpha)

def render_tile(bx, by, g, rgb, alpha=1.0, bg=None, bg_alpha=0.0):
    if bg is not None:                         # plnohodnotná ikonka: průhledné Pantone pozadí přes celou dlaždici
        _blend_rect(bx, by, TILE, TILE, bg, bg_alpha)
    inv = 1.0 - alpha
    r, gg, b = rgb
    for cy in range(GRID):
        for cx in range(GRID):
            if not g[cy][cx]:
                continue                       # prázdná buňka -> necháme pozadí (průhledné)
            for py in range(cy * CELL, (cy + 1) * CELL):
                y = by + py
                if y < 0 or y >= H:
                    continue
                base = (y * W) * 3
                for px in range(cx * CELL, (cx + 1) * CELL):
                    x = bx + px
                    if x < 0 or x >= W:
                        continue
                    i = base + x * 3           # barva přes pozadí s krytím alpha => pozadí*(1-alpha)+barva*alpha
                    fb[i] = int(fb[i] * inv + r * alpha); fb[i + 1] = int(fb[i + 1] * inv + gg * alpha); fb[i + 2] = int(fb[i + 2] * inv + b * alpha)

# ---- čas, rodokmen, stav, archivy ----
def tile_timestamp():
    if os.environ.get("GALERIE_REQUIRE_SYNC") == "1" and not os.path.exists("/run/systemd/timesync/synchronized"):
        return None
    return int(time.time())

def record_tile(bx, by, g, p=None, rgb=BLACK, hue=None, name="black", bg=None, fake=False):
    k = "%d,%d" % (bx, by)                  # klíč podle pozice -> přepis na stejném místě nahradí záznam
    tiles[k] = {"layer": st["layer"], "k": k, "n": st["icons"] + 1, "t": tile_timestamp(),
                "x": bx, "y": by, "g": str(_bits(g)), "s": "test" if fake else "m", "gn": GRID, "ml": "test" if fake else MODEL_TAG, "c": name,
                "h": "#%02x%02x%02x" % tuple(rgb), "hue": (None if hue is None else round(hue, 1)),
                "bg": (None if bg is None else "#%02x%02x%02x" % tuple(bg)),
                "d": None if fake else _last_dist, "w": (None if p is None else round(p, 1))}

def write_tiles(path=TILESJSON, layer=None):
    records = [dict(it, g=str(it["g"])) for it in tiles.values()
               if layer is None or it.get("layer") == layer]
    data = {"tile": TILE, "w": W, "h": H, "items": records}
    target = Path(path)
    tmp = target.with_suffix(".json.tmp")
    with tmp.open("w") as f:
        json.dump(data, f, separators=(",", ":"))
        f.flush()
        os.fsync(f.fileno())
    if layer is None:
        os.replace(tmp, target)
    else:
        try:
            os.link(tmp, target)
        except FileExistsError:
            if target.read_bytes() != tmp.read_bytes():
                raise ValueError(f"Konflikt archivu {target}")
        finally:
            tmp.unlink()

def _backfill(it):
    """Doplní rozměr mřížky (gn) a model (ml) u starých dílků, které je nemají."""
    if "gn" not in it:
        b = int(it.get("g", 0)).bit_length()
        t = it.get("t")
        if b > 121:
            it["gn"] = 12                       # jen 12×12 má >121 bitů
        elif t is None:
            it["gn"] = 12 if b > 49 else 7      # bez času: nejlepší odhad
        elif t >= _GRID_B2:
            it["gn"] = 12
        elif t >= _GRID_B1:
            it["gn"] = 11
        else:
            it["gn"] = 7
    if "ml" not in it:
        t = it.get("t")
        it["ml"] = ("ft" if t >= _MODEL_CUT else "base") if t is not None else "unknown"
        it["estimated"] = True

def load_tiles():
    try:
        with open(TILESJSON) as f:
            records = json.load(f)["items"]
    except FileNotFoundError:
        if st.get("icons"):
            raise
        return
    loaded = {}
    for it in records:
        _backfill(it)
        value = int(it["g"])
        if str(value) != str(it["g"]) or not 0 <= value < 1 << (it["gn"] ** 2):
            raise ValueError("Chybná maska dlaždice")
        it["g"] = str(value)
        loaded[it["k"]] = it
    if len(loaded) != len(records) or (not loaded and st.get("icons")):
        raise ValueError("Chybějící nebo duplicitní rodokmeny")
    tiles.update(loaded)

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

def finish_layer():                        # archiv PLNÉ vrstvy -> začátek nové (od 3. posunuté vůči spodní)
    layer = st["layer"]
    write_tiles(Path(GAL) / f"vrstva-{layer:06d}.json", layer)
    write_png(os.path.join(GAL, "vrstva-%06d.png" % st["layer"]), W, H, fb)
    update_gallery_json()
    st["layer"] += 1
    if st["layer"] >= LAYER_FULLICON:      # koláž: posun mřížky vůči spodní vrstvě (záporně -> prstenec kryje levý/horní okraj)
        st["ox"] = -random.randint(OFF_MIN, OFF_MAX)
        st["oy"] = -random.randint(OFF_MIN, OFF_MAX)
    else:                                  # 1.-2. vrstva: zarovnáno na levý horní roh (0,0)
        st["ox"] = 0
        st["oy"] = 0
    st["px"] = st["ox"]
    st["py"] = st["oy"]

def draw_next(fake=False):
    """Nakreslí jednu dlaždici na pixelovém frontieru (plní vrstvu zleva doprava, shora dolů,
    včetně dlaždic přes okraj -> celá vrstva je zaplněná). Vrátí (drew, p, etot);
    drew=False když model nedostupný (frontier se NEposune)."""
    if st["px"] >= W:                      # za pravým okrajem -> další řádek (počátek = ox, zarovnání na mřížku)
        st["px"] = st.get("ox", 0); st["py"] += TILE
    if st["py"] >= H:                      # plátno zaplněné -> vrstva hotová, archivuj a začni novou
        finish_layer()
    bx = st["px"]; by = st["py"]
    if fake:
        g = [[1 if (x + y) % 2 == 0 or x == 0 or y == 0 else 0 for x in range(GRID)] for y in range(GRID)]
        p = etot = None
    else:
        g = model_grid()
        if g is None:
            return False, None, None       # model dole -> frontier se NEposune, zkusíme příště
        p, etot = read_shelly()            # spotřeba v okamžiku kreslení -> krytí dlaždice
    rgb, hue, name = pick_color_neighbors(bx, by)   # barva vzoru laděná k sousedům (Pantone)
    bg = pick_bg(hue) if st["layer"] >= LAYER_FULLICON else None   # od 3. vrstvy: průhledné Pantone pozadí = plnohodnotná ikonka
    render_tile(bx, by, g, rgb, power_alpha(p), bg, A_BG)
    record_tile(bx, by, g, p, rgb, hue, name, bg, fake=fake)
    st["px"] += TILE
    st["icons"] += 1
    return True, p, etot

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
        drew, p, etot = draw_next()            # draw_next čte Shelly v okamžiku kreslení (krytí)
        if not drew:
            p, etot = read_shelly()            # report se obnovuje i když model stojí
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
