"""La Voix du Ch'Nord : l'actualité France et International, réunie à partir des flux RSS des journaux.

    python3 server.py                -> essai sur cet ordinateur (http://localhost:8001)
    python3 server.py --export site  -> fabrique la version en ligne dans le dossier « site »

Aucun texte n'est inventé ni réécrit : le résumé d'un sujet réunit les présentations que plusieurs
journaux publient eux-mêmes dans leurs flux, chacune signée et reliée à son article.
"""
import html
import json
import math
import os
import re
import shutil
import ssl
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = 8001
CACHE_SECONDS = 600
HERE = Path(__file__).parent
STATIC = {"index.html": "text/html; charset=utf-8", "sw.js": "text/javascript; charset=utf-8", "icon.png": "image/png"}

LM = "https://www.lemonde.fr/{}/rss_full.xml"
FI = "https://www.francetvinfo.fr/{}.rss"
FIG = "https://www.lefigaro.fr/rss/figaro_{}.xml"
RFI = "https://www.rfi.fr/fr/{}/rss"
F24 = "https://www.france24.com/fr/{}/rss"
FR, INT = "France", "International"
ECO, GEO, CUL = "Économie", "Géopolitique", "Culture"

# (journal, zone, thème, flux). None : décidé d'après les mots de l'article.
FEEDS = [
    ("Le Monde", None, None, "https://www.lemonde.fr/rss/une.xml"),
    ("Le Monde", INT, None, LM.format("international")),
    ("Le Monde", INT, None, LM.format("europe")),
    ("Le Monde", INT, GEO, LM.format("geopolitique")),
    ("Le Monde", FR, None, LM.format("politique")),
    ("Le Monde", FR, None, LM.format("societe")),
    ("Le Monde", None, ECO, LM.format("economie")),
    ("Le Monde", None, CUL, LM.format("culture")),
    ("Le Monde", None, None, LM.format("planete")),
    ("franceinfo", None, None, "https://www.francetvinfo.fr/titres.rss"),
    ("franceinfo", INT, None, FI.format("monde")),
    ("franceinfo", None, CUL, FI.format("culture")),
    ("franceinfo", None, ECO, FI.format("economie")),
    ("RFI", INT, None, RFI.format("monde")),
    ("RFI", FR, None, RFI.format("france")),
    ("RFI", None, CUL, RFI.format("culture")),
    ("France 24", None, None, "https://www.france24.com/fr/rss"),
    ("France 24", None, ECO, F24.format("%C3%A9co-tech")),
    ("France 24", None, CUL, F24.format("culture")),
    ("Le Figaro", INT, None, FIG.format("international")),
    ("Le Figaro", FR, None, FIG.format("politique")),
    ("Le Figaro", None, ECO, FIG.format("economie")),
    ("Le Figaro", None, CUL, FIG.format("culture")),
    ("Courrier international", INT, None, "https://www.courrierinternational.com/feed/all/rss.xml"),
    ("Libération", None, None, "https://www.liberation.fr/arc/outboundfeeds/rss-all/?outputType=xml"),
    ("La Croix", None, None, "https://www.la-croix.com/feeds/rss/site.xml"),
    ("20 Minutes", None, None, "https://www.20minutes.fr/feeds/rss-une.xml"),
    ("Ouest-France", None, None, "https://www.ouest-france.fr/rss/une"),
    ("Euronews", None, None, "https://fr.euronews.com/rss"),
]
HOURS = 48           # âge maximum d'un article
WORDS = 300          # longueur visée d'un résumé
SAME = 0.3           # ressemblance à partir de laquelle deux articles parlent du même sujet
JOIN = 0.4           # même chose entre deux groupes déjà formés
DAILY = 20
DAILY_THEMES = {GEO: 6, ECO: 5, CUL: 4, None: 5}
WEEK, WEEK_SIZE = 7, 20
WEEK_THEMES = {GEO: 7, ECO: 5, CUL: 4, None: 6}
MAX_CARDS = 160

NOISE = re.compile(
    r"horoscope|mots croisés|sudoku|quiz|podcast|newsletter|\bdirect\b|^vid[ée]o|code promo|bons? plans?|soldes|"
    r"comparatif|meilleurs? (?:matelas|aspirateur|casque|smartphone)|ligue (?:1|2|des champions)|\brugby\b|football|"
    r"\bpsg\b|biathlon|\bski\b|tennis|\bnba\b|formule 1|mercato|cyclisme|top 14|handball|\bfoot\b|\bbasket|jeux olympiques|"
    r"coupe (?:du monde|d.afrique|de france)|programme tv|loto\b|météo|recette", re.I)
SPORT = re.compile(r"/(?:sports?|football|jeux|bons-plans|guides-d-achat|m-styles|shopping|horoscope)/", re.I)
GEOPOLITICS = re.compile(
    r"guerre|otan\b|\bonu\b|diplomat|sanctions?\b|missile|frappe|cessez-le-feu|trêve|armée|militaire|nucléaire iranien|"
    r"kremlin|poutine|zelensky|ukrain|russi|\bgaza\b|isra[eë]l|hamas|hezbollah|\biran|syrie|liban|ta[iï]wan|pékin|xi jinping|"
    r"maison blanche|trump|bruxelles|union européenne|commission européenne|souveraineté|frontière|ambassad|sommet|traité|"
    r"coup d.état|junte|drones?\b|défense européenne|droits de douane|venezuela|soudan|sahel|\bmali\b|groenland", re.I)
ECONOMY = re.compile(
    r"économi|inflation|budget|entreprise|\bpib\b|croissance|emploi|chômage|salaires?\b|bourse|\bbce\b|industri|usine|"
    r"licenciement|impôt|fiscal|\btaxe|dette|pouvoir d.achat|commerce|droits de douane|milliards", re.I)
CULTURE = re.compile(
    r"cinéma|\bfilm|\bmusée|exposition|théâtre|roman\b|écrivain|festival|concert|chanteu|album|opéra|"
    r"littéra|patrimoine|artiste|peintre|réalisat|acteur|actrice|\blivre|netflix|\bsérie\b", re.I)
ABROAD = re.compile(
    r"états-unis|américain|washington|trump|\bchin(?:e|ois)|pékin|russ(?:e|ie)|moscou|ukrain|kiev|allema(?:gne|nd)|berlin|"
    r"royaume-uni|britanni|londres|espagn|madrid|itali|\brome\b|vatican|\bpape\b|japon|tokyo|\binde\b|\bindien|pakistan|"
    r"isra[eë]l|gaza|palestin|\biran|\birak|syrie|liban|yémen|arabie|qatar|émirats|dubaï|afghan|turquie|turc|"
    r"afri(?:que|cain)|congo|kinshasa|rwanda|nigeria|kenya|éthiopie|soudan|\bmali\b|niger\b|burkina|sénégal|cameroun|"
    r"côte d.ivoire|madagascar|maroc|algéri|tunisi|libye|égypt|brésil|mexi(?:que|cain)|argentin|colombi|venezuela|chili\b|"
    r"pérou|cuba|haïti|canad|québec|belg|bruxelles|suisse|genève|pays-bas|néerland|autrich|pologne|polonais|hongr|roumain|"
    r"roumanie|bulgar|serbie|kosovo|grèce|\bgrecs?\b|portug|irland|finland|suède|suédois|norv[eè]g|danemark|danois|groenland|"
    r"islande|estonie|lettonie|lituanie|moldavie|géorgie|arméni|azerba|kazakh|corée|coréen|ta[iï]wan|vietnam|thaïland|"
    r"cambodge|birman|philippin|indonési|malaisie|singapour|hong kong|australi|nouvelle-zélande|bangladesh|népal|"
    r"new york|hollywood|\bonu\b|\botan\b", re.I)
AT_HOME = re.compile(
    r"\bfrance\b|français|paris\b|macron|matignon|assemblée nationale|sénat|premier ministre|\brn\b|\blfi\b|"
    r"marseille|lyon\b|lille\b|toulouse|bordeaux|nantes|strasbourg|élysée|insee", re.I)
STOP = set("""a afin ai ainsi alors annee annees ans apres as au aucun aussi autre autres aux avait avant avec avoir ayant beaucoup
bien c car ce ceci cela celle celui cent ces cet cette ceux chez ci cinq comme comment contre d dans de debut depuis des deux
devant dit dix doit donc dont du elle elles en encore enfin entre er est et etaient etait etat ete etre eu eux face faire fait
faut fin fois font france francais francaise francaises grand grande grands heures hier hors huit il ils j jamais jeudi jour journee
jours jusqu juste l la laquelle le lequel les leur leurs lors lundi lui m ma mais mardi me meme memes mercredi mes millions milliards
mise mis mois moins mon monde moyen n ne neuf ni nombre non nos notre nous nouveau nouvel nouvelle nouvelles on ont onze or ou parmi
par partir pas pays pendant peu peut peuvent plus plusieurs pour pourquoi pourrait pourtant premier premiere pres pris prix propos
publie qu quand quatre que quel quelle quelles quelques qui quoi quinze rien s sa samedi sans se selon semaine semaines sept sera
serait ses si six soir son sont sous sur t tandis tant tel tous tout toute toutes tres trois trop un une va vendredi ver vers veut vie
vient ville voir vos votre vous y dimanche decembre janvier fevrier mars avril mai juin juillet aout septembre octobre novembre noel
ministre president gouvernement article lire decouvrez estime explique affirme annonce annoncé hommes homme femme femmes personnes
environ notamment entreprise groupe histoire chaque ici 2025 2026 2027 deuxieme dernier derniere derniers temps toujours reste place
moment part fil actualite retour""".split())

_cache = {}


def certificates():
    """Python installé depuis python.org ne lit pas les certificats du Mac : on les lui donne."""
    context = ssl.create_default_context()
    keychain = "/System/Library/Keychains/SystemRootCertificates.keychain"
    if Path(keychain).exists():
        found = subprocess.run(["security", "find-certificate", "-a", "-p", keychain], capture_output=True, text=True)
        if found.stdout:
            context.load_verify_locations(cadata=found.stdout)
    return context


_ssl = certificates()


def clean(text, limit=1400):
    text = html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(text or "")))
    text = " ".join(text.split())
    text = re.sub(r"\s*(?:\[…\]|\[\.\.\.\]|Lire la suite.*|Continue reading\.*)$", "", text)
    text = re.sub(r"« ?", "«\u00a0", re.sub(r" ([»:;?!])", "\u00a0\\1", text))  # pas de guillemet seul en bout de ligne
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def web_url(url):
    url = (url or "").strip()
    return url if url.startswith(("https://", "http://")) else ""


def image_of(item):
    """La plus grande image proposée par le flux, à une taille adaptée au téléphone."""
    best, width = "", -1
    for el in item.iter():
        if el.tag.rsplit("}", 1)[-1] not in ("content", "thumbnail", "enclosure") or not web_url(el.get("url")):
            continue
        if el.get("type", "image").split("/")[0] != "image" or el.get("medium", "image") != "image":
            continue
        size = int(el.get("width")) if (el.get("width") or "").isdigit() else 0
        if size > width:
            best, width = web_url(el.get("url")), size
    best = re.sub(r"(img\.lemde\.fr/.+)/644/322/", r"\1/1280/640/", best)
    return re.sub(r"(i\.f1g\.fr/media/cms)/3000x\d+_crop/", r"\1/1200x800_crop/", best)


def timestamp(item):
    for tag in ("pubDate", "{http://purl.org/dc/elements/1.1/}date"):
        try:
            return parsedate_to_datetime(item.findtext(tag)).timestamp()
        except (TypeError, ValueError):
            pass
    return 0


def fetch(feed):
    source, zone, theme, url = feed
    cached = _cache.get(url)
    if cached and time.time() - cached[0] < CACHE_SECONDS:
        return cached[1]
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (RSS reader)"})
        with urllib.request.urlopen(request, timeout=10, context=_ssl) as response:
            root = ET.fromstring(response.read())
    except Exception as error:
        print(f"Flux indisponible {source} : {error}")
        return cached[1] if cached else []
    articles = []
    for item in root.iter("item"):
        article = {"source": source, "zone": zone, "theme": theme, "title": clean(item.findtext("title"), 220),
                   "text": clean(item.findtext("description")), "link": web_url(item.findtext("link")),
                   "image": image_of(item), "date": timestamp(item)}
        if article["title"] and article["link"]:
            articles.append(article)
    _cache[url] = (time.time(), articles)
    return articles


def label(article):
    """Complète la zone et le thème quand le flux ne les donne pas."""
    text = f"{article['title']} {article['text']}"
    zone, theme = article["zone"], article["theme"]
    if not zone:
        zone = INT if len(ABROAD.findall(text)) > len(AT_HOME.findall(text)) else FR
    if not theme:
        path = article["link"].lower()
        if CULTURE.search(article["title"]) or "/culture" in path:
            theme = CUL
        elif zone == INT and GEOPOLITICS.search(text):
            theme = GEO
        elif "/economie" in path or len(ECONOMY.findall(text)) >= 2:
            theme = ECO
    return zone, theme


def tokens(text):
    text = unicodedata.normalize("NFD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return [w[:7] for w in re.findall(r"[a-z0-9]{3,}", text) if w not in STOP]


def vectors(articles):
    """Chaque article devient un vecteur de mots ; les mots rares comptent davantage, ceux du titre aussi."""
    bags = [Counter(tokens(a["text"])) + Counter(tokens(a["title"]) * 2) for a in articles]
    spread = Counter(w for bag in bags for w in bag)
    for article, bag in zip(articles, bags):
        v = {w: (1 + math.log(n)) * math.log(len(articles) / spread[w]) for w, n in bag.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1
        article["_v"] = {w: x / norm for w, x in v.items()}


def alike(a, b):
    if len(b) < len(a):
        a, b = b, a
    return sum(x * b.get(w, 0) for w, x in a.items())


def group(articles):
    """Rassemble les articles sur un même sujet : ressemblance moyenne avec ceux déjà réunis."""
    stories = []
    for article in articles:
        best, home = SAME, None
        for story in stories:
            likeness = [alike(article["_v"], other["_v"]) for other in story]
            mean = sum(sorted(likeness, reverse=True)[:4]) / min(4, len(likeness))
            if mean > best:
                best, home = mean, story
        if home:
            home.append(article)
        else:
            stories.append([article])
    # Deuxième passage : deux groupes nés séparément peuvent raconter la même histoire.
    centers = [center(s) for s in stories]
    merged = True
    while merged:
        merged = False
        for i in range(len(stories)):
            for j in range(len(stories) - 1, i, -1):
                if len(stories[i]) + len(stories[j]) > 2 and alike(centers[i], centers[j]) > JOIN:
                    stories[i] += stories.pop(j)
                    centers.pop(j)
                    centers[i], merged = center(stories[i]), True
    return stories


def center(story):
    total = Counter()
    for article in story:
        total.update(article["_v"])
    norm = math.sqrt(sum(x * x for x in total.values())) or 1
    return {w: x / norm for w, x in total.items()}


def digest(story, lead):
    """Le résumé : un passage par journal, sans répétition, jusqu'à la longueur visée."""
    first = [lead] + sorted((a for a in story if a is not lead), key=lambda a: (a["source"] != "Le Monde", -len(a["text"])))
    order, seen = [], set()
    for article in first:  # d'abord un passage de chaque journal, ensuite les autres
        order.append((article["source"] in seen, article))
        seen.add(article["source"])
    order = [a for _, a in sorted(order, key=lambda pair: pair[0])]
    parts, words, known = [], 0, []
    for article in order:
        text = article["text"]
        size, bag = len(text.split()), set(tokens(text))
        if size < 8 or any(len(bag & k) > .65 * min(len(bag), len(k)) for k in known if bag and k):
            continue  # vide, ou même dépêche reprise ailleurs
        if parts and words + size > WORDS * 1.15:
            continue
        parts.append({"source": article["source"], "text": text, "title": article["title"], "link": article["link"]})
        known.append(bag)
        words += size
    return parts, words


def card(story, now):
    newest = max(a["date"] for a in story)
    sources = {a["source"] for a in story}
    # Le Monde ouvre le sujet quand il le couvre ; sinon, le texte le plus complet.
    lead = max(story, key=lambda a: (a["source"] == "Le Monde", bool(a["image"]), len(a["text"])))
    photo = lead if lead["image"] else next((a for a in story if a["image"]), None)
    labels = [label(a) for a in story]
    # Un flux « international » ou « politique » est plus sûr que les mots : il compte double.
    zone = Counter(z for (z, _), a in zip(labels, story) for _ in range(2 if a["zone"] else 1)).most_common(1)[0][0]
    themes = Counter(t for _, t in labels if t).most_common(1)
    theme = themes[0][0] if themes and themes[0][1] * 2 >= len(story) else None
    parts, words = digest(story, lead)
    weight = 2.2 * (len(sources) - 1) + 1.5 * ("Le Monde" in sources) + min(words, WORDS) / 60 + .5 * bool(photo)
    return {"title": lead["title"], "source": lead["source"], "link": lead["link"], "date": newest, "zone": zone, "theme": theme,
            "image": photo["image"] if photo else "", "credit": photo["source"] if photo and photo is not lead else "",
            "parts": parts, "words": words, "papers": len(sources), "weight": round(weight, 2),
            "score": round(weight - (now - newest) / 3600 / 9, 2), "links": [a["link"] for a in story][:40]}


def choose(cards, quotas, size, key):
    """Les plus importants, avec un maximum par thème pour garder une édition variée."""
    left, chosen, rest = dict(quotas), [], []
    for c in sorted(cards, key=lambda c: -c[key]):
        if left[c["theme"]] > 0:
            left[c["theme"]] -= 1
            chosen.append(c)
        else:
            rest.append(c)
    chosen = (chosen + rest)[:size]
    return sorted(chosen, key=lambda c: -c[key])


def mix(cards):
    """Évite deux cartes de suite sur le même thème quand c'est possible."""
    cards, ordered = list(cards), []
    while cards:
        last = ordered[-1]["theme"] if ordered else 0
        ordered.append(cards.pop(next((i for i, c in enumerate(cards[:5]) if c["theme"] != last), 0)))
    return ordered


def edition(archive=()):
    """Les sujets du jour et ceux de la semaine. `archive` : grands sujets des jours précédents."""
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(fetch, FEEDS))
    now, seen, kept = time.time(), {}, []
    for article in (a for r in results for a in r):
        key = article["link"].split("?")[0].split("#")[0]
        if key in seen:  # même article dans deux flux : on garde les indications des deux
            for field in ("zone", "theme"):
                seen[key][field] = seen[key][field] or article[field]
            continue
        if NOISE.search(article["title"]) or SPORT.search(key) or not 0 <= now - article["date"] < HOURS * 3600:
            continue
        seen[key] = article = dict(article)
        kept.append(article)
    kept.sort(key=lambda a: -a["date"])
    vectors(kept)
    cards = [c for c in (card(s, now) for s in group(kept)) if c["parts"]]
    cards.sort(key=lambda c: -c["score"])
    today = mix(choose(cards, DAILY_THEMES, DAILY, "score"))

    # La semaine : un sujet qui continue remplace sa version des jours précédents, avec son importance maximale.
    fresh = {link: c for c in cards for link in c["links"]}
    pool_ = {id(c): c for c in cards if c["papers"] > 1}
    for old in archive:
        same = next((fresh[l] for l in old["links"] if l in fresh), None)
        if same:
            same["weight"] = max(same["weight"], old["weight"])
            pool_[id(same)] = same
        elif now - old["date"] < WEEK * 86400:
            pool_[id(old)] = old
    week = choose(pool_.values(), WEEK_THEMES, WEEK_SIZE, "weight")
    keep = sorted(pool_.values(), key=lambda c: -c["weight"])[:180]

    shown = {c["link"]: c for c in cards[:MAX_CARDS] + today + week}
    public = [{k: v for k, v in c.items() if k not in ("links", "weight", "score")} for c in shown.values()]
    news = {"daily": [c["link"] for c in today], "week": [c["link"] for c in week],
            "now": [c["link"] for c in cards[:MAX_CARDS]], "cards": public, "time": now}
    return news, keep


def saved_stories(folder):
    """L'archive de la publication précédente : sur GitHub, relue sur le site ; sinon, dans le dossier."""
    repository = os.environ.get("GITHUB_REPOSITORY")
    if not repository:
        path = folder / "archive.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    owner, name = repository.split("/")
    url = f"https://{owner}.github.io/{name}/archive.json?t={int(time.time())}"
    for _ in range(3):
        try:
            with urllib.request.urlopen(url, timeout=15, context=_ssl) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            if error.code == 404:  # toute première publication
                return []
            print("Archive illisible :", error)
        except (OSError, ValueError) as error:
            print("Archive illisible :", error)
        time.sleep(3)
    sys.exit("Archive de la semaine injoignable : la version en ligne précédente est conservée.")


def export(folder):
    news, keep = edition(saved_stories(folder))
    if len(news["daily"]) < 8:
        sys.exit("Trop peu d'articles reçus : la version en ligne précédente est conservée.")
    folder.mkdir(parents=True, exist_ok=True)
    for name in STATIC:
        if (HERE / name).exists():
            shutil.copy(HERE / name, folder / name)
    for name, content in (("news.json", news), ("archive.json", keep)):
        (folder / name).write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    print(f"{len(news['cards'])} sujets exportés, dont {len(news['daily'])} à la une et {len(news['week'])} dans la semaine.")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        name = self.path.partition("?")[0].lstrip("/") or "index.html"
        if name == "news.json":
            kind, body = "application/json; charset=utf-8", json.dumps(edition()[0], ensure_ascii=False).encode()
        elif name in STATIC:
            kind, body = STATIC[name], (HERE / name).read_bytes()
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    if "--export" in sys.argv:
        export(Path(sys.argv[sys.argv.index("--export") + 1]))
    else:
        print(f"http://localhost:{PORT}")
        ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
