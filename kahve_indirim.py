"""Finds current discounts at Turkish coffee roasters and writes rapor.html.

Looks in three places: promo text on each roaster's homepage, old/new prices
(catches sales that are only announced in a picture), and recent forum posts.
Uses only what comes with Python. Edit kavurucular.txt to change the roasters.
"""
import datetime as dt
import html
import json
import os
import re
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
TODAY = dt.date.today()
FORUM_DAYS = 30
UA = "kahve-indirim/1.0 (personal coffee price checker)"
FORUM_FILE = HERE / "forum.json"  # forum findings for the website; the forums refuse GitHub's servers
MEMBERS = "forum / site members"
NEWS = {"KN": "https://www.kahveler.net", "KK": "https://www.kahvekulubu.net"}
MONTHS = {m: i for i, m in enumerate(
    "ocak şubat mart nisan mayıs haziran temmuz ağustos eylül ekim kasım aralık".split(), 1)}


class Blocked(Exception):
    pass


def fetch(url, timeout=20, tries=2):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "tr,en;q=0.5"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            text = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 429, 503):
            raise Blocked(f"the site refused an automated visit ({e.code})")
        raise Blocked(f"the site answered with error {e.code}")
    except Exception as e:
        if tries > 1:  # a lost connection often works the second time; a refusal (above) is not retried
            time.sleep(5)
            return fetch(url, timeout, tries - 1)
        raise Blocked(f"the site did not answer ({getattr(e, 'reason', '') or type(e).__name__})")
    if re.search(r"<title>\s*(Checking your browser|Verifying your connection|Just a moment)", text, re.I):
        raise Blocked("the site asks visitors to prove they are human")
    return text


def low(s):
    return s.replace("İ", "i").replace("I", "ı").lower()


# ---------- reading text ----------
PCT = re.compile(r"(?:%\s?(\d{1,2})|(?<![\d.,])(\d{1,2})\s?%|yüzde\s(\d{1,2}))(?!\d)")
WORD = re.compile(r"indirim|\bsale\b|\boff\b|kampanya|kupon|\bkod|sepette|fırsat|discount")
VAGUE = re.compile(r"(yeni yıl|yılbaşı|sezon sonu|kasım|büyük)\s.{0,15}indirim|sepette.{0,20}indirim|indirim\S*\s(başladı|sepette)")
FREE_SHIP = re.compile(r"[\d.,]+\s*(?:tl|₺)[^·|•✔%]{0,40}kargo(?:\s+(?:bedava|ücretsiz|bizden))?", re.I)
NOT_CODES = set("KVKK HTML KARGO TÜM KAHVE KAHVELER İNDİRİM INDIRIM KUPON KODU YENİ ÜYE ÖZEL SEPETTE ÜCRETSİZ "
                "GEÇERLİ İLE VEYA MERHABA TARİHİ TEŞEKKÜRLER".split())


def lines_of(page):
    page = re.sub(r"<(script|style|noscript|svg|template)\b.*?</\1>", " ", page, flags=re.S | re.I)
    page = re.sub(r"</?(?:span|b|strong|em|i|u|font|a|sup|small)\b[^>]*>", " ", page, flags=re.I)
    page = re.sub(r"<[^>]+>", "\n", page)
    out = []
    for ln in html.unescape(page).split("\n"):
        ln = re.sub(r"\s+", " ", ln).strip()
        if ln:
            out.append(ln)
    return out


def percents(s):
    vals = [int(next(g for g in m.groups() if g)) for m in PCT.finditer(s)]
    return [v for v in vals if 5 <= v <= 70]


def find_code(s):
    pats = [r"[\"“'‘]?([^\W_][\w]{2,19})[\"”'’]?\s+(?:indirim\s+|kupon\s+)?(?:kodu|kod|kuponu)\w*\b",
            r"(?:kodu?|kupon\w*|code)\s*[:=]\s*[\"“'‘]?([^\W_][\w]{2,19})",
            r"(?:kodu?|code)\s+[\"“'‘]?([^\W_][\w]{2,19})"]
    for i, p in enumerate(pats):
        for m in re.finditer(p, s, re.I):
            c = m.group(1)
            shouty = c == c.upper() and re.search(r"[^\W\d]", c) and len(c) >= 4
            mixed = re.search(r"\d", c) and re.search(r"[A-Za-z]", c)
            if c.upper() in NOT_CODES or re.fullmatch(r"\d+", c):
                continue
            if shouty or mixed or i == 1:
                return c
    return ""


def best_pct(s, code=""):
    """Largest percentage in the text, or the one closest to the code if there is a code."""
    hits = [(m.start(), int(next(g for g in m.groups() if g))) for m in PCT.finditer(s)]
    hits = [h for h in hits if 5 <= h[1] <= 70]
    if not hits:
        return None
    if code and code in s:
        at = s.index(code)
        return min(hits, key=lambda h: abs(h[0] - at))[1]
    return max(h[1] for h in hits)


def end_date(s, ref=None):
    ref, s = ref or TODAY, low(s)
    found = []
    for m in re.finditer(r"\b(\d{1,2})\.(\d{1,2})\.(20\d\d)", s):
        found.append((int(m[3]), int(m[2]), int(m[1])))
    for m in re.finditer(r"\b(\d{1,2})\s*(" + "|".join(MONTHS) + r")\w*(?:\s*(20\d\d))?", s):
        if re.search(r"kadar|geçerli|boyunca|sonuna|son gün", s[m.start():m.end() + 45]):
            mo = MONTHS[m[2]]
            y = int(m[3]) if m[3] else ref.year + (1 if mo < ref.month - 6 else 0)
            found.append((y, mo, int(m[1])))
    days = []
    for y, mo, d in found:
        try:
            days.append(dt.date(y, mo, d))
        except ValueError:
            pass
    return max(days) if days else None


def clause(s, code):
    """The part of a long post that talks about the code."""
    parts = re.split(r"(?<=[^\d\s])\s*[.!•✔]\s+|\n", s)
    return next((p for p in parts if code and code in p), s)


def condition(s, before="", after=""):
    """What a buyer has to do to get the discount ('' = nothing, open to everyone)."""
    s = low(s)
    if re.match(r"abone ol", low(after)):
        return "newsletter sign-up"
    if "toplu alım" in low(before):
        return "bulk orders"
    if "kitap" in s:
        return "when bought with a book"
    if re.search(r"abonelik|düzenli sipariş|subscription", s):
        return "subscription only"
    if re.search(r"ilk (?:\w+ )?(?:sipariş|alışveriş)|yeni üye|hoş ?geldin", s):
        return "first order / new members"
    if re.search(r"toplu alım|toptan|kg.?a kadar", s):
        return "bulk orders"
    if re.search(r"ekipman|moccamaster|makine|değirmen|kettle", s) and "kahvelerde" not in s:
        return "equipment"
    m = re.search(r"\b(\d)\s*(?:adet|paket|ürün)?\s*(?:ve|veya) üz(?:eri|erinde)", s)
    if m:
        return f"{m[1]} or more items"
    m = re.search(r"([\d.]+)\s*(?:tl|₺)[^·|•✔]{0,12}üz(?:eri|erinde)", s)
    if m:
        return f"orders over {m[1]} TL"
    if re.search(r"\b1 ?kg\b|1 kilo", s):
        return "1 kg bags"
    if re.search(r"üyelerine özel|üyelere özel", s):
        return MEMBERS
    return ""


def text_offers(page):
    offers, seen = [], set()
    lines = lines_of(page)
    for i, ln in enumerate(lines):
        before, after = lines[i - 1] if i else "", " ".join(lines[i + 1:i + 3])
        if len(ln) > 260:
            m = PCT.search(ln)
            ln = ln[max(0, m.start() - 110):m.end() + 130] if m else ln[:260]
        short = FREE_SHIP.sub(" ", ln)
        l = low(short)
        if "e-posta" in l or "arabica" in l or "robusta" in l:
            continue
        ps = percents(short)
        if len(re.sub(r"[\W\d]|indirimi?|kampanya|fırsat|sale|off", "", l)) < 4:
            continue  # just a "21% indirim" sticker on one product; the price check covers those
        if (ps and WORD.search(l)) or (VAGUE.search(l) and len(l) < 120):
            key = re.sub(r"\W", "", l)[:60]
            if key in seen:
                continue
            seen.add(key)
            until = end_date(ln)
            if until and until < TODAY:
                continue
            code = find_code(ln)
            offers.append(dict(pct=best_pct(ln, code), code=code, cond=condition(short, before, after),
                               upto="varan" in l, quote=ln, until=until,
                               auto="sepette" in l or "otomatik" in low(after[:80])))
    return offers


# ---------- reading prices ----------
NUM = r"\d{1,3}(?:[.,]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
PRICE = re.compile(rf"(?:₺|TL|TRY)\s*({NUM})|({NUM})\s*(?:₺|TL|TRY)")
LABEL = re.compile(r"(başlangıç|normal|indirimli|orijinal|şu andaki|satış|liste|birim) fiyatı?|fiyat|indirim|"
                   r"-?%\s?\d+|-?\d+\s?%|[\W_]")


def number(s):
    s = re.sub(r"[.,](?=\d{3}(?:\D|$))", "", s)
    return float(s.replace(",", "."))


def html_price_drops(page):
    """Old price directly followed by a lower new price, with nothing but labels in between."""
    drops, products, run = [], 0, []
    for ln in lines_of(page) + ["end"]:
        ps = [number(m[1] or m[2]) for m in PRICE.finditer(ln)]
        rest = LABEL.sub("", low(PRICE.sub(" ", ln)))
        if not rest:
            run += [p for p in ps if p > 0]
            continue
        if run:
            products += 1
            d = round(100 * (1 - run[:3][-1] / run[0]))
            if 5 <= d <= 70:
                drops.append(d)
        run = []
    return drops, products


def price_drops(url, page):
    """Returns (list of % drops, number of products looked at, where)."""
    raw = page.replace('\\"', '"')
    if '"sellPrice"' in raw:
        found = set(re.findall(r'"discountPrice":\s*([\d.]+|null)[^{}]{0,80}?"sellPrice":\s*([\d.]+)', raw))
        drops = [round(100 * (1 - float(d) / float(s))) for d, s in found if d != "null" and float(s) > 0]
        return [d for d in drops if d >= 3], len(found), "homepage prices"
    if "woocommerce" in page.lower():
        try:
            base = re.match(r"https?://[^/]+", url)[0]
            items = json.loads(fetch(base + "/wp-json/wc/store/v1/products?per_page=100"))
            drops, n, hidden = [], 0, None
            for p in items:
                tag = low(p["name"] + " " + " ".join(c["name"] for c in p["categories"]))
                if not re.search(r"kahve|filtre|filter|espresso|blend|coffee", tag) or \
                        re.search(r"kağıd|kağıt|makine|değirmen|dripper|kettle|fellow|bardak|paper", tag):
                    continue
                n += 1
                reg, sale = int(p["prices"]["regular_price"] or 0), int(p["prices"]["sale_price"] or 0)
                if p["on_sale"] and reg > sale > 0:
                    drops.append(round(100 * (1 - sale / reg)))
                elif p["on_sale"] and p.get("variations") and not hidden:
                    hidden = p  # on sale, but only in some bag sizes
            if hidden and not drops:
                sizes = json.loads(fetch(base + f"/wp-json/wc/store/v1/products?type=variation&parent={hidden['id']}"))
                for v in sizes:
                    reg, sale = int(v["prices"]["regular_price"] or 0), int(v["prices"]["sale_price"] or 0)
                    if reg > sale > 0:
                        size = v.get("variation", "").split(":")[-1].strip()
                        return [round(100 * (1 - sale / reg))], n, f"coffee prices, {size} size"
            return drops, n, "coffee prices"
        except (Blocked, ValueError, KeyError, TypeError):
            pass
    drops, n = html_price_drops(page)
    return drops, n, "homepage prices"


def check_roaster(r):
    try:
        page = fetch(r["url"])
        r["offers"] = text_offers(page)
        drops, n, where = price_drops(r["url"], page)
        r["drops"], r["n"], r["where"] = drops, n, where
        r["error"] = ""
    except Blocked as e:
        r.update(offers=[], drops=[], n=0, where="", error=str(e))
    print(f"  {'x' if r['error'] else '.'} {r['name']}", flush=True)
    return r


def check_shopify(rs):
    refused = 0
    for i, r in enumerate(rs):
        if i:
            time.sleep(4)
        if refused >= 2:  # they asked us to stop, so stop
            r.update(offers=[], drops=[], n=0, where="", error="skipped: the shop provider asked for a pause")
            continue
        check_roaster(r)
        refused += "429" in r["error"]
    return rs


# ---------- forums ----------
def threads(page, base):
    out = []
    for item in re.split(r'<div class="structItem structItem--thread', page)[1:]:
        a = re.search(r'<a href="([^"]+)"[^>]*data-tp-primary[^>]*>(.*?)</a>', item, re.S)
        t = re.search(r'structItem-latestDate[^>]*datetime="([\d-]{10})', item) or \
            re.search(r'datetime="([\d-]{10})[^>]*structItem-latestDate', item)
        if a and t:
            title = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", a[2]))).strip()
            out.append((dt.date.fromisoformat(t[1]), title, base + a[1].split("?")[0]))
    return sorted(out, reverse=True)


def posts(page, title, url, days=FORUM_DAYS):
    out = []
    for a in re.split(r'<article class="message ', page)[1:]:
        when = re.search(r'<time[^>]*datetime="([\d-]{10})', a)
        body = re.search(r'<div class="bbWrapper">(.*?)</div>\s*(?:<div class="js-selectToQuoteEnd|</article)', a, re.S)
        pid = re.search(r'data-content="post-(\d+)"', a)
        if not (when and body):
            continue
        day = dt.date.fromisoformat(when[1])
        if (TODAY - day).days > days:
            continue
        b = re.sub(r"<blockquote.*?</blockquote>", " ", body[1], flags=re.S)
        links = " ".join(re.findall(r'href="([^"]+)"', b))
        text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", b))).strip()
        out.append(dict(day=day, text=text, links=links, title=title, base=url, code="", code_url="",
                        url=url + (f"post-{pid[1]}" if pid else "")))
    return out


def forum(kind):
    base = NEWS[kind]
    if kind == "KN":
        lists, wait, limit = [("/indirimler-promosyonlar/", 8), ("/forums/yurt-ici-kahve-firmalari.86/", 8)], 1, 16
    else:  # this forum asks robots to wait 10 seconds between pages
        lists, wait, limit = [("/sosyal/forums/sicak-firsatlar.28/", 3), ("/sosyal/forums/kahve-firmalari.16/", 2)], 10, 5
    todo, every, found, errors = [], [], [], []
    for path, k in lists:
        try:
            listed = threads(fetch(base + path), base)
            every += listed
            fresh = [t for t in listed
                     if (TODAY - t[0]).days <= FORUM_DAYS and "whatsapp" not in low(t[1])]
            todo += fresh[:k]
        except Blocked as e:
            errors.append(f"{base}{path}: {e}")
        time.sleep(wait)
    for i, (_, title, url) in enumerate(todo[:limit]):
        if i:
            time.sleep(wait)
        try:
            found += posts(fetch(url + "latest"), title, url)
        except Blocked as e:
            errors.append(f"{title}: {e}")
    for p in found:  # "enter the code" without the code: shops repost, so look in their older thread
        if "kodu" in low(p["text"]) and percents(p["text"]) and not find_code(p["text"]):
            old = [t for t in every if t[1] == p["title"] and t[2] != p["base"]]
            if old:
                time.sleep(wait)
                try:
                    codes = [find_code(x["text"]) for x in posts(fetch(old[0][2]), "", "", days=200)]
                    p["code"] = next((c for c in codes if c), "")
                    p["code_url"] = old[0][2]
                except Blocked:
                    pass
    print(f"  . {base[12:]}: {len(found)} recent posts in {len(todo)} threads", flush=True)
    return found, errors


def forum_offers(all_posts, roasters):
    keys = []
    for r in roasters:
        dom = re.sub(r"^https?://(www\.)?", "", r["url"]).split("/")[0]
        nm = low(r["name"].split("(")[0]).strip()
        nm = re.sub(r"\s*(coffee|colectiva|\.com)$", "", nm) if nm not in ("tin coffee", "fam coffee", "lot coffee", "cho coffee", "tone coffee", "arc co") else nm
        keys.append((r["name"], dom, nm, nm.replace(" ", "")))
    out = []
    for p in all_posts:
        l = low(p["text"])
        ps, code = percents(p["text"]), find_code(p["text"]) or p["code"]
        if not ((ps and WORD.search(l)) or (code and "indirim" in l)):
            continue
        until = end_date(p["text"], p["day"])
        if until and until < TODAY:
            continue
        who = ""
        for hay in (low(p["text"] + " " + p["links"]), low(p["title"])):
            hit = [k[0] for k in keys if k[1] in hay or re.search(r"\b" + re.escape(k[2]) + r"\b", hay)
                   or (len(k[3]) > 6 and k[3] in hay)]
            if hit:
                who = hit[0]
                break
        if not code and (TODAY - p["day"]).days > 14 and not until:
            continue  # an old "there is a sale" remark is probably over
        out.append(dict(who=who, pct=best_pct(p["text"], code), code=code, auto="otomatik" in l, cond=condition(FREE_SHIP.sub(" ", clause(p["text"], code))),
                        upto="varan" in l, quote=clause(p["text"], code)[:260], until=until, day=p["day"], url=p["url"],
                        code_url=p.get("code_url") or p["url"],
                        title=p["title"]))
    return out


def save_forum(offers):
    """Write forum.json for the website: short quotes, and no codes meant only for forum members."""
    out = []
    for o in offers:
        o = dict(o, day=o["day"].isoformat(), until=o["until"] and o["until"].isoformat())
        if o["code"] and o["cond"] == MEMBERS:
            o.update(quote=o["quote"].replace(o["code"], "…"), code="", hidden=True)
        if len(o["quote"]) > 120:
            o["quote"] = o["quote"][:120].rsplit(" ", 1)[0] + "…"
        out.append(o)
    FORUM_FILE.write_text(json.dumps(dict(read=TODAY.isoformat(), offers=out), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


def load_forum():
    """Read forum.json and leave out what has ended or grown old since. Returns (offers, day it was read)."""
    if not FORUM_FILE.exists():
        return [], None
    data, out = json.loads(FORUM_FILE.read_text(encoding="utf-8")), []
    for o in data["offers"]:
        o["day"] = dt.date.fromisoformat(o["day"])
        o["until"] = dt.date.fromisoformat(o["until"]) if o["until"] else None
        age = (TODAY - o["day"]).days
        if o["until"] and o["until"] < TODAY or age > FORUM_DAYS or (age > 14 and not (o["code"] or o.get("hidden") or o["until"])):
            continue
        out.append(o)
    return out, dt.date.fromisoformat(data["read"])


def send_to_website():
    """Upload forum.json and any new roasters, if this folder is linked to the GitHub project."""
    if not (HERE / ".git").exists():
        return
    def git(*a):
        return subprocess.run(["git", *a], cwd=HERE, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        git("add", "forum.json", "kavurucular.txt")
        if git("diff", "--cached", "--quiet").returncode:
            git("commit", "-m", "Update forum findings and roaster list", "--", "forum.json", "kavurucular.txt")
        pulled, pushed = git("pull", "--rebase", "--autostash"), git("push")
        ok = pulled.returncode == 0 and pushed.returncode == 0
        print("\nWebsite: forum codes sent, the page refreshes in about two minutes." if ok else
              f"\nWebsite: could not send the forum codes. {(pulled.stderr if pulled.returncode else pushed.stderr).strip()[-200:]}")
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"\nWebsite: could not send the forum codes ({type(e).__name__}).")


# ---------- putting it together ----------
def summarise(roasters, foffers):
    """Turn raw findings into rows: open to everyone / with a condition / other forum posts."""
    main, cond, other = [], [], []
    for r in roasters:
        d, n = r["drops"], r["n"]
        wide = n >= 5 and len(d) >= 0.5 * n
        typical = round(statistics.median(d)) if d else None
        general = [o for o in r["offers"] if not o["cond"]]
        if general or wide:
            best = max(general, key=lambda o: (o["pct"] or 0, bool(o["code"])), default=None)
            pct = (best and best["pct"]) or typical
            proof = (f"{len(d)} of {n} {r['where']} are reduced, typically by {typical}%" if d else "")
            if best and wide and abs((best["pct"] or typical) - typical) > 7:
                pct, best = typical, dict(best, upto=False)  # trust the prices over the slogan
            main.append(dict(name=r["name"], url=r["url"], pct=pct, upto=bool(best and best["upto"]),
                             code=best["code"] if best else "", auto=wide or bool(best and best["auto"]), until=best["until"] if best else None,
                             quote=best["quote"] if best else "", proof=proof, src="shop website", link=r["url"]))
        elif d:
            size = re.search(r", (.+) size$", r["where"])
            cond.append(dict(name=r["name"], url=r["url"], pct=max(d), upto=len(set(d)) > 1, code="", auto=True, until=None, quote="",
                             cond=f"{size[1]} bags" if size else "selected products",
                             proof="" if size else f"{len(d)} of {n} {r['where']} are reduced",
                             src="shop website", link=r["url"]))
        done = set()
        for o in sorted((o for o in r["offers"] if o["cond"]), key=lambda o: -(o["pct"] or 0)):
            if o["cond"] not in done and o["cond"] not in ("equipment", "bulk orders"):
                done.add(o["cond"])
                cond.append(dict(o, name=r["name"], url=r["url"], proof="", src="shop website", link=r["url"]))
    site = {r["name"]: r["url"] for r in roasters}
    seen, on_site = set(), {x["name"] for x in main}
    answered = {r["name"] for r in roasters if not r["error"]}
    for o in sorted(foffers, key=lambda o: o["day"], reverse=True):
        key = (o["who"], o["code"].upper() or o["pct"])
        if o["who"] in on_site and not o["code"] and not o.get("hidden"):
            for x in main:  # the shop itself shows the sale; keep a fresh forum remark as a note
                if x["name"] == o["who"] and not x["quote"] and (TODAY - o["day"]).days <= 7:
                    x.update(quote=o["quote"], src=f"shop website + forum, {o['day']:%d %b}", link=o["url"])
            continue
        remark = not (o["code"] or o.get("hidden") or o["until"])
        if key in seen or (remark and o["who"] in answered and (TODAY - o["day"]).days > 2):
            continue  # someone mentioned a sale days ago, but the shop's own site no longer shows one
        seen.add(key)
        row = dict(o, name=o["who"] or o["title"], url=site.get(o["who"], o["url"]), proof="",
                   src=f"forum post, {o['day']:%d %b}", link=o["url"])
        (other if not o["who"] else cond if o["cond"] else main if o["code"] or o["pct"] else other).append(row)
    for rows in (main, cond):
        rows.sort(key=lambda x: (-(x["pct"] or 0), x["name"]))
    return main, cond, other


CSS = """
:root{--bg:#faf7f2;--card:#fff;--ink:#2b211b;--mute:#7a6b60;--line:#e8dfd5;--hot:#a8431f;--chip:#f3e9dd}
@media(prefers-color-scheme:dark){:root{--bg:#1c1714;--card:#27201c;--ink:#f1e8df;--mute:#b3a396;--line:#3b312b;--hot:#f0976f;--chip:#3a2e27}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 "Segoe UI",system-ui,sans-serif}
main{max-width:860px;margin:0 auto;padding:36px 20px 60px}h1{font-size:28px;margin:0 0 4px}h2{font-size:19px;margin:38px 0 4px}
.sub{color:var(--mute);margin:0 0 14px}.row{display:grid;grid-template-columns:96px 1fr auto;gap:16px;align-items:start;background:var(--card);
border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin:8px 0}.pct{font-size:26px;font-weight:700;color:var(--hot);line-height:1.15}
.pct small{display:block;font-size:12px;font-weight:400;color:var(--mute)}.name{font-weight:650;font-size:17px}a{color:inherit}
.q{color:var(--mute);font-size:14px;margin-top:3px;overflow-wrap:anywhere}.tags span{display:inline-block;background:var(--chip);border-radius:5px;padding:1px 8px;font-size:13px;margin:5px 6px 0 0}
button{font:600 15px Consolas,monospace;background:var(--ink);color:var(--bg);border:0;border-radius:7px;padding:8px 12px;cursor:pointer}
.nocode{font-size:13px;color:var(--mute);text-align:right;max-width:110px}.plain{color:var(--mute);font-size:14px}
@media(max-width:560px){.row{grid-template-columns:76px 1fr}.act{grid-column:2}.nocode{text-align:left}}
"""


def row_html(x):
    e = html.escape
    pct = f"{'<small>up to</small>' if x['upto'] else ''}{x['pct']}%" if x["pct"] else "<small>size not stated</small>?"
    tags = [x.get("cond") or "", f"until {x['until']:%d %b}" if x["until"] else "", x["proof"]]
    tags = "".join(f"<span>{e(t)}</span>" for t in tags if t)
    act = (f'<button onclick="navigator.clipboard.writeText(this.textContent);this.style.opacity=.6" title="Click to copy">{e(x["code"])}</button>'
           if x["code"] else f'<div class="nocode">{"automatic, no code" if x["auto"] else "no code seen"}</div>')
    quote = re.sub(r"(.{8,90}?)(?:\s*\1)+.*", r"\1", x["quote"]).strip()  # scrolling banners repeat themselves
    q = f'<div class="q">“{e(quote)}”</div>' if x["quote"] else ""
    return (f'<div class="row"><div class="pct">{pct}</div><div><div class="name"><a href="{e(x["url"])}" target="_blank">{e(x["name"])}</a></div>'
            f'{q}<div class="tags">{tags}<span><a href="{e(x["link"])}" target="_blank">{e(x["src"])}</a></span></div></div><div class="act">{act}</div></div>')


def report(main, cond, other, roasters, errors):
    e = html.escape
    bad = [r for r in roasters if r["error"]]
    shown = {x["name"] for x in main + cond}
    none = [r for r in roasters if not r["error"] and r["name"] not in shown]
    link = lambda r: f'<a href="{e(r["url"])}" target="_blank">{e(r["name"])}</a>'
    sec = lambda t, s, rows: f"<h2>{t}</h2><p class='sub'>{s}</p>" + ("".join(map(row_html, rows)) or "<p class='plain'>Nothing found.</p>")
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Kahve indirimleri</title><style>{CSS}</style></head><body><main><h1>Coffee discounts right now</h1>
<p class="sub">Checked {dt.datetime.now():%d %B %Y, %H:%M}: {len(roasters) - len(bad)} of {len(roasters)} roasters and 2 forums. Codes are copied from the source and not tested at checkout.</p>
{sec("Open to everyone", "Best discount first. “Automatic” means the lower price is already shown or is taken off in the cart. “No code seen” means the source names no code.", main)}
{sec("With a condition", "First order, minimum spend, subscription or selected products only.", cond)}
{sec("Other forum mentions", f"Posts from the last {FORUM_DAYS} days that could not be matched to a roaster on your list.", other)}
<h2>Could not be checked</h2><p class="plain">{"<br>".join(f"{link(r)}: {e(r['error'])}" for r in bad) or "All roasters answered."}{"<br>" + "<br>".join(map(e, errors)) if errors else ""}</p>
<h2>No discount found</h2><p class="plain">{", ".join(map(link, none))}</p>
<p class="plain">A sale shown only in a picture, with normal prices underneath, can still be missed.</p></main></body></html>"""


def load():
    out = []
    for ln in (HERE / "kavurucular.txt").read_text(encoding="utf-8-sig").splitlines():
        p = [x.strip() for x in ln.split("|")]
        if ln.strip() and not ln.startswith("#") and len(p) > 1:
            out.append(dict(name=p[0], url=p[1], slow=len(p) > 2 and p[2] == "shopify"))
    return out


def collect():
    """Visit everything once. Returns the roasters, the three lists of rows, forum problems and the day the forums were read."""
    on_github = bool(os.environ.get("GITHUB_ACTIONS"))
    print("Checking roasters and forums, about a minute...")
    rs = load()
    with ThreadPoolExecutor(12) as ex:
        slow = ex.submit(check_shopify, [r for r in rs if r["slow"]])
        forums = [] if on_github else [ex.submit(forum, k) for k in NEWS]
        list(ex.map(check_roaster, [r for r in rs if not r["slow"]]))
        slow.result()
        res = [f.result() for f in forums]
    found, errors = [p for f, _ in res for p in f], [x for _, er in res for x in er]
    if found:
        foffers, read = forum_offers(found, rs), TODAY
        if not errors:
            save_forum(foffers)
    else:
        foffers, read = load_forum()
    return rs, summarise(rs, foffers), errors, read


def main():
    if sys.stdout is None:  # started by the Windows timer, without a window: keep the messages in a file
        sys.stdout = sys.stderr = open(HERE / "son_calisma.log", "w", encoding="utf-8", buffering=1)
        print(f"Started {dt.datetime.now():%Y-%m-%d %H:%M}")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    rs, rows, errors, _ = collect()
    out = HERE / "rapor.html"
    out.write_text(report(*rows, rs, errors), encoding="utf-8")
    for title, part in zip(("OPEN TO EVERYONE", "WITH A CONDITION", "OTHER FORUM MENTIONS"), rows):
        print(f"\n{title}")
        for x in part:
            print(f"  {str(x['pct'] or '?') + '%':>4}  {x['name'][:34]:<34} code: {x['code'] or '-':<14} {x.get('cond') or '':<26} {x['proof'] or x['quote'][:90]}")
    print("\nCOULD NOT CHECK:", ", ".join(f"{r['name']} ({r['error']})" for r in rs if r["error"]) or "none")
    print(f"\nReport: {out}")
    if "--no-send" not in sys.argv:
        send_to_website()
    if "--no-open" not in sys.argv:
        webbrowser.open(out.as_uri())


if __name__ == "__main__":
    main()
