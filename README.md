# Kahve İndirimleri

Türkiye'deki kahve kavurucularının sitelerini ve iki kahve forumunu günde birkaç kez kontrol edip güncel indirimleri, oranlarını ve kodlarını tek sayfada toplar. Resmî değildir, kavurucularla bağlantısı yoktur.

*Checks Turkish coffee roasters and two coffee forums a few times a day and lists current discounts and codes on one page. Unofficial.*

- **Add a roaster:** edit `kavurucular.txt`, one per line: `Name | https://website`
- **Refresh now (owner only):** Actions → Guncelle → Run workflow
- **Run on Windows:** double-click `kahve_indirim.bat` (needs Python 3.11 or newer). The forums refuse GitHub's servers, so this run also reads them and sends `forum.json` to the website.
- `gecmis.csv` keeps one line per open offer per day
