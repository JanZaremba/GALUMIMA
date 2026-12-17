# GALUMIMA · Galerie umělé imaginace

**Jeden obraz, mnoho vrstev.** Přibližně každou minutu přibude na plátně o rozměrech 1920 × 1080 pixelů jedna dlaždice. Malý jazykový model Gemma 270M navrhne vzor 7 × 7 a barvu. Čím větší příkon naměří zásuvka Shelly, tím méně prosvítá předchozí kresba. Když se návrhy příliš podobají, generátor zkusí i náhodný vzor.

Po dokončení vrstvy se mřížka mírně posune a kreslení pokračuje na stejném plátně. Vzniká tak obraz, ve kterém jsou pořád vidět stopy minulých vrstev. Každá dokončená vrstva má vlastní snímek v plném rozlišení a záznamy o dlaždicích. Kolem 22. hodiny místního času se ukládá i menší denní otisk.

[Generátor](gen.py) · [Web galerie](web/index.html) · [Test obnovy a vrstev](test_gen.py)

## Vyzkoušení bez modelu a měřiče

V kořenové složce projektu spusťte v Linuxu nebo macOS s Pythonem 3.10+ následující příkazy. Stačí standardní knihovna Pythonu.

```sh
python3 test_gen.py
GALERIE_OUT=web/out python3 gen.py --demo 80
python3 -m http.server 8000 --bind 127.0.0.1 --directory web
```

Otevřete [místní galerii](http://127.0.0.1:8000). Demo vytvoří statický náhled. Pro průběžnou simulaci spusťte v dalším terminálu příkaz níže. Při dalším spuštění se pokračuje z uloženého plátna.

```sh
GALERIE_OUT=web/out python3 gen.py --sim --no-model --interval 5
```

## English · A painting in layers

Roughly once a minute, Gemma 270M proposes a 7 × 7 pattern and a colour. A Shelly power meter controls opacity. Higher power readings let less of the previous drawing show through. If the model repeats itself, the generator also tries random patterns.

Each completed layer is saved at full resolution with its available tile records. The grid then shifts slightly and the next layer is painted over the same canvas. A separate daily thumbnail is saved around 10 pm local time.

Run the commands above from the project directory with Python 3.10+ on Linux or macOS. The first block runs the test, draws a static preview and serves it at [localhost](http://127.0.0.1:8000). Run the second block in another terminal for a continuous simulation. No model or meter is needed for either example.

### Živý provoz · Live installation

| Variable | Účel / Purpose |
| --- | --- |
| `GALERIE_OUT` | Adresář obrazu a stavu / Canvas and checkpoint directory |
| `LLAMA_HOST` | Adresa llama-server / Host and port for llama-server, default `127.0.0.1:8090` |
| `SHELLY_URL` | Adresa měření / Shelly Switch.GetStatus endpoint returning `apower` and `aenergy.total` |

For live use, omit the simulation flags and configure the model and meter separately. If a reading is missing, the painting uses the last known power level or 20 W at startup. The displayed cost uses an estimated tariff of 6 CZK/kWh. Keep local configuration and checkpoints private. The preview server above is for local use only.
