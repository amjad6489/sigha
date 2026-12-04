"""إحصائية التحميلات من GitHub: كم مرة حُمّل كل ملف في كل إصدار (أرقام فقط، بلا بيانات أشخاص)."""
import json
import urllib.request

URL = "https://api.github.com/repos/amjad6489/sigha/releases?per_page=100"
releases = json.load(urllib.request.urlopen(URL))
total = 0
by_os = {"ويندوز": 0, "ماك": 0}
for r in releases:
    print(f"\n{r['tag_name']}  ({r['published_at'][:10]})")
    for a in r["assets"]:
        total += a["download_count"]
        by_os["ماك" if "mac" in a["name"] else "ويندوز"] += a["download_count"]
        print(f"  {a['name']:<24} {a['download_count']:>6}")
print(f"\nالمجموع: {total}  |  ويندوز: {by_os['ويندوز']}  |  ماك: {by_os['ماك']}")
