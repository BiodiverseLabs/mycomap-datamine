"""Find the place where samples were taken in running text: a study's title and abstract, a sample's own words, or a paper."""
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path += [str(HERE.parent / "catalog"), str(HERE.parent / "papers")]
import geo  # noqa: E402
import geo_world  # noqa: E402
from extract import coordinates_in  # noqa: E402

# Where samples come from, as papers say it
TAKEN = re.compile(r"\b(?:collected|sampled|harvested|obtained|gathered|recruited|enrolled|excavated|cored|isolated) (?:\w+ ){0,6}?(?:from|in|at|on|during|along|across|near)\b"
                   r"|\b(?:located|situated|lies|lying|conducted|carried out|performed|established|grown|planted|cultivated|undertaken) (?:\w+ ){0,3}?(?:in|at|on|near|within|under)\b"
                   r"|\b(?:study|sampling|experimental|field|research|collection) (?:sites?|areas?|stations?|plots?|fields?|locations?|farms?|region)\b|\bfield (?:trial|experiment|survey)|\bbotanical garden|\bnational park"
                   r"|\bnature reserve|\borchard|\bhospital|\bpatients\b|\bvolunteers\b|\bcohort\b", re.I)
SECTION = re.compile(r"method|material|site|sampl|experiment|procedure|design|subject|participant|collection|abstract|title", re.I)
NOT_SECTION = re.compile(r"introduction|discussion|conclusion|reference|acknowledg|fund|author|competing|conflict|statistic|bioinformatic|sequenc|primer|pcr|supplement", re.I)
# Companies, sequencing services and data banks have addresses too
COMPANY = re.compile(r"\([^()]{0,120}\b(?:Inc|Ltd|LLC|GmbH|Corp|Co|Company|Kit|Technolog\w+|Biotech\w*|Scientific|Illumina|Qiagen|Biosciences?|Instruments?|version|software|Sigma|Merck|Thermo\w*|Invitrogen|Omega|MoBio|Takara|TaKaRa|Germany|USA)\b[^()]{0,80}\)"
                     r"|\b(?:Inc|Ltd|LLC|GmbH|Corp|Co)\b\.?,?(?: Ltd\.?)?[^.;()]{0,60}|\b(?:Takara|TaKaRa|Majorbio|Novogene|Personalbio|Macrogen|BGI|Sangon|Allwegene|Biomarker|Illumina|Qiagen|NCBI|SRA|GenBank|UNITE)\b[^.;()]{0,60}", re.I)
# "(Agilent Technologies, Santa Clara, CA, USA)": an address in brackets, without a word for a place in it
BRACKETS = re.compile(r"\((?![^()]*(?:Province|County|Prefecture|District|farm|forest|park|site|station|°))[^()]*,[^()]*\)")
# Several countries in the title: no one place fits the study
WIDE = re.compile(r"\b(?:across|throughout|in|of|around) (?:the )?(?:Europe|Asia|Africa|Eurasia|world|globe|continents?|countries)\b|\bglobal(?:ly)?\b|\bworldwide\b|\bEuropean\b|\bcontinental\b|\bintercontinental\b", re.I)
NOT_TAKEN = re.compile(r"deposit|accession|purchased|manufactur|sequenced (?:at|by)|supplied by|provided by|kindly|software|strain \w+ was|previously described|according to|chromatograph|spectromet|\bcolumn\b|centrifug|\banalyzer|\bstrains?\b|\bcultures? collection|culture medium|"
                       r"\bassay|\bkit\b|\breagent|\blibrar(?:y|ies)\b|\bpipeline|statistic|purified|soil properties|stock cent|\bsupplier|laboratory colony|\bcompany\b|were (?:measured|determined|analy[sz]ed)|cages?\b.{0,40}\b(?:Inc|Ltd)", re.I)


class Reader:
    def __init__(self, raw, regions=None):
        """raw/geo holds admin0.geojson and admin1.geojson from Natural Earth."""
        self.admin0, self.admin1 = geo.Places(f"{raw}/geo/admin0.geojson"), geo.Places(f"{raw}/geo/admin1.geojson")
        known = regions or {self.name(p): p["CONTINENT"] for p in self.admin0.props}
        self.names = geo_world.Names(known, self.admin1.props)
        # Provinces and states whose name belongs to one country only, as written with capitals
        words, plural = {}, Counter()
        for p in self.admin1.props:
            country = self.names.canonical(p["admin"])
            for n in {p.get("name"), p.get("name_en")} - {None, ""}:
                n = re.sub(r" (Province|State|Region|Prefecture|County|District)$", "", n)
                if len(n) >= 5 and n[0].isupper():
                    words.setdefault(n, set()).add(country)
        self.words = {**{w: next(iter(c)) for w, c in words.items() if len(c) == 1 and geo_world.plain(w) not in self.names.country and w not in COMMON},
                      **CITIES}
        self.finder = re.compile(r"(?<![\w-])(" + "|".join(map(re.escape, sorted(self.words, key=len, reverse=True))) + r")(?![\w])")

    def name(self, props):
        return geo_world.RENAME.get(geo_world.plain(props["ADMIN"]), props["ADMIN"])

    def country_at(self, lat, lon):
        i = self.admin0.find([lat], [lon], 0.3)[0]
        return self.name(self.admin0.props[i]) if i >= 0 else None

    def countries(self, text):
        """{country: [words that name it]} for every country, province or large city in a text."""
        found = {}
        for m in geo_world.HIDING.finditer(text):
            if m[0] in geo_world.HIDDEN_COUNTRY:
                found.setdefault(geo_world.HIDDEN_COUNTRY[m[0]], []).append(m[0])
        rest = geo_world.HIDING.sub(" ", text)
        for m in self.names.text_finder.finditer(rest):
            if m[1] not in geo_world.AMBIGUOUS:
                found.setdefault(self.names.words[m[1]], []).append(m[1])
        for m in self.finder.finditer(rest):
            found.setdefault(self.words[m[1]], []).append(m[1])
        return found

    def record(self, text):
        """(country, words) when a title, abstract or sample name points to one country, else (None, None)."""
        found = self.countries(text or "")
        if len(found) != 1:
            return None, None
        country, words = next(iter(found.items()))
        return country, "; ".join(dict.fromkeys(words))

    def paper(self, paragraphs):
        """(country, share, words, best sentence, [(lat, lon, as written)]) from the sentences of a paper that say where samples came from.

        A pair of coordinates counts as three sentences. Share is the part of the evidence that agrees with the answer.
        """
        votes, why, spots = Counter(), {}, []
        for section, text in paragraphs:
            here = section or ""
            if NOT_SECTION.search(here) and not SECTION.search(here):
                continue
            weight = 2 if SECTION.search(here) else 1
            for s in re.split(r"(?<=[a-z0-9)\]°NSEW]\.)\s+(?=[A-Z])", text):
                if len(s) > 1500:
                    continue
                pairs = coordinates_in(s)
                if not pairs and (not TAKEN.search(s) or NOT_TAKEN.search(s)):
                    continue
                for lat, lon, written, _ in pairs:
                    c = self.country_at(lat, lon)
                    if c:
                        votes[c] += 3 * weight
                        why.setdefault(c, []).append((3 * weight, written, s))
                        spots.append((lat, lon, written, c))
                for c, words in self.countries(BRACKETS.sub(" ", COMPANY.sub(" ", s))).items():
                    votes[c] += weight
                    why.setdefault(c, []).append((weight, "; ".join(dict.fromkeys(words)), s))
        if not votes:
            return None
        if any(section == "Title" and WIDE.search(text) for section, text in paragraphs):
            votes["several countries"] = sum(votes.values())  # half of the evidence, so the answer is left for a person to check
        country, n = next((c, n) for c, n in votes.most_common() if c in why)
        best = max(why[country], key=lambda x: x[0])
        words = "; ".join(dict.fromkeys(w for _, x, _ in why[country] for w in x.split("; ")))[:200]
        return country, n / sum(votes.values()), n, words, best[2][:500], [x for x in spots if x[3] == country]


# Names of provinces that are also ordinary words, people or products
COMMON = {"Central", "Eastern", "Western", "Northern", "Southern", "North", "South", "Center", "Centre", "Capital", "Islands", "Coast", "Union", "Santa",
          "Nature", "Lakes", "Highlands", "Littoral", "Plateau", "Plateaux", "Savanes", "Maritime", "Valle", "Colon", "Victoria", "Santiago", "Paris", "Florida",
          "Amazonas", "Cordoba", "Granada", "Limon", "Orange", "Reading", "Sucre", "Bolivar", "Atlantic", "Pacific", "Delta", "River", "Rivers", "Plate", "Cross",
          "Trans", "Upper", "Lower", "Midlands", "Border", "Borders", "Bacteria", "Moore", "Darwin", "Lincoln", "Washington", "Georgia", "Montana", "Bergen", "Mountain", "Nacional", "Nelson", "Ararat", "National", "Federal"}
CITIES = {c: k for k, names in {
    "China": "Beijing Shanghai Nanjing Wuhan Kunming Lanzhou Harbin Guangzhou Shenzhen Hangzhou Chengdu Chongqing Xishuangbanna Changsha Zhengzhou Nanchang Hefei "
             "Shenyang Changchun Urumqi Xi'an Qingdao Jinan Fuzhou Xiamen Guiyang Nanning Haikou Yinchuan Xining Lhasa Taiyuan Shijiazhuang Hohhot Yangling Yingtan",
    "Japan": "Tokyo Kyoto Osaka Tsukuba Sapporo Yokohama Nagoya", "India": "Delhi Mumbai Kolkata Chennai Bangalore Bengaluru Hyderabad Pune",
    "South Korea": "Seoul Busan Suwon Daejeon Jeonju", "Brazil": "Brasilia Viçosa Manaus Piracicaba Curitiba", "Germany": "Berlin Munich Halle Jena Leipzig Göttingen Cologne",
    "Taiwan": "Taipei Taichung Kaohsiung", "Pakistan": "Lahore Islamabad Karachi Faisalabad", "Switzerland": "Zurich Zürich Lausanne Basel",
    "United Kingdom": "London Edinburgh Glasgow Manchester Rothamsted", "Netherlands": "Wageningen Amsterdam Utrecht", "Sweden": "Uppsala Umeå Stockholm",
    "Belgium": "Leuven Ghent Brussels", "Australia": "Sydney Melbourne Brisbane Perth Adelaide"}.items() for c in names.split()}
