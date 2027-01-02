# GALUMIMA · Galerie umělé imaginace

[Živá galerie](https://www.50kwp.cz/) · [Zdroj stránky](web/index.html)

Jedno plátno, které v reálném čase pořád dokola přemalovává malá neuronová síť. Běží na Raspberry Pi 3 B, obrazy nevznikají v cloudu. Autor Jan Zaremba jí říká pejsek. S výcvikem pomáhají Codex a Claude Code.

## Jak maluje teď (GALUMIMA v20)

Platí od 1. ledna 2027.

1. **Nápad.** Síť si z náhodného šumu vymyslí motiv celého obrazu. Motiv pak drží ve všech jeho vrstvách.
2. **Dílky.** Plátno 1920 × 1080 bodů maluje po čtvercích 84 × 84. Každý dílek si síť znovu představí po svém. Skutečné tahy štětce nepokládá, jejich vzhled je součástí vymyšleného obrazu.
3. **Krytí.** Nová malba překryje starou ze 75 až 95 % podle naměřeného příkonu počítače. Zbytek prosvítá.
4. **Hotový obraz.** Když se vrstvy po sobě skoro nemění, nejpozději ale po pěti vrstvách, začne nový motiv na stejném plátně.

Návštěvník může malování na chvíli převzít. Stejná síť pak počítá dílky v jeho prohlížeči a galerie výsledek před položením na plátno kontroluje.

v20 je malá latentní difuzní síť, trénovaná na 917 obrázcích, které si autor za roky uložil. K převodu obrazu používá hotový kodér a dekodér TAESD.

## Vývoj

| Kdy | Co se změnilo |
| --- | --- |
| prosinec 2026 | ikony od modelu Gemma 3 270M |
| 22. 12. 2026 | v9, první vlastní model, maluje tahy štětce |
| 28. 12. 2026 | štětec v14 a plánovač v17, motivy si půjčoval ze sbírky obrázků |
| 31. 12. 2026 | v19, vlastní návrhy |
| 1. 1. 2027 | v20, vymýšlí motiv i každý dílek |

## Co je v tomto repozitáři

- `web/index.html`: stránka živé galerie, aktualizuje se sama. Písma, obrázky a další služby galerie tu nejsou, místně se proto nezobrazí celá.
- `gen.py` a `test_gen.py`: starší generátor ikon s Gemmou z prosince 2026. Dnes už nemaluje a je tu jen jako archiv, samostatně se nespustí.

Současný malíř v20, jeho váhy ani tréninkové obrázky tu nejsou.

## English

One canvas, continuously repainted by a small neural network on a Raspberry Pi 3 B, with no cloud service involved. Since 1 January 2027 the painter is GALUMIMA v20, a small latent diffusion network trained on 917 pictures the author had saved over the years. It uses the existing TAESD image encoder and decoder.

The network invents a motif from random noise and keeps it for all layers of one painting. It then repaints the 1920 × 1080 canvas in 84 × 84 px tiles, reimagining each tile. It does not place real brushstrokes, the texture is generated. New paint covers 75 to 95% of the old, depending on the measured power draw. A new motif starts when consecutive layers barely change, or after five layers at the latest. Visitors can take over and compute tiles in their browser, and the gallery checks the results.

This repository contains the live page (`web/index.html`) and, as an archive only, the December 2026 icon generator based on Gemma (`gen.py`, `test_gen.py`), which does not run on its own. The v20 painter, its weights and the training pictures are not included.
