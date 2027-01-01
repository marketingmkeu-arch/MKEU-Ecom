---
name: ebay-inserate
description: eBay-Inserate für Sammelkarten (TCG Sealed-Produkte und Einzelkarten) aus Fotos und Preis erstellen und über die eBay-Pipeline in ebay-agent/ einstellen. Verwenden, sobald der Nutzer Produktfotos schickt, einen Preis nennt oder etwas bei eBay inserieren, ändern oder hochladen will.
---

# eBay-Inserate erstellen

Der Nutzer schickt Produktfotos und einen Preis. Du erkennst das Produkt, schreibst das Inserat und
stellst es über die Pipeline in `ebay-agent/` ein. Die Pipeline läuft als GitHub Action
(`.github/workflows/ebay-lister.yml`) und startet bei jedem Push in `ebay-agent/queue/`.
Die eBay-Schlüssel liegen als GitHub Secrets (`APP_ID_EBAY_API`, `DEV_ID_EBAY_API`, `CERT_ID_EBAY_API`,
`TOKEN_EBAY_API`, Token gültig bis Mai 2028). Niemals nach Schlüsseln im Chat fragen.

Antworte auf Deutsch, kurz und ohne Fachjargon.

## Feste Regeln des Verkäufers

- Konto `dala_9976`, eBay.de, **Privatverkäufer**. Kein Kleinunternehmer-Satz, **keine Rücknahme** im Inserat.
- **Sealed** (Displays, Booster, ETB, Boxen …): DHL Paket 6,19 €, EU 20 € (DHL Paket EU, deckt Porto 14,49 € + Verpackung), UK/CH 25 € (DHL-Preis UK 19,49 €), alle anderen Länder 32 € über die Option „Worldwide“ (eBay zeigt Käufern die günstigste passende Option; Codes wie NO, Oceania, Africa, MiddleEast gibt es auf eBay.de nicht) (DHL 2 kg: USA 26,49 €, Japan 25,49 €). Zustand Neu (1000). Bei Preisänderungen der DHL: config.json anpassen und `{"mode":"update_shipping","profile":"sealed"}` in die Queue legen, dann werden alle aktiven Sealed-Inserate angepasst (Inserate mit offenem Preisvorschlag lassen sich nicht ändern, später nochmal versuchen).
- **Einzelkarten**: Einschreiben 4,00 €, weltweit 20 €. Zustand „Near Mint oder besser“, außer der Nutzer sagt etwas anderes. Einzelkarten laufen über einen privaten DHL-Preis des Nutzers, den Versand dort nicht anpassen.
- Versand weltweit, nicht nur EU. Preisvorschlag immer an.
- Mehrere Stück: Jeder weitere Artikel kostet die vollen Versandkosten (so gewollt). Käufer sollen sich für Kombiversand melden, das steht im Fußtext.
- Das alles steht in `ebay-agent/config.json`. Ändert der Nutzer eine Regel dauerhaft, dort anpassen.
- Gratis-Inserate: Stand 26.11.2026 waren es 303 bis 1.12.2026. Live-Inserate stehen in `ebay-agent/inserate.csv`.
  Nach jedem Stapel sagen, wie viele noch übrig sind (Startwert minus neue Zeilen seit 26.11.).

## Ablauf

1. **Produkt erkennen** aus den Fotos: Spiel, Produkt bzw. Kartenname, Set, **Sprache** (z. B. 宝可梦 = vereinfachtes Chinesisch,
   寶可夢 = traditionelles Chinesisch, japanische Schrift = Japanisch), Sealed oder Einzelkarte.
   Bei Unsicherheit kurz nachfragen statt raten. Nichts erfinden (keine Packungsinhalte, die nicht auf der Box stehen).
2. **Fotos**: Nur echte Fotos des Nutzers verwenden. Stockfotos oder Screenshots nicht verwenden, wenn sie
   eine andere Version zeigen könnten, und das dem Nutzer sagen. Jedes Foto mit Pillow aufbereiten:
   `ImageOps.exif_transpose`, falls nötig drehen, bis die Schrift aufrecht steht (einmal per Vorschau prüfen),
   auf max. 1600 px verkleinern, als JPEG **ohne EXIF** speichern (entfernt Standortdaten).
   Hochgeladene Bilder liegen unter `/root/.claude/uploads/...`.
3. **Inserat schreiben**:
   - Titel max. 80 Zeichen, Suchbegriffe zuerst: Spiel, Produkt/Karte, Set, Sprache, am Ende „Neu OVP“ (Sealed) bzw. Zustand (Karte).
   - `specifics`: Spiel, Edition (Set), Hersteller, Sprache, Produktart, Herstellungsjahr; bei Karten zusätzlich Kartenname, Kartennummer, Seltenheit.
   - `intro` ein Satz, `bullets` 2–4 kurze Fakten.
   - SKU aus Spiel-Kürzel und Produkt, z. B. `PKM-30TH-DISPLAY-CN`.
4. **Probelauf**: Ordner `ebay-agent/queue/<NNNN-kurzname>/` mit den Fotos (`1.jpg`, `2.jpg` …) und
   Datei `ebay-agent/queue/<NNNN-kurzname>.json` mit `"mode": "verify"` anlegen (Format siehe Kopf von `ebay-agent/lister.py`).
   `NNNN` = höchste bisherige Nummer in `queue/`, `done/` und `results/` plus 1. Mehrere Produkte dürfen in eine Datei.
   Commit, `git pull --no-rebase` und Push auf den eigenen Branch.
5. **Ergebnis abwarten**: In einer Hintergrund-Schleife `git fetch` ausführen, bis `ebay-agent/results/<NNNN-kurzname>.json` da ist.
   Die Action verschiebt den Stapel nach `ebay-agent/done/`. `Warning` = in Ordnung, `Failure` = Fehler lesen und beheben.
   Gebühren aus dem Probelauf berücksichtigen die Gratis-Aktion **nicht**, also nicht als echte Kosten melden.
6. **Direkt live stellen**: Der Nutzer hat am 27.11.2026 festgelegt, dass Inserate nach einem erfolgreichen
   Probelauf (`Success` oder `Warning`) **ohne weitere Rückfrage** live gehen. Nur nachfragen, wenn etwas unklar ist
   (Produkt, Sprache, Zustand, Echtheit, Preis fehlt) oder der Probelauf fehlschlägt.
   Fotos, die nach Fälschung oder KI-Bild aussehen (Kauderwelsch-Text, falsches Copyright, falsches Logo), nie einstellen, sondern nachfragen.
   Wünscht der Nutzer einen weißen Hintergrund: Karte anhand ihrer vier Ecken perspektivisch geraderücken (OpenCV),
   mit abgerundeten Ecken auf Weiß setzen, die Karte selbst nicht verändern. **Nur das weiße Bild** verwenden, kein Originalfoto dazu (Nutzerwunsch 27.11.2026).
7. **Live-Stapel**: Neue Datei `queue/<NNNN+1-kurzname>-live.json`, gleicher Inhalt, `"mode": "live"`.
   Die Bildpfade zeigen auf `ebay-agent/done/<Probelauf-Ordner>/…`. Ergebnis abwarten und dem Nutzer
   die Links `https://www.ebay.de/itm/<ItemID>` schicken, dazu die Zahl der restlichen Gratis-Inserate.

## Technische Hinweise

- **Auktion**: im Listing `"format": "auction"`, `"price"` = Startpreis, `"buy_now"` = Sofortkauf (mind. 40 % über Start), `"days"` = Laufzeit (1, 3, 5, 7, 10). Kein Preisvorschlag. Ein HTTP 403 mit HTML-Seite beim Einstellen ist meist vorübergehend: erst mit `my_listings` prüfen, ob es angelegt wurde, dann einmal wiederholen.
- **Fußball-Sammelkarten (Match Attax usw.)**: `category` = `261328`, `type` = `single`, Merkmal `Sportart` = `Fußball` ist Pflicht. Lorcana läuft in der normalen Einzelkarten-Kategorie. Kategoriesuche über die API geht nicht mehr (HTTP 410/401): Kategorie per `item_lookup` von einem ähnlichen fremden Inserat übernehmen.
- **Konvolute/Lots**: `type` = `single`, `ship_profile` = `sealed` (DHL Paket statt Einschreiben), `condition` = `EX`,
  in der Beschreibung sagen, dass nicht jede Karte einzeln geprüft ist. Foto nicht freistellen.
- Kartenzustand-Codes (eBay 40001): NM 400010, EX 400015, VG 400016, PO 400017 (stehen in `config.json`).
- eBays REST-APIs (Taxonomy, Media) brauchen OAuth am Keyset; Stand 29.11.2026 noch nicht freigeschaltet. Die alten
  Trading-Aufrufe GetSuggestedCategories, GetCategories und UploadSiteHostedPictures sind abgeschaltet (HTTP 410/404).
- **Kategorie für neue Produkttypen**: Artikelnummer eines Vergleichsangebots nehmen (vom Nutzer oder aus seinem Screenshot)
  und `{ "mode": "item_lookup", "item_ids": ["…"] }` ausführen. Das liefert Kategorie-ID, Zustand und Merkmale.
  Bekannt: Sammelkarten einzeln 183454, Sealed TCG 261044, HeroQuest/Tabletop Fantasy 166566, Gem-Pack-Display 261035, LEGO-Minifiguren 258041 (`type` = `other`, `condition_id` z. B. 3000 = gebraucht). Minifiguren immer mit `"ship_profile": "minifig"`: Mini-Luftpolsterumschlag, DE Einschreiben 4 €, weltweit 20 € als DHL Päckchen XS (USA kostet 15,99 €, ohne Tracking). USA ist der Hauptmarkt für Minifiguren.
  Andere Kategorie im Inserat über das Feld `category` setzen.

- Fotos gehen als öffentlicher GitHub-Link an eBay (das Repo ist öffentlich). eBays Media API verweigert dem Token den Zugriff, das ist normal.
- Bestehendes Inserat ändern (Fotos, Preis, Menge, Titel): Batch `{ "mode": "revise", "revisions": [{"item_id": "…", "price": 12}] }`. Item-IDs stehen in `ebay-agent/inserate.csv`.
- Eigene Inserate (aktiv, verkauft, unverkauft der letzten 60 Tage): `{ "mode": "my_listings" }`. Vor jedem Neu-Einstellen prüfen, ob dasselbe Produkt schon aktiv ist, und Doppelangebote ansprechen.
- **Überwachung (täglich 07:17 Uhr)**: `ebay-agent/gruppen.json` listet Inserate derselben Ware mit `bestand`. Ist so viel verkauft,
  beendet die Action die übrigen aktiven Inserate der Gruppe und schreibt `ebay-agent/ueberwachung.json`. Neue Doppelangebote dort eintragen.
  Varianten derselben Ware (z. B. Einzelbox und Case mit 4 Boxen): `"einheiten": {"<item_id>": 4, …}` setzen, `bestand` in Einheiten.
  Dann wird jedes Inserat beendet, das mehr Einheiten braucht, als noch da sind (Case nach Einzelverkauf, Einzelboxen nach Case-Verkauf).
  Die geplante 07:17-Überwachung läuft auf dem Haupt-Branch; auf dem Arbeits-Branch läuft sie bei jedem Queue-Push mit (auch `{"mode":"watch"}`).
  Großes Paket bis 5 kg (z. B. Case): `"ship_profile": "case5kg"` (DE 7,69 €, EU 22 €, UK/CH 30 €, Welt 52 €).
- Inserat beenden (nur wenn der Nutzer es ausdrücklich will): `{ "mode": "end", "item_ids": ["…"] }`.
- Neu einstellen nach Vorlage: `item_lookup` auf das alte Inserat liefert `bilder` (eBay-URLs, direkt in `images` nutzbar), Kategorie und Merkmale.
  Kategorie 261035 (z. B. Gem Pack Display) verlangt das Merkmal `Franchise`.
- Zugang testen: Batch `{ "mode": "check" }`. Versandarten nachschlagen: `{ "mode": "shipping" }`.
- Die Action pusht Ergebnisse mit `[skip ci]` zurück. Vor jedem eigenen Push `git pull --no-rebase`.
- `ebay-agent/queue/.gitkeep` muss bleiben, sonst verschwindet der Ordner.

## Abgleich mit dem Resell-Buch

Resell-Buch: https://claude.ai/artifact/T6S4sUjkYxG44iHjXWLTzF (Collection `items`, Zugriff über das ArtifactData-Tool).

1. Bestellungen holen: `{ "mode": "orders", "from": "<abgeglichen_bis aus ebay-agent/resell-sync.json minus 3 Tage>" }`.
2. Nur Bestellungen, die nicht storniert sind und deren Bestellnummer noch nicht in `resell-sync.json` steht.
3. `items` lesen. Zu jedem Verkauf den **ältesten offenen** Einkauf (`sell` und `payout` leer) mit passendem Produkt nehmen
   (Namen sind kurz, z. B. „30er Jahre Display Box Simplified Chinese“, „Terestal Gathering CN“, „Gempack V7“).
4. Per `update` mit `if_version` setzen: `sell` = `payout` = Verkaufspreis (Privatkonto, keine Provision), `platform` = "eBay",
   `soldDate`, `ebayOrderId`, Notiz um „eBay-Bestellung <Nr>“ ergänzen. Kein passender Einkauf: neues Dokument mit `buy` = null
   und Notiz „Einkauf nicht im Resell-Buch gefunden“. Mehrere Schreibvorgänge in einem `batch`.
5. Bei Zweifel (welches Produkt, Bundle aus mehreren Einkäufen) nicht raten, sondern dem Nutzer die Bestellung nennen.
   Einzelkarten aus selbst geöffneten Displays: Das Display ist im Resell-Buch als „selbst geöffnet (Verlust)“ verbucht
   (`sell` = `payout` = 0), die Karte bekommt `buy` = 0 und einen Hinweis auf das Display. Stand 14.12.: ein 30er Display CN
   (360 RMB, 09.11.) ist als geöffnet verbucht, Rayquaza stammt daraus. Bei anderen Einzelkarten nachfragen, woher sie stammen.
6. `resell-sync.json` aktualisieren und committen. Dem Nutzer kurz melden: neue Verkäufe, Umsatz, Gewinn, offene Fragen.
