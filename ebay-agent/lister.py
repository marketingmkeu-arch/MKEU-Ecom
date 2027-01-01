"""eBay-Lister: stellt Inserate aus ebay-agent/queue/*.json über die eBay Trading API ein.

Batch-Datei (ebay-agent/queue/<name>.json):
{
  "mode": "check" | "verify" | "live",
  "listings": [
    {
      "sku": "PKM-151-DISPLAY-JP",
      "type": "sealed" | "single",
      "title": "max. 80 Zeichen",
      "price": 129.99,
      "quantity": 1,
      "condition": "NM",                       # nur Einzelkarten: NM / EX / VG / PO
      "specifics": {"Spiel": "Pokémon TCG", "Edition": "151", "Sprache": "Japanisch"},
      "intro": "Ein Satz.",
      "bullets": ["…", "…"],
      "images": ["ebay-agent/queue/<name>/1.jpg"],
      "best_offer": {"auto_accept": 120, "min": 110},   # optional
      "manufacturer": "The Pokémon Company"               # optional, Schlüssel in config.json → manufacturers
    }
  ]
}

check  = nur Zugang testen (GetUser)
revise = bestehende Inserate ändern: {"mode": "revise", "revisions": [{"item_id": "…", "images": [...], "price": 12, "quantity": 2, "title": "…"}]}
verify = alles prüfen und Gebühren anzeigen, nichts wird eingestellt (VerifyAddFixedPriceItem)
live   = Bilder hochladen und Inserate einstellen (AddFixedPriceItem)
"""
import html
import json
import os
import shutil
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
QUEUE, DONE, RESULTS = ROOT / "queue", ROOT / "done", ROOT / "results"
CFG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
API = "https://api.ebay.com/ws/api.dll"
NS = {"e": "urn:ebay:apis:eBLBaseComponents"}
COMPAT = "1349"


def env(name):
    return (os.environ.get(name) or "").strip().strip('"').strip("'").strip()


TOKEN = env("EBAY_AUTH_TOKEN")
# Neue Tokens beginnen mit "v^" und gehen meist in den IAF-Header, alte (AgAAAA…) in den Request-Body.
# Klappt eine Variante nicht (Fehler 931), wird automatisch die andere probiert.
OAUTH = TOKEN.startswith("v^")
_SWITCHED = False


def x(s):
    return html.escape(str(s), quote=False)


def headers(call):
    h = {
        "X-EBAY-API-COMPATIBILITY-LEVEL": COMPAT,
        "X-EBAY-API-DEV-NAME": env("EBAY_DEV_ID"),
        "X-EBAY-API-APP-NAME": env("EBAY_APP_ID"),
        "X-EBAY-API-CERT-NAME": env("EBAY_CERT_ID"),
        "X-EBAY-API-CALL-NAME": call,
        "X-EBAY-API-SITEID": CFG["site_id"],
    }
    if OAUTH:
        h["X-EBAY-API-IAF-TOKEN"] = TOKEN
    return h


def creds():
    return "" if OAUTH else f"<RequesterCredentials><eBayAuthToken>{x(TOKEN)}</eBayAuthToken></RequesterCredentials>"


def parse(resp):
    try:
        root = ET.fromstring(resp.content)
    except ET.ParseError:
        hdr = {k: v for k, v in resp.headers.items() if k.lower().startswith(("x-ebay", "content-type", "www-auth"))}
        raise RuntimeError(f"eBay-Antwort nicht lesbar: HTTP {resp.status_code}, Header {hdr}, Inhalt {resp.text[:400]!r}")
    errors = []
    for e in root.findall("e:Errors", NS):
        errors.append({
            "severity": e.findtext("e:SeverityCode", "", NS),
            "code": e.findtext("e:ErrorCode", "", NS),
            "message": e.findtext("e:LongMessage", "", NS) or e.findtext("e:ShortMessage", "", NS),
        })
    return root, root.findtext("e:Ack", "", NS), errors


def call(name, body):
    xml = f'<?xml version="1.0" encoding="utf-8"?><{name}Request xmlns="urn:ebay:apis:eBLBaseComponents">{creds()}<ErrorLanguage>de_DE</ErrorLanguage><WarningLevel>High</WarningLevel>{body}</{name}Request>'
    r = requests.post(API, data=xml.encode("utf-8"), headers={**headers(name), "Content-Type": "text/xml"}, timeout=120)
    root, ack, errors = parse(r)
    global OAUTH, _SWITCHED
    if not _SWITCHED and any(e["code"] in ("931", "21916984") for e in errors):
        _SWITCHED, OAUTH = True, not OAUTH
        return call(name, body)
    return root, ack, errors


def _picture_url(root, errors, how):
    url = root.findtext("e:SiteHostedPictureDetails/e:FullURL", "", NS) if root is not None else ""
    if not url:
        raise RuntimeError(f"{how}: " + ("; ".join(e["message"] for e in errors) or "keine Bild-URL zurückbekommen"))
    return url


MEDIA = "https://apim.ebay.com/commerce/media/v1_beta"


def upload_picture(path):
    """Lädt ein Bild über eBays Media API hoch. Klappt das nicht, bekommt eBay den öffentlichen GitHub-Link,
    den es beim Einstellen selbst kopiert. Gibt (URL, Weg) zurück."""
    p = REPO / path
    problems = []
    try:
        r = requests.post(f"{MEDIA}/image/create_image_from_file", headers={"Authorization": f"Bearer {TOKEN}"},
                          files={"image": (p.name, p.read_bytes(), "image/jpeg")}, timeout=180)
        if r.status_code in (200, 201):
            loc = r.headers.get("Location", "")
            data = r.json() if r.content else {}
            url = data.get("imageUrl")
            if not url and loc:
                g = requests.get(loc, headers={"Authorization": f"Bearer {TOKEN}"}, timeout=60)
                url = g.json().get("imageUrl") if g.ok else None
            if url:
                return url, "eBay Media API"
        problems.append(f"Media API: HTTP {r.status_code} {r.text[:300]!r}")
    except Exception as e:  # noqa: BLE001
        problems.append(f"Media API: {e}")
    sha, repo = os.environ.get("GITHUB_SHA"), os.environ.get("GITHUB_REPOSITORY")
    if sha and repo:
        return f"https://raw.githubusercontent.com/{repo}/{sha}/{path}", "GitHub-Link (" + "; ".join(problems) + ")"
    raise RuntimeError(f"Bild {path}: " + " | ".join(problems))


def description(L):
    bullets = "".join(f"<li>{x(b)}</li>" for b in L.get("bullets", []) if b)
    return (f"<h2>{x(L['title'])}</h2>"
            + (f"<p>{x(L['intro'])}</p>" if L.get("intro") else "")
            + (f"<ul>{bullets}</ul>" if bullets else "")
            + CFG["footer_html"])


def shipping_xml(ship):
    """Versandblock: Inland + eine oder mehrere Auslandsoptionen (z. B. EU günstiger als weltweit)."""
    intl = ship.get("intl") or [{"service": ship["intl_service"], "cost": ship["intl_cost"], "to": "Worldwide"}]
    opts = "".join(
        f"<InternationalShippingServiceOption><ShippingServicePriority>{i}</ShippingServicePriority><ShippingService>{o['service']}</ShippingService>"
        f"<ShippingServiceCost currencyID=\"EUR\">{o['cost']}</ShippingServiceCost>"
        + "".join(f"<ShipToLocation>{t}</ShipToLocation>" for t in ([o['to']] if isinstance(o['to'], str) else o['to']))
        + "</InternationalShippingServiceOption>"
        for i, o in enumerate(intl, 1))
    return ("<ShippingDetails><ShippingType>Flat</ShippingType>"
            f"<ShippingServiceOptions><ShippingServicePriority>1</ShippingServicePriority><ShippingService>{ship['service']}</ShippingService>"
            f"<ShippingServiceCost currencyID=\"EUR\">{ship['cost']}</ShippingServiceCost></ShippingServiceOptions>"
            + opts + "</ShippingDetails><ShipToLocations>Worldwide</ShipToLocations>")


def item_xml(L, picture_urls):
    kind = "single" if L.get("type") in ("single", "other") else "sealed"
    ship = CFG["shipping"][L.get("ship_profile") or kind]  # z. B. Konvolut als "sealed" (Paket) versenden
    title = L["title"].strip()
    if len(title) > 80:
        raise ValueError(f"Titel zu lang ({len(title)} Zeichen): {title}")
    parts = [
        f"<Title>{x(title)}</Title>",
        f"<Description><![CDATA[{description(L)}]]></Description>",
        f"<PrimaryCategory><CategoryID>{x(L.get('category') or CFG['categories'][kind])}</CategoryID></PrimaryCategory>",
        f"<StartPrice currencyID=\"EUR\">{float(L['price']):.2f}</StartPrice>",
        f"<Quantity>{int(L.get('quantity', 1))}</Quantity>",
        ("<ListingDuration>Days_{}</ListingDuration><ListingType>Chinese</ListingType>".format(int(L.get("days", 7)))
         + (f"<BuyItNowPrice currencyID=\"EUR\">{float(L['buy_now']):.2f}</BuyItNowPrice>" if L.get("buy_now") else "")
         if L.get("format") == "auction" else "<ListingDuration>GTC</ListingDuration><ListingType>FixedPriceItem</ListingType>"),
        f"<Country>{CFG['country']}</Country><Currency>EUR</Currency>",
        f"<Location>{x(CFG['location'])}</Location><PostalCode>{x(CFG['postal_code'])}</PostalCode>",
        f"<ConditionID>{L.get('condition_id') or CFG['condition_ids'][kind]}</ConditionID>",
        f"<DispatchTimeMax>{CFG['dispatch_days']}</DispatchTimeMax>",
    ]
    if L.get("sku"):
        parts.append(f"<SKU>{x(L['sku'])}</SKU>")
    if L.get("type") == "single":
        cc = CFG["card_condition"].get(L.get("condition") or "NM", CFG["card_condition"]["NM"])
        parts.append(f"<ConditionDescriptors><ConditionDescriptor><Name>40001</Name><Value>{cc}</Value></ConditionDescriptor></ConditionDescriptors>")
    specs = "".join(
        f"<NameValueList><Name>{x(k)}</Name><Value>{x(v)}</Value></NameValueList>"
        for k, v in (L.get("specifics") or {}).items() if str(v).strip())
    if specs:
        parts.append(f"<ItemSpecifics>{specs}</ItemSpecifics>")
    if picture_urls:
        parts.append("<PictureDetails>" + "".join(f"<PictureURL>{x(u)}</PictureURL>" for u in picture_urls) + "</PictureDetails>")
    parts.append(shipping_xml(ship))
    rp = CFG["returns"]
    parts.append(
        "<ReturnPolicy><ReturnsAcceptedOption>ReturnsAccepted</ReturnsAcceptedOption>"
        f"<ReturnsWithinOption>{rp['days']}</ReturnsWithinOption><RefundOption>MoneyBack</RefundOption>"
        f"<ShippingCostPaidByOption>{rp['paid_by']}</ShippingCostPaidByOption></ReturnPolicy>"
        if rp.get("accepted") else "<ReturnPolicy><ReturnsAcceptedOption>ReturnsNotAccepted</ReturnsAcceptedOption></ReturnPolicy>")
    bo = L.get("best_offer")
    if L.get("format") == "auction":
        bo = False  # Auktionen: kein Preisvorschlag
    if bo is None and CFG.get("best_offer_default"):
        bo = {}
    if bo is not None and bo is not False:
        parts.append("<BestOfferDetails><BestOfferEnabled>true</BestOfferEnabled></BestOfferDetails>")
        lp = []
        if bo.get("auto_accept"):
            lp.append(f"<BestOfferAutoAcceptPrice currencyID=\"EUR\">{float(bo['auto_accept']):.2f}</BestOfferAutoAcceptPrice>")
        if bo.get("min"):
            lp.append(f"<MinimumBestOfferPrice currencyID=\"EUR\">{float(bo['min']):.2f}</MinimumBestOfferPrice>")
        if lp:
            parts.append("<ListingDetails>" + "".join(lp) + "</ListingDetails>")
    m = CFG.get("manufacturers", {}).get(L.get("manufacturer") or "")
    if m:
        parts.append("<Regulatory><Manufacturer>" + "".join(f"<{k}>{x(v)}</{k}>" for k, v in m.items() if v) + "</Manufacturer></Regulatory>")
    return "<Item>" + "".join(parts) + "</Item>"


def fees(root):
    out = {}
    for f in root.findall("e:Fees/e:Fee", NS):
        v = f.find("e:Fee", NS)
        if v is not None and float(v.text or 0) > 0:
            out[f.findtext("e:Name", "", NS)] = float(v.text)
    return out


def run_check():
    root, ack, errors = call("GetUser", "")
    return {
        "ack": ack,
        "user": root.findtext("e:User/e:UserID", "", NS),
        "site": root.findtext("e:User/e:Site", "", NS),
        "business_type": root.findtext("e:User/e:SellerInfo/e:SellerBusinessType", "", NS),
        "store": root.findtext("e:User/e:SellerInfo/e:StoreOwner", "", NS),
        "errors": errors,
        "diagnose": {
            "token_uebergabe": "IAF-Header" if OAUTH else "eBayAuthToken im Body",
            "token_laenge": len(TOKEN),
            "token_beginnt_mit": TOKEN[:6],
            "app_id_endung": env("EBAY_APP_ID")[-4:],
            "app_id_ist_sandbox": "-SBX-" in env("EBAY_APP_ID"),
            "app_id_ist_production": "-PRD-" in env("EBAY_APP_ID"),
            "dev_id_format_ok": bool(__import__("re").fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", env("EBAY_DEV_ID"))),
            "dev_id_laenge": len(env("EBAY_DEV_ID")),
            "cert_id_beginnt_mit_PRD": env("EBAY_CERT_ID").startswith("PRD-"),
            "cert_id_laenge": len(env("EBAY_CERT_ID")),
            "app_id_laenge": len(env("EBAY_APP_ID")),
            "app_und_cert_vertauscht": env("EBAY_CERT_ID").count("-PRD-") > 0 or env("EBAY_APP_ID").startswith("PRD-"),
            "secrets_vorhanden": {n: bool(env(n)) for n in ("EBAY_APP_ID", "EBAY_DEV_ID", "EBAY_CERT_ID", "EBAY_AUTH_TOKEN")},
        },
    }


def app_token():
    """Anwendungs-Token (Client Credentials) für eBays REST-Schnittstellen wie die Taxonomy API."""
    import base64
    basic = base64.b64encode(f"{env('EBAY_APP_ID')}:{env('EBAY_CERT_ID')}".encode()).decode()
    r = requests.post("https://api.ebay.com/identity/v1/oauth2/token",
                      headers={"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"},
                      data={"grant_type": "client_credentials", "scope": "https://api.ebay.com/oauth/api_scope"}, timeout=60)
    if not r.ok:
        raise RuntimeError(f"App-Token: HTTP {r.status_code} {r.text[:300]}")
    return r.json()["access_token"]


def run_category_search(queries):
    tok = app_token()
    out = {}
    for q in queries:
        r = requests.get("https://api.ebay.com/commerce/taxonomy/v1/category_tree/77/get_category_suggestions",
                         params={"q": q}, headers={"Authorization": f"Bearer {tok}", "Accept-Language": "de-DE"}, timeout=60)
        if not r.ok:
            out[q] = {"fehler": f"HTTP {r.status_code} {r.text[:300]}"}
            continue
        out[q] = [{
            "id": c["category"]["categoryId"],
            "pfad": " > ".join([a["categoryName"] for a in reversed(c.get("categoryTreeNodeAncestors", []))] + [c["category"]["categoryName"]]),
        } for c in r.json().get("categorySuggestions", [])][:8]
    return out


def run_category_tree(parent, levels, keywords):
    """Durchsucht eBays Kategoriebaum (Trading API GetCategories) unterhalb von `parent` nach Stichwörtern."""
    root, ack, errors = call("GetCategories",
        f"<CategorySiteID>{CFG['site_id']}</CategorySiteID><CategoryParent>{x(parent)}</CategoryParent>"
        f"<LevelLimit>{int(levels)}</LevelLimit><DetailLevel>ReturnAll</DetailLevel>")
    cats = {c.findtext("e:CategoryID", "", NS): c for c in root.findall("e:CategoryArray/e:Category", NS)}
    def path(cid):
        names, seen = [], set()
        while cid in cats and cid not in seen:
            seen.add(cid); c = cats[cid]; names.append(c.findtext("e:CategoryName", "", NS))
            pid = c.findtext("e:CategoryParentID", "", NS)
            if pid == cid: break
            cid = pid
        return " > ".join(reversed(names))
    hits = []
    for cid, c in cats.items():
        p = path(cid)
        if any(k.lower() in p.lower() for k in keywords):
            hits.append({"id": cid, "pfad": p, "blatt": c.findtext("e:LeafCategory", "false", NS) == "true"})
    return {"ack": ack, "errors": errors, "anzahl": len(cats), "treffer": hits[:80]}


def run_item_lookup(item_ids):
    """Liest Kategorie, Zustand und Artikelmerkmale fremder Angebote (GetItem), um sie als Vorlage zu nutzen."""
    out = {}
    for iid in item_ids:
        root, ack, errors = call("GetItem", f"<ItemID>{x(iid)}</ItemID><IncludeItemSpecifics>true</IncludeItemSpecifics>")
        it = root.find("e:Item", NS)
        if it is None:
            out[iid] = {"ack": ack, "errors": errors}; continue
        out[iid] = {
            "titel": it.findtext("e:Title", "", NS),
            "kategorie_id": it.findtext("e:PrimaryCategory/e:CategoryID", "", NS),
            "kategorie": it.findtext("e:PrimaryCategory/e:CategoryName", "", NS),
            "zustand_id": it.findtext("e:ConditionID", "", NS),
            "status": it.findtext("e:SellingStatus/e:ListingStatus", "", NS),
            "verkauft": it.findtext("e:SellingStatus/e:QuantitySold", "", NS),
            "menge": it.findtext("e:Quantity", "", NS),
            "preis": it.findtext("e:SellingStatus/e:CurrentPrice", "", NS),
            "zustand": it.findtext("e:ConditionDisplayName", "", NS),
            "bilder": [u.text for u in it.findall("e:PictureDetails/e:PictureURL", NS)],
            "beschreibung": (it.findtext("e:Description", "", NS) or "")[:3000],
            "merkmale": {n.findtext("e:Name", "", NS): [v.text for v in n.findall("e:Value", NS)]
                         for n in it.findall("e:ItemSpecifics/e:NameValueList", NS)},
            "versand_ausland": [{"dienst": o.findtext("e:ShippingService", "", NS),
                                 "kosten": o.findtext("e:ShippingServiceCost", "", NS),
                                 "ziele": [t.text for t in o.findall("e:ShipToLocation", NS)]}
                                for o in it.findall("e:ShippingDetails/e:InternationalShippingServiceOption", NS)],
            "versand_ziele": [t.text for t in it.findall("e:ShipToLocations", NS)],
        }
    return out


def run_orders(date_from, date_to):
    """Holt Verkäufe (ohne Käuferdaten!) über Trading GetOrders (30-Tage-Fenster) und die Fulfillment API."""
    from datetime import timedelta
    f = datetime.fromisoformat(date_from).replace(tzinfo=timezone.utc)
    t = datetime.fromisoformat(date_to).replace(tzinfo=timezone.utc) if date_to else datetime.now(timezone.utc)
    trading, windows = {}, []
    cur = f
    while cur < t:
        end = min(cur + timedelta(days=30), t); page = 1
        while True:
            root, ack, errors = call("GetOrders",
                f"<CreateTimeFrom>{cur.strftime('%Y-%m-%dT%H:%M:%S.000Z')}</CreateTimeFrom>"
                f"<CreateTimeTo>{end.strftime('%Y-%m-%dT%H:%M:%S.000Z')}</CreateTimeTo><OrderRole>Seller</OrderRole>"
                f"<Pagination><EntriesPerPage>100</EntriesPerPage><PageNumber>{page}</PageNumber></Pagination>")
            n = 0
            for o in root.findall("e:OrderArray/e:Order", NS):
                n += 1
                oid = o.findtext("e:OrderID", "", NS)
                trading[oid] = {
                    "order_id": oid, "datum": o.findtext("e:CreatedTime", "", NS)[:10],
                    "status": o.findtext("e:OrderStatus", "", NS),
                    "artikel": " | ".join(tx.findtext("e:Item/e:Title", "", NS) for tx in o.findall("e:TransactionArray/e:Transaction", NS)),
                    "menge": sum(int(tx.findtext("e:QuantityPurchased", "0", NS) or 0) for tx in o.findall("e:TransactionArray/e:Transaction", NS)),
                    "zwischensumme": o.findtext("e:Subtotal", "", NS),
                    "versand": o.findtext("e:ShippingServiceSelected/e:ShippingServiceCost", "", NS),
                    "versandart": o.findtext("e:ShippingServiceSelected/e:ShippingService", "", NS),
                    "gesamt": o.findtext("e:Total", "", NS),
                    "quelle": "trading",
                }
            windows.append({"von": cur.date().isoformat(), "bis": end.date().isoformat(), "seite": page, "ack": ack, "bestellungen": n,
                            "fehler": [e["message"] for e in errors if e["severity"] == "Error"]})
            if root.findtext("e:HasMoreOrders", "false", NS) != "true":
                break
            page += 1
        cur = end
    fulfill, ferr = {}, None
    try:
        url = "https://api.ebay.com/sell/fulfillment/v1/order"
        params = {"filter": f"creationdate:[{f.strftime('%Y-%m-%dT%H:%M:%S.000Z')}..]", "limit": 200, "offset": 0}
        while True:
            r = requests.get(url, params=params, headers={"Authorization": f"Bearer {TOKEN}"}, timeout=60)
            if not r.ok:
                ferr = f"HTTP {r.status_code} {r.text[:300]}"; break
            d = r.json()
            for o in d.get("orders", []):
                ps = o.get("pricingSummary", {})
                fulfill[o["orderId"]] = {
                    "order_id": o["orderId"], "datum": o.get("creationDate", "")[:10],
                    "status": o.get("orderFulfillmentStatus", ""),
                    "artikel": " | ".join(li.get("title", "") for li in o.get("lineItems", [])),
                    "menge": sum(li.get("quantity", 0) for li in o.get("lineItems", [])),
                    "zwischensumme": ps.get("priceSubtotal", {}).get("value", ""),
                    "versand": ps.get("deliveryCost", {}).get("value", ""),
                    "gesamt": ps.get("total", {}).get("value", ""),
                    "storniert": o.get("cancelStatus", {}).get("cancelState", ""),
                    "quelle": "fulfillment",
                }
            if d.get("next") and len(d.get("orders", [])) > 0:
                params["offset"] += params["limit"]
            else:
                break
    except Exception as e:  # noqa: BLE001
        ferr = str(e)
    return {"trading_fenster": windows, "fulfillment_fehler": ferr,
            "bestellungen": sorted({**trading, **fulfill}.values(), key=lambda o: o["datum"])}


def run_my_listings(days=60):
    """Eigene Inserate: aktiv, verkauft und unverkauft (letzte `days` Tage, max. 60)."""
    lists = {}
    for name, extra in (("ActiveList", ""), ("SoldList", f"<DurationInDays>{days}</DurationInDays>"),
                        ("UnsoldList", f"<DurationInDays>{days}</DurationInDays>")):
        root, ack, errors = call("GetMyeBaySelling",
            f"<{name}><Include>true</Include>{extra}<Pagination><EntriesPerPage>200</EntriesPerPage><PageNumber>1</PageNumber></Pagination></{name}>")
        items, seen = [], set()
        for it in root.iter("{urn:ebay:apis:eBLBaseComponents}Item"):
            iid = it.findtext("e:ItemID", "", NS)
            if not iid or iid in seen:
                continue
            seen.add(iid)
            items.append({"item_id": iid, "titel": it.findtext("e:Title", "", NS),
                          "preis": it.findtext("e:SellingStatus/e:CurrentPrice", "", NS) or it.findtext("e:BuyItNowPrice", "", NS),
                          "menge": it.findtext("e:Quantity", "", NS), "verfuegbar": it.findtext("e:QuantityAvailable", "", NS)})
        lists[name] = {"ack": ack, "fehler": [e["message"] for e in errors if e["severity"] == "Error"], "items": items}
    return lists


def run_end(item_ids):
    out = {}
    for iid in item_ids:
        root, ack, errors = call("EndFixedPriceItem", f"<ItemID>{x(iid)}</ItemID><EndingReason>NotAvailable</EndingReason>")
        out[iid] = {"ack": ack, "beendet": root.findtext("e:EndTime", "", NS), "errors": errors}
    return out


def run_shipping_list():
    root, ack, errors = call("GeteBayDetails", "<DetailName>ShippingServiceDetails</DetailName>")
    out = []
    for d in root.findall("e:ShippingServiceDetails", NS):
        if d.findtext("e:ValidForSellingFlow", "", NS) != "true":
            continue
        out.append({
            "code": d.findtext("e:ShippingService", "", NS),
            "name": d.findtext("e:Description", "", NS),
            "international": d.findtext("e:InternationalService", "false", NS) == "true",
            "carrier": d.findtext("e:ShippingCarrier", "", NS),
            "tracking": d.findtext("e:ShippingCategory", "", NS),
        })
    return {"ack": ack, "errors": errors, "services": out}


LOG = ROOT / "inserate.csv"


def log_listing(L, res):
    """Hängt jedes Live-Inserat an ebay-agent/inserate.csv an (zum Mitzählen der Gratis-Inserate)."""
    import csv
    new = not LOG.exists()
    with LOG.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        if new:
            w.writerow(["datum", "item_id", "link", "titel", "preis", "menge", "gebuehr_eur"])
        w.writerow([datetime.now(timezone.utc).date().isoformat(), res["item_id"], res["url"], L.get("title"),
                    f"{float(L['price']):.2f}", L.get("quantity", 1), f"{sum(res.get('fees', {}).values()):.2f}"])


def run_revise(R):
    """Ändert ein bestehendes Inserat. R: {"item_id", optional "images", "price", "quantity", "title"}."""
    res = {"item_id": R.get("item_id"), "aenderung": [k for k in ("images", "price", "quantity", "title", "ship_profile") if k in R]}
    try:
        parts = [f"<ItemID>{x(R['item_id'])}</ItemID>"]
        if "title" in R:
            parts.append(f"<Title>{x(R['title'])}</Title>")
        if "price" in R:
            parts.append(f"<StartPrice currencyID=\"EUR\">{float(R['price']):.2f}</StartPrice>")
        if "quantity" in R:
            parts.append(f"<Quantity>{int(R['quantity'])}</Quantity>")
        if "images" in R:
            up = [upload_picture(p) for p in R["images"]]
            res["pictures"] = [{"url": u, "weg": w} for u, w in up]
            parts.append("<PictureDetails>" + "".join(f"<PictureURL>{x(u)}</PictureURL>" for u, _ in up) + "</PictureDetails>")
        if "ship_profile" in R:
            parts.append(shipping_xml(CFG["shipping"][R["ship_profile"]]))
        root, ack, errors = call("ReviseFixedPriceItem", "<Item>" + "".join(parts) + "</Item>")
        res.update({"ack": ack, "errors": errors, "url": f"https://www.ebay.de/itm/{R['item_id']}"})
    except Exception as e:  # noqa: BLE001
        res.update({"ack": "Failure", "errors": [{"severity": "Error", "code": "local", "message": str(e)}]})
    return res


def run_update_shipping(profile="sealed"):
    """Setzt bei allen aktiven Inseraten, deren Inlandsversand zum Profil passt, den Versand neu aus der config."""
    ship = CFG["shipping"][profile]
    active = run_my_listings()["ActiveList"]["items"]
    out = []
    for it in active:
        root, ack, errors = call("GetItem", f"<ItemID>{x(it['item_id'])}</ItemID><DetailLevel>ReturnAll</DetailLevel>")
        dom = root.findtext("e:Item/e:ShippingDetails/e:ShippingServiceOptions/e:ShippingService", "", NS)
        if dom != ship["service"]:
            out.append({"item_id": it["item_id"], "titel": it["titel"], "uebersprungen": dom})
            continue
        r = run_revise({"item_id": it["item_id"], "ship_profile": profile})
        out.append({"item_id": it["item_id"], "titel": it["titel"], "ack": r["ack"],
                    "fehler": [e["message"] for e in r.get("errors", []) if e["severity"] == "Error"]})
    return out


def run_listing(L, mode):
    res = {"sku": L.get("sku"), "title": L.get("title"), "price": L.get("price")}
    try:
        up = [(p, "bestehendes eBay-Bild") if p.startswith("https://") else upload_picture(p) for p in L.get("images", [])]
        pics = [u for u, _ in up]
        res["pictures"] = [{"url": u, "weg": w} for u, w in up]
        callname = "AddFixedPriceItem" if mode == "live" else "VerifyAddFixedPriceItem"
        if L.get("format") == "auction":
            callname = "AddItem" if mode == "live" else "VerifyAddItem"
        root, ack, errors = call(callname, item_xml(L, pics))
        res.update({"ack": ack, "errors": errors, "fees": fees(root)})
        item_id = root.findtext("e:ItemID", "", NS)
        if mode == "live" and item_id:
            res["item_id"] = item_id
            res["url"] = f"https://www.ebay.de/itm/{item_id}"
            log_listing(L, res)
    except Exception as e:  # noqa: BLE001
        res.update({"ack": "Failure", "errors": [{"severity": "Error", "code": "local", "message": str(e)}]})
    return res


def run_watch():
    """Gruppen aus gruppen.json: Inserate derselben Ware. Ist der Bestand verkauft, werden die übrigen beendet."""
    gfile = ROOT / "gruppen.json"
    if not gfile.exists():
        return
    groups = json.loads(gfile.read_text(encoding="utf-8"))
    log_file = ROOT / "ueberwachung.json"
    log = json.loads(log_file.read_text(encoding="utf-8")) if log_file.exists() else []
    changed = False
    for g in groups:
        if g.get("erledigt"):
            continue
        state = {}
        for iid in g["item_ids"]:
            root, ack, errors = call("GetItem", f"<ItemID>{x(iid)}</ItemID>")
            it = root.find("e:Item", NS)
            if it is None:
                continue
            state[iid] = {"status": it.findtext("e:SellingStatus/e:ListingStatus", "", NS),
                          "verkauft": int(it.findtext("e:SellingStatus/e:QuantitySold", "0", NS) or 0)}
        units = g.get("einheiten", {})  # z. B. Case = 4 Boxen, Einzelbox = 1
        sold = sum(v["verkauft"] * int(units.get(iid, 1)) for iid, v in state.items())
        rest = g["bestand"] - sold
        print(f"Gruppe {g['name']}: {sold}/{g['bestand']} verkauft, {state}")
        if 0 < rest and units:
            # Inserate beenden, die mehr Einheiten pro Kauf brauchen, als noch da sind (z. B. Case nach Einzelverkauf)
            ended = []
            for iid, v in state.items():
                if v["status"] == "Active" and int(units.get(iid, 1)) > rest:
                    r = run_end([iid])[iid]
                    ended.append({"item_id": iid, "ack": r["ack"],
                                  "fehler": [e["message"] for e in r["errors"] if e["severity"] == "Error"]})
            if ended:
                log.append({"zeit": datetime.now(timezone.utc).isoformat(timespec="seconds"), "gruppe": g["name"],
                            "verkauft": sold, "rest": rest, "beendet": ended})
                changed = True
        if sold >= g["bestand"]:
            ended = []
            for iid, v in state.items():
                if v["status"] == "Active":
                    r = run_end([iid])[iid]
                    ended.append({"item_id": iid, "ack": r["ack"],
                                  "fehler": [e["message"] for e in r["errors"] if e["severity"] == "Error"]})
            log.append({"zeit": datetime.now(timezone.utc).isoformat(timespec="seconds"), "gruppe": g["name"],
                        "verkauft": sold, "beendet": ended})
            g["erledigt"] = True
            changed = True
    if changed:
        gfile.write_text(json.dumps(groups, ensure_ascii=False, indent=2), encoding="utf-8")
        log_file.write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "watch":
        return run_watch()
    batches = sorted(QUEUE.glob("*.json"))
    if not batches:
        print("Keine Batches in der Warteschlange.")
        return
    RESULTS.mkdir(exist_ok=True)
    DONE.mkdir(exist_ok=True)
    call("GetUser", "")  # legt fest, wie das Token übergeben wird, bevor Bilder hochgeladen werden
    failed = False
    for b in batches:
        data = json.loads(b.read_text(encoding="utf-8"))
        mode = data.get("mode", "verify")
        print(f"== {b.name} ({mode})")
        out = {"batch": b.stem, "mode": mode, "time": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        if mode == "my_listings":
            try:
                out["listings_overview"] = run_my_listings(int(data.get("days", 60)))
            except Exception as e:  # noqa: BLE001
                out["listings_overview"] = {"fehler": str(e)}; failed = True
            print("my_listings ok")
        elif mode == "suggest":
            out["vorschlaege"] = {}
            for q in data.get("queries", []):
                root, ack, errors = call("GetSuggestedCategories", f"<Query>{x(q)}</Query>")
                out["vorschlaege"][q] = [{"id": c.findtext("e:Category/e:CategoryID", "", NS),
                                          "pfad": " > ".join(n.text for n in c.findall("e:Category/e:CategoryParentName", NS)) + " > " + c.findtext("e:Category/e:CategoryName", "", NS),
                                          "prozent": c.findtext("e:PercentItemFound", "", NS)}
                                         for c in root.findall("e:SuggestedCategoryArray/e:SuggestedCategory", NS)][:5]
            print(json.dumps(out["vorschlaege"], ensure_ascii=False)[:3000])
        elif mode == "watch":
            run_watch()
            out["watch"] = "ok"
        elif mode == "end":
            out["end"] = run_end(data.get("item_ids", []))
            print(json.dumps(out["end"], ensure_ascii=False)[:2000])
        elif mode == "orders":
            try:
                out["orders"] = run_orders(data.get("from", "2026-01-01"), data.get("to"))
            except Exception as e:  # noqa: BLE001
                out["orders"] = {"fehler": str(e)}; failed = True
            print(json.dumps({k: v for k, v in out["orders"].items() if k != "bestellungen"}, ensure_ascii=False)[:3000])
        elif mode == "item_lookup":
            try:
                out["items"] = run_item_lookup(data.get("item_ids", []))
            except Exception as e:  # noqa: BLE001
                out["items"] = {"fehler": str(e)}; failed = True
            print(json.dumps(out["items"], ensure_ascii=False)[:3000])
        elif mode == "category_tree":
            try:
                out["tree"] = run_category_tree(data["parent"], data.get("levels", 4), data.get("keywords", []))
            except Exception as e:  # noqa: BLE001
                out["tree"] = {"fehler": str(e)}; failed = True
            print(json.dumps(out["tree"], ensure_ascii=False)[:3000])
        elif mode == "categories":
            try:
                out["categories"] = run_category_search(data.get("queries", []))
            except Exception as e:  # noqa: BLE001
                out["categories"] = {"fehler": str(e)}
                failed = True
            print(json.dumps(out["categories"], ensure_ascii=False, indent=1))
        elif mode == "ship_locations":
            root, ack, errors = call("GeteBayDetails", "<DetailName>ShippingLocationDetails</DetailName>")
            out["orte"] = [{"code": d.findtext("e:ShippingLocation", "", NS), "name": d.findtext("e:Description", "", NS)}
                           for d in root.findall("e:ShippingLocationDetails", NS)]
            print(json.dumps(out["orte"], ensure_ascii=False))
        elif mode == "update_shipping":
            out["ergebnis"] = run_update_shipping(data.get("profile", "sealed"))
            for r in out["ergebnis"]:
                print(f"- {r.get('ack', 'skip'):8} {r['item_id']} {r['titel'][:50]}")
                failed |= r.get("ack", "Success") not in ("Success", "Warning")
        elif mode == "revise":
            out["revisions"] = []
            for R in data.get("revisions", []):
                r = run_revise(R)
                out["revisions"].append(r)
                print(f"- {r['ack']:8} {r.get('url')}")
                failed |= r["ack"] not in ("Success", "Warning")
        elif mode == "shipping":
            out["shipping"] = run_shipping_list()
            print(f"{len(out['shipping']['services'])} Versandarten")
        elif mode == "check":
            out["check"] = run_check()
            print(json.dumps(out["check"], ensure_ascii=False, indent=1))
            failed |= out["check"]["ack"] not in ("Success", "Warning")
        else:
            out["listings"] = []
            for L in data.get("listings", []):
                r = run_listing(L, mode)
                out["listings"].append(r)
                print(f"- {r['ack']:8} {r.get('title')}  {r.get('url', '')}")
                for e in r.get("errors", []):
                    print(f"    {e['severity']} {e['code']}: {e['message']}")
                failed |= r["ack"] not in ("Success", "Warning")
        (RESULTS / f"{b.stem}.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        shutil.move(str(b), str(DONE / b.name))
        img_dir = QUEUE / b.stem
        if img_dir.is_dir():
            shutil.move(str(img_dir), str(DONE / b.stem))
    if failed:
        print("Mindestens ein Eintrag ist fehlgeschlagen, Details in ebay-agent/results/.")


if __name__ == "__main__":
    sys.exit(main())
