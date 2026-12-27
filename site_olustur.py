"""Builds the public website (Turkish index.html and English en.html) from the checker's results.

GitHub runs this on a timer, see .github/workflows/guncelle.yml.  Usage: python site_olustur.py <folder>
"""
import csv
import datetime as dt
import html
import os
import re
import sys
from pathlib import Path

import kahve_indirim as k

AYLAR = "Oca Şub Mar Nis May Haz Tem Ağu Eyl Eki Kas Ara".split()
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
MEMBERS = k.MEMBERS

TEXT = {
    "tr": dict(
        title="Kahve İndirimleri", h1="Kahve indirimleri", other=("English", "en.html"),
        intro="Türkiye'deki kahve kavurucularında şu an geçerli indirimler, oranları ve kodları.",
        checked="{ok}/{all} kavurucu kontrol edildi.", read="Forumlar en son {} tarihinde okundu.", unread="Forumlar okunamadı.", updated="Son güncelleme:", auto="Günde birkaç kez kendiliğinden yenilenir.",
        old="Bu liste bir günden eski, indirimler bitmiş olabilir.",
        s1="Herkese açık", d1="En yüksek indirim en üstte. “Otomatik”: fiyat zaten düşürülmüş ya da indirim sepette uygulanıyor.",
        s2="Şarta bağlı", d2="İlk sipariş, alt limit, abonelik veya yalnızca seçili ürünler.",
        s3="Diğer forum mesajları", d3="Listedeki bir kavurucuyla eşleşmeyen, son 30 güne ait mesajlar.",
        s4="Kontrol edilemeyenler", s5="İndirim bulunamayanlar", none="Bir şey bulunamadı.", allok="Tüm siteler yanıt verdi.",
        upto="en çok", nosize="oran belirtilmemiş", autoc="otomatik, kod gerekmez", nocode="kod belirtilmemiş",
        members="kod forum mesajında", copied="kopyalandı", until="{} tarihine kadar", forum="Forum okunamadı: ",
        foot="Resmî bir site değildir, kavurucularla bağlantısı yoktur. Kodlar ödeme adımında denenmemiştir. "
             "Yalnızca görselde veya sosyal medyada duyurulan indirimler gözden kaçabilir.",
        fix="Hata bildir veya kavurucu öner"),
    "en": dict(
        title="Turkish Coffee Roaster Discounts", h1="Coffee discounts in Türkiye", other=("Türkçe", "index.html"),
        intro="Discounts running right now at Turkish coffee roasters, with percentages and codes.",
        checked="{ok} of {all} roasters checked.", read="Forums last read on {}.", unread="The forums could not be read.", updated="Last updated:", auto="Refreshes by itself a few times a day.",
        old="This list is more than a day old, so offers may have ended.",
        s1="Open to everyone", d1="Biggest discount first. “Automatic”: the price is already lowered, or the discount is applied in the cart.",
        s2="With a condition", d2="First order, minimum spend, subscription or selected products only.",
        s3="Other forum posts", d3="Posts from the last 30 days that don't match a roaster on the list.",
        s4="Could not be checked", s5="No discount found", none="Nothing found.", allok="All sites answered.",
        upto="up to", nosize="size not stated", autoc="automatic, no code", nocode="no code given",
        members="code is in the forum post", copied="copied", until="until {}", forum="Forum could not be read: ",
        foot="Unofficial, with no connection to the roasters. Codes have not been tested at checkout. "
             "Discounts announced only in pictures or on social media can be missed.",
        fix="Report a mistake or suggest a roaster"),
}

# the checker writes its notes in English; these turn them into Turkish
TR = [(r"^subscription only$", "yalnızca abonelikte"), (r"^first order / new members$", "ilk sipariş / yeni üyelere"),
      (r"^orders over ([\d.]+) TL$", r"\1 TL üzeri siparişte"), (r"^(\d) or more items$", r"\1 ve üzeri üründe"),
      (r"^forum / site members$", "forum / site üyelerine"), (r"^newsletter sign-up$", "e-bülten aboneliğine"),
      (r"^when bought with a book$", "kitapla birlikte alınca"), (r"^selected products$", "seçili ürünlerde"),
      (r"^equipment$", "ekipmanda"), (r"^bulk orders$", "toplu alımda"), (r"^(.+) bags$", r"\1 paketlerde"),
      (r"^(\d+) of (\d+) homepage prices are reduced", r"ana sayfadaki \2 fiyattan \1 tanesi indirimli"),
      (r"^(\d+) of (\d+) coffee prices are reduced", r"\2 kahveden \1 tanesi indirimli"),
      (r", typically by (\d+)%", r", genelde %\1"), (r"^shop website", "mağazanın sitesi"), (r"forum post,", "forum mesajı,"),
      (r"^the site did not answer.*", "site yanıt vermedi"), (r"^the site refused.*", "site otomatik ziyareti kabul etmedi"),
      (r"^the site answered with error (\d+)", r"site hata verdi (\1)"), (r"^the site asks visitors.*", "site insan doğrulaması istiyor"),
      (r"^skipped:.*", "mağaza altyapısı ara vermemizi istedi")] + \
     [(rf"\b(\d\d) {en}\b", rf"\1 {tr}") for en, tr in zip(MONTHS, AYLAR)]


def say(s, lang):
    if lang == "tr":
        for pat, new in TR:
            s = re.sub(pat, new, s)
    return re.sub(r"^(the site did not answer) \(.*", r"\1", s)  # the technical reason is only for the log


def day(d, lang):
    return f"{d.day} {(AYLAR if lang == 'tr' else MONTHS)[d.month - 1]}"


def card(x, lang):
    e, t = html.escape, TEXT[lang]
    pct = (f"%{x['pct']}" if lang == "tr" else f"{x['pct']}%") if x["pct"] else "?"
    note = t["nosize"] if not x["pct"] else t["upto"] if x["upto"] else ""
    tags = [say(x.get("cond") or "", lang), t["until"].format(day(x["until"], lang)) if x["until"] else "", say(x["proof"], lang)]
    tags = "".join(f"<span>{e(g)}</span>" for g in tags if g)
    from_forum = "forum" in x["src"]
    if x.get("cond") == MEMBERS and (x["code"] or x.get("hidden")):  # offered to that forum's members: point to the post, don't spread the code
        act = f'<div class="nocode"><a href="{e(x["code_url"])}" target="_blank" rel="noopener">{t["members"]}</a></div>'
    elif x["code"]:
        act = f'<button data-code="{e(x["code"])}">{e(x["code"])}</button>'
    else:
        act = f'<div class="nocode">{t["autoc"] if x["auto"] else t["nocode"]}</div>'
    q = re.sub(r"(.{8,90}?)(?:\s*\1)+.*", r"\1", x["quote"]).strip()
    limit = 120 if from_forum else 200  # other people's words: keep it short, the link has the rest
    if len(q) > limit:
        q = q[:limit].rsplit(" ", 1)[0] + "…"
    q = f'<div class="q">“{e(q)}”</div>' if q else ""
    return (f'<div class="row"><div class="pct"><small>{note}</small>{pct}</div><div><div class="name"><a href="{e(x["url"])}" target="_blank" rel="noopener">'
            f'{e(x["name"])}</a></div>{q}<div class="tags">{tags}<span><a href="{e(x["link"])}" target="_blank" rel="noopener">{e(say(x["src"], lang))}</a></span>'
            f'</div></div><div class="act">{act}</div></div>')


def page(lang, rs, rows, errors, read, now):
    e, t = html.escape, TEXT[lang]
    bad = [r for r in rs if r["error"]]
    shown = {x["name"] for x in rows[0] + rows[1]}
    none = [r for r in rs if not r["error"] and r["name"] not in shown]
    link = lambda r: f'<a href="{e(r["url"])}" target="_blank" rel="noopener">{e(r["name"])}</a>'
    sec = lambda h, d, part: f'<h2>{h}</h2><p class="sub">{d}</p>' + ("".join(card(x, lang) for x in part) or f'<p class="plain">{t["none"]}</p>')
    problems = [f"{link(r)}: {e(say(r['error'], lang))}" for r in bad] + [t["forum"] + e(x.split(": ")[0]) for x in errors]
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    fix = f' <a href="https://github.com/{e(repo)}/issues">{t["fix"]}</a>.' if repo else ""
    stamp = f"{day(now, lang)} {now.year}, {now:%H:%M}"
    return f"""<!DOCTYPE html>
<html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{t["title"]}</title><meta name="description" content="{e(t["intro"])}">
<link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>☕</text></svg>">
<style>{k.CSS}.top{{display:flex;justify-content:space-between;align-items:baseline;gap:16px}}.warn{{color:var(--hot);font-weight:600}}
.foot{{border-top:1px solid var(--line);margin-top:40px;padding-top:16px}}button:focus-visible,a:focus-visible{{outline:2px solid var(--hot);outline-offset:2px}}</style></head>
<body><main><div class="top"><h1>{t["h1"]}</h1><a href="{t["other"][1]}">{t["other"][0]}</a></div>
<p class="sub">{t["intro"]}<br>{t["updated"]} <time datetime="{now.isoformat(timespec="minutes")}">{stamp}</time>. {t["auto"]} {t["checked"].format(ok=len(rs) - len(bad), all=len(rs))} {t["read"].format(day(read, lang)) if read else t["unread"]}</p>
<p class="warn" id="old" hidden>{t["old"]}</p>
{sec(t["s1"], t["d1"], rows[0])}
{sec(t["s2"], t["d2"], rows[1])}
{sec(t["s3"], t["d3"], rows[2]) if rows[2] else ""}
<h2>{t["s5"]}</h2><p class="plain">{", ".join(map(link, none)) or t["none"]}</p>
<h2>{t["s4"]}</h2><p class="plain">{"<br>".join(problems) or t["allok"]}</p>
<p class="plain foot">{t["foot"]}{fix}</p></main>
<script>
if (Date.now() - new Date(document.querySelector("time").dateTime) > 864e5) document.getElementById("old").hidden = false;
document.querySelectorAll("button[data-code]").forEach(b => b.onclick = async () => {{
  await navigator.clipboard.writeText(b.dataset.code); b.textContent = "{t["copied"]}";
  setTimeout(() => b.textContent = b.dataset.code, 1200);
}});
</script></body></html>
"""


def remember(rows, today):
    """One line per open offer per day, so usual discounts can be compared later."""
    f = k.HERE / "gecmis.csv"
    old = f.read_text(encoding="utf-8") if f.exists() else "tarih,kavurucu,indirim,kod\n"
    have = {(r[1], r[3]) for r in csv.reader(old.splitlines()) if r and r[0] == str(today)}
    with f.open("w", encoding="utf-8", newline="") as h:
        h.write(old)
        csv.writer(h, lineterminator="\n").writerows([today, x["name"], x["pct"] or "", x["code"]] for x in rows[0] if (x["name"], x["code"]) not in have)


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "_site")
    rs, rows, errors, read = k.collect()
    ok = sum(not r["error"] for r in rs)
    for r in rs:
        if r["error"]:
            print(f"could not check {r['name']}: {r['error']}")
    print(f"{ok} of {len(rs)} roasters answered, {len(rows[0])} open offers, {len(rows[1])} with a condition, forums read: {read}, forum problems: {errors or 'none'}")
    if ok < 0.6 * len(rs):
        sys.exit("Too many sites did not answer, so the old page stays online.")
    now = dt.datetime.now().astimezone()
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(page("tr", rs, rows, errors, read, now), encoding="utf-8")
    (out / "en.html").write_text(page("en", rs, rows, errors, read, now), encoding="utf-8")
    remember(rows, now.date())


if __name__ == "__main__":
    main()
