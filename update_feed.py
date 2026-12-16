#!/usr/bin/env python3
"""Fresh films for the app, built from free sources only:
  * Wikidata (CC0): films released in the last two years, cast, director, awards, scores, names in en / ru / hy
  * Wikimedia Pageviews API (CC0): how often the film's Wikipedia article was opened lately = what people watch now

Writes feed/films.json. The app downloads that file at launch and adds the films it does not have yet.
Only the standard library is used, so the script runs as is on a scheduler.
Tools/sync_feed_repo.sh copies it into the separate public repository that publishes the feed.

    python3 Tools/update_feed.py            # writes feed/films.json
"""
import re
import datetime, json, os, sys, time, urllib.parse, urllib.request, urllib.error

UA = "KinomanFeedBuilder/1.0 (film quiz app; scheduled data build)"
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
# Inside the game's project the script reads the app's own database. In the separate feed repository it sits next
# to known.json (only the ids of the films and actors the app has) and writes films.json beside itself.
STANDALONE = os.path.exists(os.path.join(HERE, "known.json"))
BUNDLED = os.path.join(HERE, "known.json") if STANDALONE else os.path.join(ROOT, "Kinoman", "Resources", "kinoman.json")
OUT = os.path.join(HERE, "films.json") if STANDALONE else os.path.join(ROOT, "feed", "films.json")
LANGS = ["en", "ru", "hy"]
MONTHS = 24          # how far back a film still counts as new
KEEP = 150           # films in the feed, the most viewed first
MIN_STARS = 3        # a question needs actors whose photos the app already has

GENRES = [("comedy", ["comedy"]), ("drama", ["drama"]), ("action", ["action"]), ("thriller", ["thriller"]),
          ("horror", ["horror"]), ("scifi", ["science fiction"]), ("fantasy", ["fantasy"]), ("romance", ["romance", "romantic"]),
          ("crime", ["crime", "gangster", "heist"]), ("adventure", ["adventure"]), ("mystery", ["mystery", "detective"]),
          ("history", ["histor", "period"]), ("war", ["war"]), ("biography", ["biograph"]), ("musical", ["musical"]),
          ("family", ["family", "children"]), ("western", ["western"])]
COUNTRIES = {"Q30": "us", "Q145": "gb", "Q142": "fr", "Q38": "it", "Q17": "jp", "Q183": "de", "Q159": "ru", "Q668": "in",
             "Q29": "es", "Q148": "cn", "Q16": "ca", "Q408": "au"}
MAJOR = {"Q179808": "palme", "Q209459": "lion", "Q154590": "bear"}

def get(url, data=None, accept=None, tries=6):
    headers = {"User-Agent": UA}
    if accept: headers["Accept"] = accept
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=90) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404: return None
            time.sleep(int(e.headers.get("retry-after") or 2) + 2 * i if e.code == 429 else 3 * (i + 1))
        except Exception:
            time.sleep(3 * (i + 1))
    return None

def sparql(q):
    raw = get("https://query.wikidata.org/sparql", data=urllib.parse.urlencode({"query": q}).encode(),
              accept="application/sparql-results+json")
    if raw is None: raise SystemExit("Wikidata did not answer")
    return json.loads(raw)["results"]["bindings"]

def qid(u): return u.rsplit("/", 1)[1]

def entities(ids, props):
    """wbgetentities in batches of 50."""
    out = {}
    for i in range(0, len(ids), 50):
        u = "https://www.wikidata.org/w/api.php?" + urllib.parse.urlencode(dict(action="wbgetentities",
            ids="|".join(ids[i:i + 50]), props=props, languages="|".join(LANGS), sitefilter="enwiki", format="json"))
        raw = get(u)
        if raw: out.update(json.loads(raw).get("entities", {}))
        time.sleep(0.2)
    return out

def values(entity, prop):
    """Item ids of a property, in the order of the statements (cast is listed in billing order)."""
    out = []
    for st in entity.get("claims", {}).get(prop, []):
        v = st["mainsnak"].get("datavalue", {}).get("value")
        if isinstance(v, dict) and v.get("id") and v["id"] not in out: out.append(v["id"])
    return out

def names(entity):
    return {l: entity["labels"][l]["value"] for l in LANGS if l in entity.get("labels", {})}

def checked_names(t, article):
    """Wikidata labels are sometimes wrong where the Wikipedia article is right: the item of "Jailer 2" was
    labelled "Jailer 3", so the app showed the second film's poster under the third's name. When the numbers
    in the English label and in the article title differ, the article title wins (its "(2026 film)" part dropped).
    Other differences ("Juror #2" / "Juror No. 2") are left alone: there the label is the real title."""
    clean = re.sub(r"\s*\([^)]*\)$", "", article or "")
    if clean and t.get("en") and re.findall(r"\d+", clean) != re.findall(r"\d+", t["en"]):
        right = re.findall(r"\d+", clean)
        # a label in another language carrying the same wrong number goes too: the app falls back to English
        t = {l: v for l, v in t.items() if l == "en" or re.findall(r"\d+", v) == right}
        t["en"] = clean
    return t

def number(s):
    try: return float(str(s).replace(",", "."))
    except ValueError: return None

def scores(entity):
    """Critics' scores written on the film item: who gave it (P447) and the value (P444)."""
    out = {}
    for st in entity.get("claims", {}).get("P444", []):
        val = st["mainsnak"].get("datavalue", {}).get("value")
        by = [q["datavalue"]["value"]["id"] for q in st.get("qualifiers", {}).get("P447", []) if "datavalue" in q]
        method = [q["datavalue"]["value"]["id"] for q in st.get("qualifiers", {}).get("P459", []) if "datavalue" in q]
        if not isinstance(val, str) or not by: continue
        val = val.strip()
        if by[0] == "Q105584" and val.endswith("%") and (not method or "Q108403393" in method):
            n = number(val[:-1])
            if n is not None and 0 <= n <= 100: out["rt"] = max(1, int(n))
        elif by[0] == "Q150248" and val.endswith("/100"):
            n = number(val[:-4])
            if n is not None and 0 <= n <= 100: out["mc"] = max(1, int(n))
        elif by[0] == "Q37312" and val.endswith("/10"):
            n = number(val[:-3])
            if n is not None and 1 <= n <= 10: out["im"] = "%.1f" % n
    return out

def views(title, days=30):
    """How many times people opened the article in the last `days` days."""
    end = datetime.date.today() - datetime.timedelta(days=2)
    start = end - datetime.timedelta(days=days)
    u = ("https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia/all-access/user/%s/daily/%s/%s"
         % (urllib.parse.quote(title.replace(" ", "_"), safe=""), start.strftime("%Y%m%d"), end.strftime("%Y%m%d")))
    raw = get(u, tries=3)
    return sum(x["views"] for x in json.loads(raw).get("items", [])) if raw else 0

def posters(titles):
    """Poster shown in the English Wikipedia article (not a free image, the app only links to it)."""
    out, list_ = {}, list(titles)
    for i in range(0, len(list_), 50):
        body = urllib.parse.urlencode(dict(action="query", titles="|".join(list_[i:i + 50]), prop="pageimages",
            pilicense="any", pithumbsize=500, format="json")).encode()
        raw = get("https://en.wikipedia.org/w/api.php", data=body)
        if not raw: continue
        d = json.loads(raw).get("query", {})
        norm = {n["to"]: n["from"] for n in d.get("normalized", [])}
        for p in d.get("pages", {}).values():
            t = norm.get(p.get("title"), p.get("title")); th = p.get("thumbnail")
            if t in titles and th and th["height"] > th["width"]: out[t] = th["source"].split("?")[0]
        time.sleep(0.2)
    return out

def main():
    bundled = json.load(open(BUNDLED))
    ident = lambda x: x if isinstance(x, str) else x["id"]
    have = {ident(f) for f in bundled["films"]}
    known = {ident(a) for a in bundled["actors"]}         # actors whose photos are inside the app
    today = datetime.date.today()
    since = today - datetime.timedelta(days=30 * MONTHS)

    # 1. films released lately that have an English Wikipedia article and a cast
    rows = []
    step = datetime.timedelta(days=120)                   # short windows keep each query well under the time limit
    a = since
    while a <= today:
        b = min(a + step, today + datetime.timedelta(days=1))
        rows += sparql("""SELECT DISTINCT ?f ?actor WHERE {
            ?f wdt:P31 wd:Q11424 ; wdt:P577 ?d ; wdt:P161 ?actor .
            FILTER(?d >= "%sT00:00:00Z"^^xsd:dateTime && ?d < "%sT00:00:00Z"^^xsd:dateTime)
            ?page schema:about ?f ; schema:isPartOf <https://en.wikipedia.org/> . }""" % (a.isoformat(), b.isoformat()))
        print("released", a, "…", b, "rows", len(rows), flush=True)
        a = b; time.sleep(1)
    cast = {}
    for r in rows: cast.setdefault(qid(r["f"]["value"]), set()).add(qid(r["actor"]["value"]))
    fresh = [f for f, c in cast.items() if f not in have and len(c & known) >= MIN_STARS]
    print("new films", len(cast), "with %d known actors" % MIN_STARS, len(fresh), flush=True)

    # 2. everything about them in one pass
    ents = entities(fresh, "claims|labels|sitelinks")
    films = []
    for q in fresh:
        e = ents.get(q)
        if not e: continue
        t = names(e)
        title = e.get("sitelinks", {}).get("enwiki", {}).get("title")
        if "en" not in t or not title: continue
        t = checked_names(t, title)
        billed = [x for x in values(e, "P161") if x in known]
        if len(billed) < MIN_STARS: continue
        dates = [st["mainsnak"]["datavalue"]["value"]["time"] for st in e["claims"].get("P577", []) if "datavalue" in st["mainsnak"]]
        year = min(int(d[1:5]) for d in dates) if dates else today.year
        if min((d[1:11] for d in dates), default="9999") > today.isoformat(): continue      # not out yet
        # an old film shown again (anniversary re-release) is not a new one; a festival premiere a year earlier is fine
        if dates and min(d[1:11] for d in dates) < (since - datetime.timedelta(days=365)).isoformat(): continue
        imdb = [st["mainsnak"]["datavalue"]["value"] for st in e["claims"].get("P345", []) if "datavalue" in st["mainsnak"]]
        mins = [number(st["mainsnak"]["datavalue"]["value"]["amount"]) for st in e["claims"].get("P2047", []) if "datavalue" in st["mainsnak"]]
        mins = [m for m in mins if m and 30 < m < 400]
        films.append(dict(id=q, imdb=imdb[0] if imdb else "", y=year, t=t, title=title, stars=billed[:6], cast=billed,
                          genres=values(e, "P136"), countries=values(e, "P495"), directors=values(e, "P57")[:2],
                          awards=values(e, "P166"), r=int(round(mins[0])) if mins else 0, **scores(e)))

    # 3. what people watch now: views of the Wikipedia article
    for i, f in enumerate(films):
        f["pv"] = views(f["title"])
        if i % 25 == 0: print("views", i, "/", len(films), flush=True)
        time.sleep(0.05)
    films.sort(key=lambda f: -f["pv"])
    films = films[:KEEP]

    # 4. names of directors, genres and awards; posters
    refs = sorted({x for f in films for k in ("genres", "directors", "awards") for x in f[k]})
    ref = {q: names(e) for q, e in entities(refs, "labels").items()}
    art = posters({f["title"] for f in films})
    out, award_names = [], {}
    for f in films:
        g = []
        for x in f["genres"]:
            name = ref.get(x, {}).get("en", "").lower()
            for key, words in GENRES:
                if key not in g and any(w in name for w in words): g.append(key)
        c = []
        for x in f["countries"]:
            if COUNTRIES.get(x) and COUNTRIES[x] not in c: c.append(COUNTRIES[x])
        oa, aw, sets = [], {}, {}
        for x in f["awards"]:
            name = ref.get(x, {}).get("en", "")
            if name.startswith("Academy Award for"): oa.append(x); award_names[x] = ref[x]
            elif x in MAJOR: aw[MAJOR[x]] = 1
            else:
                for key, word in (("globe", "Golden Globe Award for"), ("bafta", "BAFTA Award for"), ("cesar", "César Award for")):
                    if name.startswith(word): sets.setdefault(key, set()).add(x)
        for k, s in sets.items(): aw[k] = len(s)
        info = {}
        d = [ref[x] for x in f["directors"] if ref.get(x, {}).get("en")]
        if d: info["d"] = {l: ", ".join(p.get(l) or p["en"] for p in d) for l in LANGS}
        for k in ("r", "rt", "mc", "im"):
            if f.get(k): info[k] = f[k]
        if oa: info["oa"] = oa
        if aw: info["aw"] = aw
        out.append(dict(id=f["id"], imdb=f["imdb"], y=f["y"], t=f["t"], u=art.get(f["title"], ""), g=g, c=c,
                        o=2 if "Q102427" in oa else 1 if oa else 0, stars=f["stars"], cast=f["cast"], i=info, pv=f["pv"]))

    if len(out) < 10: raise SystemExit("only %d films found, the old feed is kept" % len(out))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(dict(version=1, updated=today.isoformat(), films=out, awards=award_names), open(OUT, "w"),
              ensure_ascii=False, separators=(",", ":"))
    print("feed:", len(out), "films, posters", sum(1 for f in out if f["u"]), "→", os.path.relpath(OUT, HERE if STANDALONE else ROOT))
    for f in out[:10]: print("  %7d  %s (%d)" % (f["pv"], f["t"]["en"], f["y"]))

if __name__ == "__main__":
    main()
