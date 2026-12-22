"""Places for the part of the world that geo.py leaves out.

geo.py decides what is in North America. This module takes the runs it leaves out and gives each
a country, state and region, in the same columns. Country names follow NCBI's spelling where NCBI has one.
A run that nothing places keeps an empty country and the region "Location unknown".
"""
import re
import unicodedata

import pandas as pd

import geo

# NCBI has no calculated country for these, or spells them differently from Natural Earth.
RENAME = {
    "united republic of tanzania": "Tanzania", "czechia": "Czech Republic", "vietnam": "Viet Nam",
    "north macedonia": "Macedonia", "republic of serbia": "Serbia", "eswatini": "Swaziland",
    "united states of america": "USA", "united states": "USA", "the bahamas": "Bahamas", "us": "USA", "usa": "USA",
    "hong kong s.a.r.": "Hong Kong", "macao s.a.r": "Macau", "macao": "Macau", "cabo verde": "Cape Verde",
    "timor-leste": "East Timor", "aland": "Finland", "dhekelia sovereign base area": "Cyprus",
    "akrotiri sovereign base area": "Cyprus", "cyprus no mans area": "Cyprus", "northern cyprus": "Cyprus",
    "somaliland": "Somalia", "baykonur cosmodrome": "Kazakhstan", "brazilian island": "Brazil",
    "curacao": "Curacao", "united states virgin islands": "Virgin Islands", "federated states of micronesia": "Micronesia",
    "southern patagonian ice field": "Chile", "indian ocean territories": "Christmas Island",
    "south georgia and the islands": "South Georgia", "south georgia and the south sandwich islands": "South Georgia",
    "falkland islands (islas malvinas)": "Falkland Islands", "sao tome and principe": "Sao Tome and Principe",
    "uk": "United Kingdom", "u.k.": "United Kingdom", "great britain": "United Kingdom", "england": "United Kingdom",
    "scotland": "United Kingdom", "wales": "United Kingdom", "northern ireland": "United Kingdom",
    "korea": "South Korea", "republic of korea": "South Korea", "south korea": "South Korea", "korea, republic of": "South Korea",
    "russian federation": "Russia", "p.r. china": "China", "pr china": "China", "p. r. china": "China", "tibet": "China",
    "people's republic of china": "China", "inner mongolia": "China", "the netherlands": "Netherlands", "holland": "Netherlands",
    "cote d'ivoire": "Ivory Coast", "congo": "Republic of the Congo", "drc": "Democratic Republic of the Congo",
    "dr congo": "Democratic Republic of the Congo", "burma": "Myanmar", "brasil": "Brazil", "espana": "Spain",
    "deutschland": "Germany", "italia": "Italy", "turkiye": "Turkey", "uae": "United Arab Emirates", "antarctic": "Antarctica",
    "cocos islands": "Christmas Island", "palestinian territory": "Palestine", "tristan da cunha": "Saint Helena", "ascension island": "Saint Helena",
}
EXTRA_REGION = {
    "Antarctica": "Antarctica", "French Southern and Antarctic Lands": "Antarctica", "South Georgia": "Antarctica",
    "Heard Island and McDonald Islands": "Antarctica", "Micronesia": "Oceania", "Falkland Islands": "South America",
    "South Sudan": "Africa", "Republic of the Congo": "Africa", "Ivory Coast": "Africa", "Bir Tawil": "Africa",
    "Kosovo": "Europe", "Montenegro": "Europe", "Vatican": "Europe", "Isle of Man": "Europe", "Palestine": "Asia",
    "British Indian Ocean Territory": "Africa", "Ashmore and Cartier Islands": "Oceania", "Siachen Glacier": "Asia",
    "Scarborough Reef": "Asia", "United States Minor Outlying Islands": "Oceania",
}
WATERS = re.compile(r"\b((north |south |western |eastern |central |tropical |southern )*(pacific|atlantic|arctic|indian|southern) ocean"
                    r"|(mediterranean|baltic|north|black|red|caribbean|adriatic|south china|east china|yellow|arabian|barents|"
                    r"norwegian|weddell|ross|tasman|aegean|caspian|ligurian|tyrrhenian|philippine|bering|wadden) sea)\b", re.I)
# The same place under two names, not a location error.
SAME = {frozenset(p) for p in geo.SAME} | {frozenset(p) for p in [
    ("France", "Reunion"), ("France", "French Guiana"), ("France", "Mayotte"), ("Norway", "Svalbard"), ("China", "Hong Kong"),
    ("China", "Macau"), ("Israel", "Palestine"), ("Israel", "West Bank"), ("Israel", "Gaza Strip"), ("Palestine", "West Bank"),
    ("Palestine", "Gaza Strip"), ("Serbia", "Kosovo"), ("Serbia and Montenegro", "Montenegro"), ("Serbia and Montenegro", "Serbia"),
    *((i, "United States Minor Outlying Islands") for i in ("Palmyra Atoll", "Midway Islands", "Johnston Atoll", "Howland Island")),
    *(("Borneo", c) for c in ("Malaysia", "Indonesia", "Brunei"))]}
CODES = {"Australia", "Brazil", "USA", "Canada", "Mexico"}  # state abbreviations people write
# Country names that are also words, people, breeds or species; never read from a study's text.
AMBIGUOUS = {"Georgia", "Jordan", "Turkey", "Guinea", "Jersey", "Guernsey", "Chad", "Niger", "Reunion", "Dominica",
             "Palestine", "Borneo", "Holland", "Grenada", "Macedonia", "Anguilla"}
# Longer names that hide a country's name.
HIDING = re.compile(r"\b(New South Wales|Inner Mongolia|South China Sea|East China Sea|Gulf of Mexico|New Mexico|New England|"
                    r"Indian Ocean|University of (the )?[A-Z]\w+|[A-Z]\w+ University)\b")
HIDDEN_COUNTRY = {"New South Wales": "Australia", "Inner Mongolia": "China", "New Mexico": "USA"}
IN_TEXT = {"England": "United Kingdom", "Scotland": "United Kingdom", "Wales": "United Kingdom", "Northern Ireland": "United Kingdom",
           "UK": "United Kingdom", "Great Britain": "United Kingdom", "Vietnam": "Viet Nam", "Czechia": "Czech Republic",
           "Tibet": "China", "Tibetan Plateau": "China", "Yunnan": "China", "Xinjiang": "China", "Sichuan": "China",
           "Queensland": "Australia", "Tasmania": "Australia", "Antarctic": "Antarctica", "USA": "USA", "United States": "USA",
           "Canadian": "Canada", "Korea": "South Korea", "Cote d'Ivoire": "Ivory Coast", "Svalbard": "Svalbard"}


def plain(text):
    """Lower case, without accents."""
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower().strip()


class Names:
    def __init__(self, regions, admin1_props):
        """regions: NCBI country name -> region. admin1_props: Natural Earth states and provinces."""
        self.region = {**EXTRA_REGION, **{c: r for c, r in regions.items() if c}}
        self.region.update({c: "North America" for c in geo.NORTH_AMERICA} | {"Jan Mayen": "Europe"})
        self.country = {plain(c): c for c in self.region} | RENAME
        self.states, owners = {}, {}
        for p in admin1_props:
            c = self.canonical(p["admin"])
            names, codes = self.states.setdefault(c, ({}, {}))
            for n in {p.get("name"), p.get("name_en")} - {None, ""}:
                names.setdefault(plain(n), p["name"] or p["name_en"])
                owners.setdefault(plain(n), set()).add(c)
            if c in CODES and p.get("postal"):
                codes[p["postal"]] = p["name"]
        self.state_owner = {n: next(iter(c)) for n, c in owners.items() if len(c) == 1 and len(n) > 4 and n not in self.country}
        self.finder = {c: re.compile(r"\b(" + "|".join(map(re.escape, sorted(n, key=len, reverse=True))) + r")\b")
                       for c, (n, _) in self.states.items() if n}
        words = {c: c for c in self.region} | IN_TEXT
        self.words = words
        self.text_finder = re.compile(r"(?<![\w-])(" + "|".join(map(re.escape, sorted(words, key=len, reverse=True))) + r")(?!\w)")

    def canonical(self, name):
        return RENAME.get(plain(name), self.country.get(plain(name), name))

    def from_text(self, text):
        """(country, region) from the submitter's place text, or (None, None)."""
        if not text or geo.BLANK.fullmatch(text):
            return None, None
        parts = [plain(p) for p in [text, *re.split(r"[:,;|/()]", text)] if p.strip()]
        for p in parts:
            if p in self.country:
                return self.country[p], self.region.get(self.country[p])
        for p in parts:  # "Yunnan" or "Queensland" alone
            owner = self.state_owner.get(re.sub(r" (province|state|region|city)$", "", p))
            if owner:
                return owner, self.region.get(owner)
        m = WATERS.search(text)
        return (m[0].title(), "Ocean") if m else (None, None)

    def state(self, text, country):
        if not text or country not in self.states:
            return None
        names, codes = self.states[country]
        parts = [p.strip() for p in re.split(r"[:,;/()|]", text)]
        for p in parts[1:] or parts:
            p2 = re.sub(r" (province|state|region)$", "", plain(p))
            if p2 in names:
                return names[p2]
            if p in codes:
                return codes[p]
        rest = plain(" , ".join(parts[1:]))
        m = self.finder[country].search(rest) if country in self.finder else None
        return names[m[1]] if m else None

    def from_study(self, text):
        """The one country a title and abstract name, or None if there are none or several."""
        text = text or ""
        found = {HIDDEN_COUNTRY[m[0]] for m in HIDING.finditer(text) if m[0] in HIDDEN_COUNTRY}
        found |= {self.words[m[1]] for m in self.text_finder.finditer(HIDING.sub(" ", text))}
        found |= {"USA"} if re.search(r"\bU\.S\.", text) else set()
        return found.pop() if len(found) == 1 and not found & AMBIGUOUS else None


# Places read here that the North America catalog takes. One named only in a study's title is not enough.
TAKEN = "region_group = 'North America' and country_source in ('place text', 'coordinates')"


def resolve(con, raw, world):
    """Make run_geo for one catalog: the world outside North America, or North America.

    Both start with geo.resolve, then read again the runs it leaves without a country. The two
    catalogs never share a run, and no run falls between them.
    """
    if world:  # only runs without a country from NCBI can still belong to North America
        con.execute("""create or replace view no_country as select * from located
            where coalesce(country_ncbi, 'uncalculated') = 'uncalculated'""")
        geo.resolve(con, raw, "no_country")
        rest, named = "g.country is null or g.country not in (select unnest(?::varchar[]))", [sorted(geo.NORTH_AMERICA)]
    else:
        geo.resolve(con, raw)
        rest, named = "g.country is null", []
    con.execute(f"create or replace table outside as select l.* from located l left join run_geo g using (acc) where {rest}",
                named)
    regions = dict(con.execute("select country, region from ncbi_country where country <> 'uncalculated'").fetchall())
    admin0, admin1 = geo.Places(f"{raw}/geo/admin0.geojson"), geo.Places(f"{raw}/geo/admin1.geojson")
    names = Names(regions, admin1.props)

    studies = con.execute("""select sra_study, any_value(concat_ws('. ', study_title, study_abstract)) from outside
        where coalesce(country_ncbi, 'uncalculated') = 'uncalculated' group by 1""").fetchall()
    con.register("world_study_df", pd.DataFrame([(s, names.from_study(t)) for s, t in studies],
                                                columns=["sra_study", "study_place"]).astype(object))
    con.execute("create or replace table study_place as select * from world_study_df where study_place is not null")
    keys = "country_ncbi, geo_text, country_ena, latlon_text, lat_text, lon_text, study_place"
    df = con.execute(f"select distinct {keys} from outside left join study_place using (sra_study)").df().astype(object)
    df = df.where(df.notna(), None)

    pairs = [geo.parse_pair(r.latlon_text) or (geo.parse_pair(f"{r.lat_text} {r.lon_text}")
             if r.lat_text is not None and r.lon_text is not None else None) for r in df.itertuples()]
    have = [i for i, p in enumerate(pairs) if p]
    lats, lons = [pairs[i][0] for i in have], [pairs[i][1] for i in have]
    country_at = [names.canonical(p["ADMIN"]) for p in admin0.props] + [None]

    at = dict(zip(have, (country_at[j] for j in admin0.find(lats, lons, 0.5))))
    state_at = dict(zip(have, admin1.find(lats, lons, 0.05)))
    # The same points with a sign flipped, where only the study's text could show that one was lost.
    turn = [i for i in have if df.study_place.iloc[i] and at[i] != df.study_place.iloc[i]]
    flips = [(sy, sx, dict(zip(turn, (country_at[j] for j in admin0.find([sy * pairs[i][0] for i in turn],
                                                                         [sx * pairs[i][1] for i in turn], 0.5)))))
             for sy, sx in ((1, -1), (-1, 1), (-1, -1))]

    rows = []
    for i, r in enumerate(df.itertuples()):
        lat, lon = pairs[i] or (None, None)
        coord, flag, state = at.get(i), None, None
        ncbi = None if r.country_ncbi in (None, "uncalculated") else r.country_ncbi
        text, region = names.from_text(r.geo_text)
        if text is None:
            text, region = names.from_text(r.country_ena)
        if ncbi:
            country, source, region = ncbi, "NCBI", names.region.get(ncbi)
        elif text:
            country, source = text, "place text"
        elif lat is not None and r.study_place and coord != r.study_place and any(f.get(i) == r.study_place for *_, f in flips):
            # No country given, and the coordinates miss the one country the study names only by a lost sign.
            sy, sx = next((sy, sx) for sy, sx, f in flips if f.get(i) == r.study_place)
            country, source, lat, lon, flag = r.study_place, "coordinates", sy * lat, sx * lon, "sign corrected"
            region = names.region.get(country)
        elif lat is not None:
            country, source = coord or "Open ocean", "coordinates"
            region = names.region.get(coord) if coord else "Ocean"
        elif r.study_place:
            country, source, region = r.study_place, "study title or abstract", names.region.get(r.study_place)
        else:
            country = source = None
        if flag is None and country and lat is not None and region != "Ocean":
            if coord is None:
                flag = "coordinates at sea"
            elif coord != country and frozenset((country, coord)) not in SAME:
                flag = f"coordinates fall in {coord}"
        state = names.state(r.geo_text or r.country_ena, country)
        j = state_at.get(i, -1)
        if state is None and flag is None and j >= 0 and names.canonical(admin1.props[j]["admin"]) == country:
            state = admin1.props[j]["name"]
        rows.append((country, source, state, lat, lon, flag, region or "Location unknown"))
    cols = ["country", "country_source", "state", "lat", "lon", "location_flag", "region_group"]
    df[cols] = pd.DataFrame(rows, index=df.index, columns=cols)
    con.register("world_geo_df", df.astype({"lat": float, "lon": float}))
    on = " and ".join(f"l.{k} is not distinct from d.{k}" for k in keys.split(", "))
    con.execute(f"""create or replace table world_geo as select l.acc, {', '.join('d.' + c for c in cols)}
        from (select * from outside left join study_place using (sra_study)) l join world_geo_df d on {on}""")
    if world:
        con.execute(f"create or replace table run_geo as select * from world_geo where not coalesce({TAKEN}, false)")
    else:
        con.execute(f"""create or replace table run_geo as select * from run_geo where acc not in (select acc from world_geo where {TAKEN})
            union all by name select * exclude (region_group) from world_geo where {TAKEN}""")
