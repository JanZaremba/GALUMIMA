# GALUMIMA · Galerie umělé imaginace

[Živá galerie](https://www.50kwp.cz/) · [Zdroj stránky](web/index.html)

Před prvním dílkem si malíř prohlédne celé plátno. Plánovač v17 vybere návrh kompozice. Malíř v14 pak skládá jednotlivé dílky z tahů štětce. S jejich výpočtem může pomoci i prohlížeč návštěvníka.

Na začátku každého dílku určí naměřený příkon, kolik předchozí malby bude prosvítat. Vyšší příkon znamená větší krytí.

Po každé vrstvě program porovná rozložení tvarů s předchozí vrstvou. Když se struktura dvakrát za sebou změní o méně než 15 %, uloží hotový obraz. Další motiv vzniká na stejném plátně.

## Co je v tomto repozitáři

Stránka galerie se aktualizuje z živé instalace. [Generátor](gen.py) a [test](test_gen.py) patří ke staršímu demu s Gemmou. Současný malíř, jeho váhy a obrazové předlohy jsou spravovány samostatně. Místní ukázka nemá všechny služby živé galerie.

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

Before the first tile, the v17 planner considers the existing canvas and selects a composition. The v14 painter builds each tile from brushstrokes. A visitor’s browser can help compute them. Higher power readings increase opacity.

After each layer the program measures structural change. Two consecutive changes below 15% finish the painting. The gallery saves it and starts another motif on the same canvas.

This repository contains the live page and an older Gemma demo. The demo commands above run locally without a model or meter. The production painter and its supporting services are maintained separately.

### Nastavení staršího dema · Legacy demo settings

| Variable | Účel / Purpose |
| --- | --- |
| `GALERIE_OUT` | Adresář obrazu a stavu / Canvas and checkpoint directory |
| `LLAMA_HOST` | Adresa llama-server / Host and port for llama-server, default `127.0.0.1:8090` |
| `SHELLY_URL` | Adresa měření / Shelly Switch.GetStatus endpoint returning `apower` and `aenergy.total` |
