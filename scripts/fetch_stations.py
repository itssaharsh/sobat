"""Fetch Pune Metro Pink Line (Line 3) stations, in line order, with entrances, from OpenStreetMap.

Data © OpenStreetMap contributors, ODbL. Run: python3 scripts/fetch_stations.py > data/stations.json
"""
import json, math, sys, urllib.parse, urllib.request

BBOX = "18.40,73.60,18.72,74.00"
QUERY = f"""
[out:json][timeout:60];
(
  node["railway"="station"]["operator"~"PMRDA|PITCMRL|Pune IT City",i]({BBOX});
  node["railway"="station"]["name"~"Pink Line",i]({BBOX});
  node["railway"="station"]["line"~"3|Pink",i]({BBOX});
)->.st;
.st out body;
node["railway"="subway_entrance"]({BBOX});
out body;
"""


def overpass(q):
    data = urllib.parse.urlencode({"data": q}).encode()
    req = urllib.request.Request("https://overpass-api.de/api/interpreter", data=data,
                                 headers={"User-Agent": "onestop-hackathon/1.0"})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.load(r)


def km(a, b):
    R = 6371.0
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = p2 - p1, math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))


def order_line(stations):
    """Chain stations from the westmost end by nearest neighbour (the line runs west to east)."""
    left = sorted(stations, key=lambda s: s["lon"])
    chain = [left.pop(0)]
    while left:
        last = (chain[-1]["lat"], chain[-1]["lon"])
        nxt = min(left, key=lambda s: km(last, (s["lat"], s["lon"])))
        left.remove(nxt)
        chain.append(nxt)
    return chain


def main():
    els = overpass(QUERY)["elements"]
    st = {}
    ents = []
    for e in els:
        t = e.get("tags", {})
        if t.get("railway") == "station":
            st[e["id"]] = {"osm_id": e["id"], "name": t.get("name:en") or t.get("name"),
                           "name_mr": t.get("name:mr"), "lat": e["lat"], "lon": e["lon"]}
        elif t.get("railway") == "subway_entrance":
            ents.append({"lat": e["lat"], "lon": e["lon"], "ref": t.get("ref"), "name": t.get("name")})
    line = order_line(list(st.values()))
    for s in line:
        s["entrances"] = [x for x in ents if km((s["lat"], s["lon"]), (x["lat"], x["lon"])) < 0.25]
    print(json.dumps({"source": "OpenStreetMap contributors (ODbL), Overpass API",
                      "stations": line}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
