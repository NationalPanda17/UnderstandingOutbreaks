"""Event-based outbreak reports: connectors, disease normalization, offline geocoding, grouping, status, ranking.

Design rules enforced here:
  * a disease is never guessed: unmapped names go to "other" and raise a GitHub issue;
  * locations come only from the project's own gazetteer, and carry an explicit precision;
  * status words ("ongoing", "declared over") are used only when the source text says so;
  * counts are taken only from the notice text, with the exact quoted phrase kept next to them;
  * source text is not redistributed: only titles, links, and short quoted phrases are published.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import math
import re
import unicodedata
import xml.etree.ElementTree as ET

from .core import Fetch, PipelineError, SchemaChange, archive_raw, http_get

# v2: the kind of source counts for more (0.20, was 0.10) and breadth for less (0.05, was 0.10), so that a standing
# travel notice, which is re-dated often and states no counts, does not sit above a WHO outbreak notice with counts.
# recency = exp(-days / recency_efold_days): an e-folding scale (the score falls to 37% after that many days), not a
# half-life. cases and deaths are log10-scaled and reach their maximum at 100,000 and 10,000. An event with no
# country listed scores 0 on breadth.
RANK_METHOD = {"name": "active_rank", "version": "2",
               "weights": {"recency": 0.40, "cases": 0.25, "deaths": 0.10, "countries": 0.05, "source_type": 0.20},
               "recency_efold_days": 30, "cases_saturate_at": 100000, "deaths_saturate_at": 10000, "countries_saturate_at": 5,
               "active_window_days": 180}
# A single notice listing more countries than this is treated as a regional or global notice (see group_events).
MAX_NOTICE_COUNTRIES = 10
GROUP_METHOD = {"name": "group_by_disease_place_gap", "version": "4", "max_gap_days": 120, "merge_countryless": True,
                "max_notice_countries": MAX_NOTICE_COUNTRIES, "global_notices_stay_separate": True}
# Titles about the world or a region, and titles about an outbreak in several countries that they do not name.
WIDE_TITLE_RX = re.compile(r"\b(?:global|globe|worldwide|world|international|regions?|regional|continents?|hemisphere|africa|african|americas?|caribbean|europe|european|eu/eea|"
                           r"asia|asian|pacific|oceania|mediterranean|balkans?|sahel|middle east(?! respiratory)|(?:several|multiple|many|various) (?:countries|locations|areas))\b", re.I)
MULTI_TITLE_RX = re.compile(r"\bmulti[- ]?(?:country|countries|locations?)\b", re.I)
# A traveller's country of return is not where the outbreak is.
TRAVEL_TITLE_RX = re.compile(r"\b(?:travel(?:l?ers?|l?ed|l?ing)?|return(?:ing|ed)|imported|acquired in|ex-(?=\w))", re.I)
PLACE_METHOD = {"name": "title_place", "version": "2"}
# What the titles say about the area when no notice of the event names a country. Nothing is inferred from the text.
SCOPE_METHOD = {"name": "title_scope", "version": "1"}
GLOBAL_TITLE_RX = re.compile(r"[-–—]\s*global(?:\s+(?:situation|update|overview))?\s*$|^level \d\s*[-–—]\s*global\b|\bworldwide overview\b", re.I)
MULTI_TITLE_RX = re.compile(r"\bmulti-?\s?country\b|[-–—]\s*(?:Europe|East, West,? and Central Africa)\s*$", re.I)
WHO_REGION_TITLE_RX = {
    "who_afr": re.compile(r"\bAfrican Region\b", re.I), "who_amr": re.compile(r"\bRegion of the Americas\b", re.I),
    "who_emr": re.compile(r"\bEastern Mediterranean Region\b", re.I), "who_eur": re.compile(r"\bEuropean Region\b", re.I),
    "who_sea": re.compile(r"\bSouth-?\s?East Asia Region\b", re.I), "who_wpr": re.compile(r"\bWestern Pacific Region\b", re.I)}
GEOCODE_METHOD = {"name": "gazetteer_match", "version": "4"}
SUMMARY_METHOD = {"name": "template_summary", "version": "1"}
COUNT_METHOD = {"name": "regex_count_extraction", "version": "2"}
# A figure is attributed to one country only when the sentence that states it names that country and no other.
COUNTRY_COUNT_METHOD = {"name": "single_country_sentence_count", "version": "1", "max_sentence_chars": 320,
                        "requires": "a totals phrase; no increment, subset or caption wording; no earlier year"}
# A reading becomes a published number only when an entry in config/count_reviews.yaml confirms or corrects it. Until then
# the notice's own sentence is shown without a figure. In an audit of all 182 readings (December 2026) 68 were wrong.
REVIEW_METHOD = {"name": "count_review_gate", "version": "1", "publishes": "readings confirmed, corrected or added in config/count_reviews.yaml"}
TOTAL_CUE_RX = re.compile(r"\b(total of|a total|cumulative|cumulatively|as of|to date|so far|since the (?:start|beginning))\b", re.I)
INCREMENT_CUE_RX = re.compile(r"\b(additional|new|further|another|more|increase of|rise of|of (?:these|which|whom)|among (?:these|them))\b", re.I)
# Captions of figures and tables run into the next sentence once the page is flattened to text: never read them.
CAPTION_CUE_RX = re.compile(r"\b(figure|table|map|distribution of|epidemic curve|source:)\b", re.I)
YEAR_RX = re.compile(r"\b(19\d{2}|20\d{2})\b")
NO_RECENT_UPDATE_DAYS = 90
# Words that say what kind of place a name is. The second group is used for districts too; the first never is.
FIRST_LEVEL = r"(?:provinces?|regions?|states?|governorates?|departments?|prefectures?|oblasts?|divisions?|territor(?:y|ies))"
SECOND_LEVEL = r"(?:(?:health )?(?:districts?|zones?)|count(?:y|ies)|municipalit(?:y|ies)|communes?)"
_WORD = r"[A-ZÀ-ÖØ-Þ][\w'’\-]*"
_NAME = rf"{_WORD}(?:[ -](?:{_WORD}|of|de|del|du|da|do|la|el|al)(?=[ ,.;:)(-]|$))*"
_ITEM = rf"{_NAME}(?:\s*\([^()]{{0,40}}\))?"
_LIST = rf"{_ITEM}(?:(?:,\s*(?:and\s+)?|\s+and\s+){_ITEM})*"
_UNIT = rf"(?P<unit>(?i:{FIRST_LEVEL}|{SECOND_LEVEL}))"
# "Jagtial and Karimnagar districts" / "the States of Hamburg and Schleswig-Holstein" / "eight provinces: Ituri, Tshopo"
PLACE_LISTS = [re.compile(rf"(?P<list>{_LIST})\s+{_UNIT}\b(?!\s+(?:Public|Health|Department|Ministry|University|Laborator|Hospital|Institute|Government|Part))"),
               re.compile(rf"\b{_UNIT}\s+of\s+(?:the\s+)?(?P<of>{_LIST})"),
               re.compile(rf"\b{_UNIT}[^.:;()]{{0,60}}[:(]\s*(?P<list>{_LIST})")]
# "three cases, including one death, in Urumqi, Xinjiang": the cases, then at once the city and its region
CASES_IN_CITY_RX = re.compile(rf"\b(?i:cases?|deaths?|infections?|outbreaks?)\b(?P<between>[^.;:]{{0,40}}?)\bin\s+(?P<city>{_NAME}),\s+(?P<region>{_NAME})")
ELSEWHERE_RX = re.compile(r"\b(?:travel\w*|hospital\w*|treat\w*|laborator\w*|admitted|arriv\w*|visit\w*|return\w*|not?|without)\b", re.I)
# Sentences about earlier years, other outbreaks or where a disease might go do not say where this one is.
BACKGROUND_RX = re.compile(r"\b(?:since (?:19|20)\d\d|historically|history of|in the past|endemic|previous(?:ly)? (?:reported|affected|documented)? ?outbreaks?|risk of|could|might|neighbou?ring|bordering|recommend\w*|advis\w*)\b", re.I)


def strip_html(s: str | None) -> str:
    if not s:
        return ""
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def fold(s: str) -> str:
    """Lower-case, strip accents and normalise punctuation for matching."""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").lower()
    s = s.replace("’", "'").replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", s).strip()


IMG_RX = re.compile(r"<img\b[^>]*>", re.I)
ATTR_RX = re.compile(r'\b(src|title|alt)\s*=\s*"([^"]*)"', re.I)


def table_images(markup: str) -> list[dict]:
    """Images in a notice that the source itself labels as a table (in the title, alt text or file name).

    Many notices publish their per-country figures as a picture of a table. The site never reads pictures: it lists
    them so that a person can read them and record the figures in ``config/count_reviews.yaml``.
    """
    out = []
    for tag in IMG_RX.findall(markup or ""):
        attrs = {k.lower(): html.unescape(v) for k, v in ATTR_RX.findall(tag)}
        label = attrs.get("title") or attrs.get("alt") or ""
        name = attrs.get("src", "").split("?")[0].rsplit("/", 1)[-1]
        if re.search(r"\btable\b", label, re.I) or re.search(r"(^|[-_.])table([-_.\d]|$)", name, re.I):
            out.append({"label": label.strip()[:160], "src": attrs.get("src", "")})
    return out


# ----------------------------------------------------------------------------- connectors

def fetch_who_don(ds: dict, registry: dict) -> list[Fetch]:
    base = ds["url"].format(start=ds["start"])
    out, skip, top = [], 0, 100
    while True:
        url = f"{base}&$top={top}&$skip={skip}"
        content, headers = http_get(url)
        out.append(archive_raw(ds, registry, url, content, headers, part=f"s{skip}"))
        try:
            n = len(json.loads(content).get("value", []))
        except json.JSONDecodeError as e:
            raise SchemaChange(f"WHO DON: response is not JSON: {e}")
        if n < top:
            break
        skip += top
        if skip > 10000:
            raise PipelineError("WHO DON: too many pages")
    return out


def parse_who_don(ds: dict, content: bytes, fetch_id: str) -> list[dict]:
    doc = json.loads(content)
    if "value" not in doc:
        raise SchemaChange("WHO DON: OData 'value' array missing", expected=["value"], found=list(doc))
    need = ["DonId", "Title", "PublicationDate", "UrlName", "Summary", "Overview"]
    out = []
    for r in doc["value"]:
        missing = [c for c in need if c not in r]
        if missing:
            raise SchemaChange("WHO DON: fields missing", expected=need, found=list(r))
        title = (r.get("OverrideTitle") if r.get("UseOverrideTitle") and r.get("OverrideTitle") else r["Title"]) or r["Title"]
        # WHO re-issued its archive of older notices (1996 onwards) with new values in "PublicationDate".
        # "PublicationDateAndTime" keeps the date the notice was first published, so that is the date used.
        listed = str(r["PublicationDate"])[:10]
        first = str(r.get("PublicationDateAndTime") or "")[:10]
        published = first if re.fullmatch(r"\d{4}-\d{2}-\d{2}", first) else listed
        out.append({
            "report_id": f"who_don:{r['DonId'] or r['UrlName']}", "source_id": ds["source_id"], "dataset_id": ds["id"],
            "title": title.strip(), "url": ds["item_url"].format(UrlName=r["UrlName"]),
            "published": published, "last_modified": str(r.get("LastModified") or "")[:19],
            **({"reissued": listed} if listed != published else {}),
            "text": (strip_html(r.get("Summary")) + " " + strip_html(r.get("Overview"))).strip(),
            # WHO's assessment, advice and response. Kept apart so that no count, place or status is ever read from them:
            # a person quotes from them in config/who_statements.yaml, and the quote is checked against this text.
            "context_text": " ".join(strip_html(r.get(k)) for k in ("Assessment", "Advice", "Response")).strip(),
            # WHO's "Epidemiology" field is background on the disease (history, global estimates), so it is never read
            # for counts: a figure from it would describe another time or place.
            "table_images": table_images(r.get("Overview") or ""),
            "fetch_id": fetch_id, "raw_record_ref": f"DonId={r['DonId'] or r['UrlName']}", "countries_hint": None,
            "source_weight": ds.get("source_type_weight", 1.0),
        })
    return out


def fetch_cdc_travel(ds: dict, registry: dict) -> list[Fetch]:
    content, headers = http_get(ds["url"])
    return [archive_raw(ds, registry, ds["url"], content, headers)]


def parse_cdc_travel(ds: dict, content: bytes, fetch_id: str) -> list[dict]:
    try:
        root = ET.fromstring(content)
    except ET.ParseError as e:
        raise SchemaChange(f"CDC travel notices: feed is not XML: {e}")
    items = root.findall("./channel/item")
    if root.find("./channel") is None:
        raise SchemaChange("CDC travel notices: RSS channel missing", expected=["channel/item"], found=[root.tag])
    out = []
    for it in items:
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        pub = it.findtext("pubDate")
        if not title or not link or not pub:
            raise SchemaChange("CDC travel notices: item fields missing", expected=["title", "link", "pubDate"],
                               found=[c.tag for c in it])
        d = dt.datetime.strptime(pub.strip()[:25].strip(), "%a, %d %b %Y %H:%M:%S").date()
        desc = strip_html(it.findtext("description"))
        hint = None
        m = re.search(r"Country List\s*:\s*(.+?)(?:Country List\s*:|$)", desc)
        if m:
            hint = m.group(1).strip()
        text = re.split(r"Country List\s*:", desc)[0].strip()
        slug = link.rstrip("/").split("/")[-1]
        out.append({
            "report_id": f"cdc_travel:{slug}:{d.isoformat()}", "source_id": ds["source_id"], "dataset_id": ds["id"],
            "title": title, "url": link, "published": d.isoformat(), "last_modified": d.isoformat(),
            "text": text, "fetch_id": fetch_id, "raw_record_ref": f"guid={link};pubDate={d.isoformat()}",
            "countries_hint": hint, "source_weight": ds.get("source_type_weight", 0.6),
        })
    return out


def parse_rss_notices(ds: dict, content: bytes, fetch_id: str) -> list[dict]:
    """A plain RSS feed of notices (title, link, pubDate, description), one item per notice.

    The feed carries no country list, so countries come only from the title's place part, if it has one. With
    ``require_disease: true`` in the dataset config, the build keeps only items whose title names a disease in the
    vocabulary: a general feed also carries items that are not about one disease, and those are not events.
    """
    label = ds.get("label", ds["id"])
    try:
        root = ET.fromstring(content)
    except ET.ParseError as e:
        raise SchemaChange(f"{label}: feed is not XML: {e}")
    if root.find("./channel") is None:
        raise SchemaChange(f"{label}: RSS channel missing", expected=["channel/item"], found=[root.tag])
    out = []
    for it in root.findall("./channel/item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        pub = (it.findtext("pubDate") or "").strip()
        if not title or not link or not pub:
            raise SchemaChange(f"{label}: item fields missing", expected=["title", "link", "pubDate"], found=[c.tag for c in it])
        try:
            d = dt.datetime.strptime(pub[:25].strip(), "%a, %d %b %Y %H:%M:%S").date()
        except ValueError as e:
            raise SchemaChange(f"{label}: unreadable pubDate {pub!r}: {e}")
        slug = link.rstrip("/").split("/")[-1]
        out.append({
            "report_id": f"{ds['source_id']}:{slug}:{d.isoformat()}", "source_id": ds["source_id"], "dataset_id": ds["id"],
            "title": title, "url": link, "published": d.isoformat(), "last_modified": d.isoformat(),
            "text": strip_html(it.findtext("description")), "fetch_id": fetch_id, "raw_record_ref": f"guid={link};pubDate={d.isoformat()}",
            "countries_hint": None, "source_weight": ds.get("source_type_weight", 0.6),
        })
    return out


FETCHERS = {"who_don": fetch_who_don, "cdc_travel": fetch_cdc_travel, "rss_notices": fetch_cdc_travel}
PARSERS = {"who_don": parse_who_don, "cdc_travel": parse_cdc_travel, "rss_notices": parse_rss_notices}


# ----------------------------------------------------------------------------- disease normalization

class DiseaseNormalizer:
    """Declarative alias matching. The longest alias wins; nothing is inferred beyond the mapping table."""

    def __init__(self, diseases_doc: dict):
        self.alias: list[tuple[str, str, re.Pattern]] = []
        for d in diseases_doc["diseases"]:
            for a in d.get("aliases", []):
                f = fold(a)
                self.alias.append((f, d["id"], re.compile(r"(?<![a-z0-9])" + re.escape(f) + r"(?![a-z0-9])")))
        self.alias.sort(key=lambda x: -len(x[0]))
        self.reviewed_notices = {str(n["report_id"]): n for n in diseases_doc.get("reviewed_notices", [])}
        # Names a person reviewed and left unclassified: exact match only, never mapped, never re-raised as an issue.
        self.reviewed_unclassified = {fold(n) for n in diseases_doc.get("reviewed_unclassified", [])}

    def normalize(self, text: str) -> tuple[str | None, str | None]:
        """Return (disease_id, matched_alias) or (None, None)."""
        f = fold(text)
        best = None
        for alias, did, rx in self.alias:
            m = rx.search(f)
            if m and (best is None or len(alias) > len(best[0]) or (len(alias) == len(best[0]) and m.start() < best[2])):
                best = (alias, did, m.start())
        return (best[1], best[0]) if best else (None, None)


def title_parts(title: str) -> tuple[str, str]:
    """Split a notice title into (disease part, place part). Handles 'X - Place', 'X in Place', 'Level N - X in Place'."""
    t = re.sub(r"^Level\s+\d\s*[-–]\s*", "", title.strip())
    t = re.sub(r"^(Alert|Watch|Warning)\s*[-–]\s*", "", t)
    for sep in (" – ", " - ", " — ", " | "):
        if sep in t:
            a, b = t.split(sep, 1)
            return a.strip(), b.strip()
    m = re.search(r"\s+in\s+(?=[A-Z])", t)
    if m:
        return t[:m.start()].strip(), t[m.end():].strip()
    return t, ""


def title_place(title: str, geocoder) -> tuple[str, list[str]] | None:
    """(disease part, countries) of a title whose place is not set off by a spaced dash (method ``title_place`` v2).

    Sources write "Nipah virus infection-India", "coronavirus –Oman", "Mpox clade Ia, Germany" or "Disease in the
    Republic of South Sudan". The place part is the shortest end of the title, after a dash, a comma or "in", that
    names every country the whole title names, so "vaccine-derived" and "Guinea-Bissau" are never split. A title about
    returning travellers names no place.
    """
    named = geocoder.countries(title)
    if not named or TRAVEL_TITLE_RX.search(title):
        return None
    for m in reversed(list(re.finditer(r"\s*[-–—,]\s*|\s+in\s+(?:the\s+)?", title))):
        if set(geocoder.countries(title[m.end():])) == set(named):
            return title[:m.start()].strip(), geocoder.countries(title[m.end():])
    return None


# ----------------------------------------------------------------------------- geocoding (offline)

class Geocoder:
    def __init__(self, places: dict, aliases_doc: dict, gazetteer: dict):
        self.places = places
        self.gaz = gazetteer
        self._index: dict = {}
        names: list[tuple[str, str]] = []
        for iso3, p in places.items():
            names.append((fold(p["name"]), iso3))
        for iso3, al in aliases_doc.get("aliases", {}).items():
            if iso3 in places:
                names += [(fold(a), iso3) for a in al]
        seen = {}
        for n, iso3 in names:
            seen.setdefault(n, iso3)
        self.country_names = sorted(seen.items(), key=lambda x: -len(x[0]))
        self.country_rx = [(iso3, re.compile(r"(?<![a-z])" + re.escape(n) + r"(?![a-z])")) for n, iso3 in self.country_names]

    # Names of pathogens and diseases that contain a place name: they never name the country.
    PATHOGEN_RX = re.compile(r"\b(?:crimean[- ]congo|sudan (?:ebola ?)?virus|sudan ebola\w*|zaire ebola\w*|guinea worm)\b")

    def countries(self, text: str) -> list[str]:
        """ISO3 codes named in ``text``; longer names are matched first and masked so 'Guinea' cannot match inside 'Guinea-Bissau'."""
        f = self.PATHOGEN_RX.sub(lambda m: "#" * len(m.group(0)), fold(text))
        found: list[tuple[int, str]] = []
        for iso3, rx in self.country_rx:
            for m in list(rx.finditer(f)):
                found.append((m.start(), iso3))
                f = f[:m.start()] + "#" * (m.end() - m.start()) + f[m.end():]
        out = []
        for _, iso3 in sorted(found):
            if iso3 not in out:
                out.append(iso3)
        return out

    def leftover(self, text: str) -> str:
        """What remains of a list of places once the countries, "and", "the" and punctuation are taken out."""
        f = fold(re.sub(r"\([^)]*\)", " ", text))
        for _, rx in self.country_rx:
            f = rx.sub(" ", f)
        return re.sub(r"\b(?:and|the)\b|[\s,.&]+", " ", f).strip()

    def _find(self, name: str, countries: list[str], districts: bool) -> tuple[str, str, dict] | None:
        """(iso3, precision, gazetteer entry) for a name that fits exactly one region (or, when called a district, one district) of these countries."""
        words = name.split()
        for k in range(len(words)):      # "In Ituri" at the start of a sentence: drop words from the left until a name fits
            f = " ".join(re.sub(r"[-’']", " ", fold(" ".join(words[k:]))).split())
            forms = {f, re.sub(r"\bnord\b", "north", re.sub(r"\bsud\b", "south", f))}
            if len(f) < 4:
                return None
            for level in ("admin2", "admin1") if districts else ("admin1",):
                hits = {(c, e["geonameid"]): e for c in countries for g in forms for e in self.index(level).get(c, {}).get(g, [])}
                if len(hits) == 1:
                    (iso3, _), e = next(iter(hits.items()))
                    return iso3, level, e
                if hits:
                    return None          # two places share the name: not guessed
        return None

    def index(self, level: str) -> dict[str, dict[str, list[dict]]]:
        """country -> plain name -> gazetteer entries, without generic words ("Al Mayadin District" is "al mayadin")."""
        if level not in self._index:
            out: dict = {}
            for iso3, rows in (self.gaz.get(level) or {}).items():
                t = out.setdefault(iso3, {})
                for e in rows:
                    for nm in {e["name"], e["ascii"]}:
                        f = " ".join(re.sub(r"[-’']", " ", fold(nm)).split())
                        for g in {f, re.sub(rf"^(?:{FIRST_LEVEL}|{SECOND_LEVEL}) (?:of |de )?|\s(?:{FIRST_LEVEL}|{SECOND_LEVEL})$", "", f)}:
                            if e not in t.setdefault(g, []):
                                t[g].append(e)
            self._index[level] = out
        return self._index[level]

    def locate(self, countries: list[str], text: str, year: int | None = None) -> list[dict]:
        """Derived locations with explicit precision (``gazetteer_match``).

        A region or district is placed only when the notice calls it one ("Ituri and Tshopo provinces", "districts of A and B",
        "eight provinces: A, B and C"), its name fits exactly one place of the countries the notice is about, and the sentence is not
        background: about an earlier year, another outbreak, or where the disease could go. A place that shares its country's name
        needs the word after it ("Mexico State"), because "a region of Mexico" is any region. A city is placed when the notice
        calls it one, or puts the cases "in Urumqi, Xinjiang": a city followed by the region it lies in.
        """
        locs, common = [], {"method": GEOCODE_METHOD["name"], "method_version": GEOCODE_METHOD["version"]}
        for iso3 in countries:
            p = self.places.get(iso3)
            if not p or not p.get("centroid"):
                locs.append({"iso3": iso3, "precision": "country", "lon": None, "lat": None, "name": p["name"] if p else iso3, **common,
                             "source_ids": ["geonames"], "note": "no boundary centroid available"})
            else:
                locs.append({"iso3": iso3, "precision": "country", "lon": p["centroid"][0], "lat": p["centroid"][1], "name": p["name"], **common,
                             "source_ids": ["naturalearth", "geonames"], "gazetteer_ref": f"country:{iso3}"})
        located = [c for c in countries if (self.places.get(c) or {}).get("centroid")]
        country_names = {n for n, _ in self.country_names}
        found: dict = {}
        for sent in SENTENCE_RX.split(text):
            if BACKGROUND_RX.search(sent) or EARLIER_OUTBREAK_RX.search(sent) or (year and any(int(y) < year for y in YEAR_RX.findall(sent))):
                continue
            for rx in PLACE_LISTS:
                for m in rx.finditer(sent):
                    districts = bool(re.fullmatch(SECOND_LEVEL, m.group("unit"), re.I))
                    names = m.groupdict().get("list") or m.groupdict().get("of") or ""
                    for name in re.split(r",\s*(?:and\s+)?|\s+and\s+", re.sub(r"\s*\([^()]*\)", "", names)):
                        if "of" in m.re.groupindex and fold(name) in country_names:
                            continue
                        # "Al-Mayadin District, Deir Ez Zor Governorate": the first name brings its own word
                        own = re.fullmatch(rf"(.+?)\s+(?i:({FIRST_LEVEL})|({SECOND_LEVEL}))", name.strip())
                        hit = self._find(own.group(1), located, bool(own.group(3))) if own else self._find(name.strip(), located, districts)
                        if hit:
                            found.setdefault((hit[0], hit[1], hit[2]["geonameid"]), (*hit, sent))
            for m in CASES_IN_CITY_RX.finditer(NEGATED_RX.sub(" ", sent)):
                if ELSEWHERE_RX.search(m.group("between")):
                    continue
                region = self._find(m.group("region"), located, False)
                same = [c for c in self.gaz.get("cities", {}).get(region[0], []) if c.get("admin1") == region[2]["code"]
                        and fold(m.group("city")) in (fold(c["name"]), fold(c["ascii"]))] if region else []
                if len(same) == 1:       # the city lies in the region named after it, and only one city there has the name
                    found.setdefault((region[0], "point", same[0]["geonameid"]), (region[0], "point", same[0], sent))
            # The longest name first, and out of the text once it is found: "San Miguel de Tucuman" is not also "San Miguel".
            fs = fold(sent)
            cities = [(fold(c["ascii"]), iso3, c) for iso3 in located for c in self.gaz.get("cities", {}).get(iso3, [])]
            for size in sorted({len(nm) for nm, _, _ in cities if nm in fs}, reverse=True):
                for nm, iso3, c in [x for x in cities if len(x[0]) == size]:
                    if len(nm) >= 5 and nm in fs and (re.search(r"(?:city|town|municipality) of " + re.escape(nm) + r"(?![a-z])", fs)
                                                      or re.search(r"(?<![a-z])" + re.escape(nm) + r" (?:city|town|municipality)(?![a-z])", fs)):
                        found.setdefault((iso3, "point", c["geonameid"]), (iso3, "point", c, sent))
                for nm in {x[0] for x in cities if len(x[0]) == size}:
                    fs = re.sub(r"(?<![a-z])" + re.escape(nm) + r"(?![a-z])", "#" * size, fs)
        for iso3, precision, e, sent in found.values():
            locs.append({"iso3": iso3, "precision": precision, "lon": e["lon"], "lat": e["lat"], "name": e["name"], **({"admin1_code": e["code"]} if precision == "admin1" else {}),
                         **({"admin2_code": e["code"]} if precision == "admin2" else {}), **common, "quote": sent.strip()[:320], "source_ids": ["geonames"], "gazetteer_ref": f"geonames:{e['geonameid']}",
                         "note": "city named in the notice; the position is the city, not a case location" if precision == "point"
                         else "position is the population-weighted centre of listed cities in this unit"})
        return locs


# ----------------------------------------------------------------------------- counts, status (only what the text says)

# A count never starts inside a word or another number: "COVID-19 cases", "H5N1 cases", "4.5 cases per 100 000" and the
# second half of "10-12 cases" are not counts ("124 cases/12 deaths" are two). Neither are a type or clade ("type 2 cases")
# and the year in "in 2025 cases rose".
_START = r"(?:(?<=cases[,/\-\u2010-\u2015])|(?<![\w.,/\-\u2010-\u2015]))(?<!covid )(?<!type )(?<!clade )"
_NOT_A_YEAR = r"(?!(?:(?<=\bin )(?<!resulted in )(?<!resulting in )|(?<=\bby )|(?<=\bsince )|(?<=\bduring ))(?:19|20)\d\d\s+(?:cases|deaths)\b)"
NUM = _START + _NOT_A_YEAR + r"(\d{1,3}(?:[,   ]\d{3})+|\d+)"
CASE_RX = re.compile(NUM + r"\s+((?:(?:laboratory[- ]confirmed|lab[- ]confirmed|confirmed|suspected|probable|cumulative|human|new|total|reported|and|or|,)\s+){0,5})cases\b(?!\s+per\b)", re.I)
DEATH_RX = re.compile(NUM + r"\s+((?:(?:confirmed|suspected|probable|related|associated|reported|and|or|,)\s+){0,3})deaths\b(?!\s+per\b)", re.I)
# "Declared over" is read only from sentences of a few known forms that name the country (see endings_from_text).
# Showing an outbreak as over when it is not is worse than missing an ending, so everything else is left out.
_OBJECT = r"(?P<object>(?:[^\s,.;:]+ ){0,9}?)outbreaks?\b"
ENDING_FORMS = [
    # Nigeria declared the end of its imported BVD outbreak
    ("before", re.compile(r"\b(?:declared|announced) the (?:official )?end of (?:the|its) " + _OBJECT, re.I)),
    # the Ebola disease outbreak in Kenya was declared over
    ("inside", re.compile(r"\bthe " + _OBJECT + r" in (?P<place>[^.;:]{3,70}?) (?:was|has been) (?:officially )?declared over\b", re.I)),
    # outbreaks ... were declared over in Chad, Guinea and Mauritius
    ("after", re.compile(r"\boutbreaks?\b(?:(?!\b(?:in|of)\b)[^.;:])*\bdeclared over in (?P<place>[^.;:]{3,200})", re.I)),
]
# Who declares: the country itself or its health ministry, government or health authorities, after an optional date.
DECLARER_RX = re.compile(r"\b(?:although|the|of|officially|ministry of (?:public )?health|moh|government|(?:national )?(?:public )?health authorities)\b", re.I)
# What may follow "the end of the outbreak": how it ended, never where or among whom.
AFTER_ENDING_RX = re.compile(r"\s*(?:\([^)]*\)\s*)?(?:$|[.,;]|after\b|following\b|since\b|as per\b|which had been declared\b|on (?:\d|" + "|".join(["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"])
                             + r")|that (?:had )?affected\b|caused by\b|of\b|in the country\b)")
WHERE_RX = re.compile(r"\b(?:in|across|affecting|among|within|throughout)\b(?! the country\b)", re.I)
SPECIES_RX = re.compile(r"\b(bundibugyo|sudan|zaire|ta[iï] forest)\b(?= (?:ebola|virus))", re.I)
OBJECT_WORDS = {"documented", "imported", "current", "reported", "recent", "confirmed"}
NOT_YET_RX = re.compile(r"\b(?:not|never|yet|will|would|can|could|should|must|may be|might|until|unless|once|if|before|required|expected|due to be|to be)\b"
                        r"|\b(?:after|since|following) the (?:official )?(?:end|declaration)\b", re.I)
EARLIER_OUTBREAK_RX = re.compile(r"\b(?:last|latest|most recent|previous|earlier|past|prior) (?:[\w-]+ ){0,3}outbreaks?\b|\bprior to the current\b"
                                 r"|\b(?:new|current) (?:[\w-]+ ){0,2}outbreak\b|\bthis is the\b", re.I)
# Wording that the outbreak goes on or has started again.
STILL_GOING_RX = re.compile(r"\bongoing (?:[\w-]+ ){0,3}(?:outbreaks?|transmission|epidemic|spread)\b|\bremains? (?:active|intense|high)\b|\b(?:flare-?ups?|resurgence|re-?emerged)\b"
                            r"|\b(?:cases?|deaths|transmission|outbreaks?|epidemic|spread)\b[^.;]{0,60}\b(?:is|are|remains?) ongoing\b"
                            r"|\b(?:cases?|deaths|transmission|outbreaks?|epidemic|spread)\b[^.;]{0,60}\b(?:continues?|continuing|continued|sustained|rising|increasing)\b", re.I)
NEW_CASE_RX = re.compile(r"\b(?:new|additional|further|another|one|a|an|first) (?:[\w-]+ ){0,4}(?:cases?|infections?|patients?|outbreaks?)\b|\bcases? (?:has|have|was|were) (?:been )?(?:reported|confirmed|detected)\b|\btested positive\b", re.I)
SINCE_RX = re.compile(r"\b(?:since then|since that date|subsequently|thereafter|later)\b", re.I)
# "no new cases", "without a new confirmed case", "risk of re-emergence": taken out before looking for renewed cases
NEGATED_RX = re.compile(r"\b(?:no|without|zero|absence of|if|any|risk of|potential for|possibility of)\b (?:[\w-]+ ){0,6}?(?:cases?|infections?|transmission|deaths|outbreaks?|flare-?ups?|resurgence|patients?)\b", re.I)
MONTHS = {m: i for i, m in enumerate(("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"), 1)}
_MONTH = "(" + "|".join(MONTHS) + ")"
DATE_RX = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)? " + _MONTH + r"(?:,? (\d{4}))?\b", re.I)
US_DATE_RX = re.compile(r"\b" + _MONTH + r" (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})\b", re.I)
# An ending dated longer ago than this before the notice belongs to an earlier outbreak, not to the one reported on.
ENDING_MAX_AGE_DAYS = 45
STATUS_METHOD = {"name": "status_from_notice", "version": "2", "ending_max_age_days": ENDING_MAX_AGE_DAYS,
                 "closes_when": "every country of the event is stated to have ended"}
ONGOING_RX = re.compile(r"((?:outbreak|transmission|epidemic)[^.;]{0,30}\b(?:is|remains|are) ongoing|ongoing (?:outbreak|transmission|epidemic)[^.;]{0,40})", re.I)


def _to_int(s: str) -> int:
    return int(re.sub(r"[^\d]", "", s))


def _clip(text: str, a: int, b: int, max_words: int = 14) -> str:
    """A short quoted phrase around a match (never more than ``max_words`` words)."""
    words = text[a:b].split()
    return " ".join(words[:max_words])


def _sentence_at(text: str, at: int) -> str:
    """The whole sentence around a position in the text."""
    a = 0
    for m in SENTENCE_RX.finditer(text):
        if m.start() > at:
            return text[a:m.start()].strip()
        a = m.end()
    return text[a:].strip()


AS_OF_RX = re.compile(r"\bas (?:of|at) (?:\w+day,? )?(\d{1,2}) " + _MONTH + r"(?:,? (\d{4}))?\b", re.I)


def data_date(sentence: str, published: str) -> str | None:
    """The day a sentence says its figures refer to ("As of 15 December 2026"), or None. Never later than the notice."""
    m = AS_OF_RX.search(sentence or "")
    if not m:
        return None
    pub = dt.date.fromisoformat(str(published)[:10])
    for year in ([int(m.group(3))] if m.group(3) else [pub.year, pub.year - 1]):
        try:
            day = dt.date(year, MONTHS[m.group(2).lower()], int(m.group(1)))
        except ValueError:
            return None
        if day <= pub:
            return day.isoformat()
    return None


PART_RX = re.compile(r"\b(?:of|among) (?:these|those|them|which|whom)\b|\bincluding (?:\w+[ -]){0,4}(?:in|from) [A-Z]|\b(?:additional|new|further|another)\b", re.I)
OTHER_TIME_RX = re.compile(r"\b(?:since (?:19|20)\d\d|previous(?:ly)?|earlier|compared (?:with|to)|historical(?:ly)?|average|same period|prior)\b", re.I)


def hold_reasons(sentence: str, published: str) -> list[str]:
    """Why a reviewer should look twice at a reading. A reason never publishes, changes or removes a figure."""
    out = []
    if any(int(y) < int(str(published)[:4]) for y in YEAR_RX.findall(sentence)):
        out.append("earlier-year")
    if OTHER_TIME_RX.search(sentence) or EARLIER_OUTBREAK_RX.search(sentence):
        out.append("other-time")
    if PART_RX.search(sentence):
        out.append("part-of-total")
    if BACKGROUND_RX.search(sentence):
        out.append("background")
    return out


def extract_counts(text: str) -> dict:
    """First stated case and death counts in the notice text, with the exact phrase and the stated definition.

    A reading, not a figure to publish: see REVIEW_METHOD."""
    out: dict = {}
    m = CASE_RX.search(text)
    if m:
        adj = m.group(2).lower()
        kinds = [k for k in ("confirmed", "probable", "suspected") if k in adj]
        cdef = kinds[0] if len(kinds) == 1 else ("notified" if len(kinds) > 1 else "unknown")
        out["cases"] = {"value": _to_int(m.group(1)), "case_definition": cdef, "quote": _clip(text, m.start(), m.end()), "sentence": _sentence_at(text, m.start())[:320],
                        "method": COUNT_METHOD["name"], "method_version": COUNT_METHOD["version"]}
    m = DEATH_RX.search(text)
    if m:
        out["deaths"] = {"value": _to_int(m.group(1)), "quote": _clip(text, m.start(), m.end()), "sentence": _sentence_at(text, m.start())[:320],
                         "method": COUNT_METHOD["name"], "method_version": COUNT_METHOD["version"]}
    return out


WORD_NUMBERS = {w: i for i, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)} | {"a": 1, "an": 1, "a single": 1, "single": 1}
WORD_CASES_RX = re.compile(r"\b(?:notified|informed|reported|confirmed|identified|detected|involves)\b[^.;]{0,90}?\b(?P<n>a single|" + "|".join(sorted(WORD_NUMBERS, key=len, reverse=True)) + r")\s+"
                           r"(?P<adj>(?:(?:human|autochthonous|locally acquired|imported|new|(?:laboratory|PCR)[- ]confirmed|laboratory|confirmed|suspected|probable|fatal)\s+){0,4})cases?\b", re.I)


def suggest_count(text: str, published: str) -> dict | None:
    """A case count a notice writes as a word ("notified WHO of seven laboratory-confirmed cases"), for a person to check.

    Never published by itself: small words are easy to misread ("a case of" can be one of several). Only sentences about this
    outbreak are read."""
    year = int(str(published)[:4])
    for sent in SENTENCE_RX.split(text):
        if BACKGROUND_RX.search(sent) or EARLIER_OUTBREAK_RX.search(sent) or any(int(y) < year for y in YEAR_RX.findall(sent)):
            continue
        m = WORD_CASES_RX.search(sent)
        if m:
            kinds = [k for k in ("confirmed", "probable", "suspected") if k in m.group("adj").lower()]
            return {"value": WORD_NUMBERS[m.group("n").lower()], "case_definition": kinds[0] if len(kinds) == 1 else "unknown", "quote": sent.strip()[:320]}
    return None


SENTENCE_RX = re.compile(r"(?<=[.;!?])\s+(?=[A-Z(\"“])")


def extract_country_counts(text: str, countries: list[str], geocoder, year: int | None = None) -> dict:
    """Case and death counts a notice states as a total for one named country.

    Deliberately narrow, because a wrong figure beside a country's name is worse than none. A count is attributed
    to a country only when one sentence states it and that sentence (1) names exactly one country, which the notice
    is about, (2) says it is a total ("a total of", "cumulative", "as of", "to date", "so far"), (3) has no wording
    of an increment or a subset ("additional", "new", "of these"), and (4) mentions no year before the notice's own
    (background on earlier outbreaks). The first such sentence per country and measure is used. Tables, lists and
    sentences naming several countries are not read: those figures stay on the notice.
    """
    out: dict = {}
    if len(countries) < 1:
        return out
    for sent in SENTENCE_RX.split(text):
        if len(sent) > COUNTRY_COUNT_METHOD["max_sentence_chars"] or not any(ch.isdigit() for ch in sent):
            continue
        if not TOTAL_CUE_RX.search(sent) or INCREMENT_CUE_RX.search(sent) or CAPTION_CUE_RX.search(sent):
            continue
        if year and any(int(y) < year for y in YEAR_RX.findall(sent)):
            continue
        named = geocoder.countries(sent)
        if len(named) != 1 or named[0] not in countries:
            continue
        got = extract_counts(sent)
        slot = out.setdefault(named[0], {})
        for k in ("cases", "deaths"):
            if k in got and k not in slot:
                slot[k] = {**got[k], "quote": sent.strip()[:320], "method": COUNTRY_COUNT_METHOD["name"],
                           "method_version": COUNTRY_COUNT_METHOD["version"]}
    return {c: v for c, v in out.items() if v}


def apply_count_reviews(report: dict, reviews: list[dict]) -> list[str]:
    """Apply a person's review of the automated readings of one notice (config/count_reviews.yaml).

    ``confirm`` marks a reading as checked; ``correct`` replaces its value (the original reading is kept beside it);
    ``reject`` removes it. A quote must stand in the notice word for word; ``quote_from: table`` marks a description of a
    table or picture instead. A review that does not match a reading is returned as a problem and changes nothing.
    """
    problems = []
    for rv in reviews:
        field, country, action = rv.get("field"), rv.get("country"), rv.get("action")
        where = (report.get("country_counts") or {}).get(country, {}) if country else report["counts"]
        label = f"{report['report_id']} {field}{' ' + country if country else ''}"
        if field not in ("cases", "deaths") or action not in ("confirm", "correct", "reject"):
            problems.append(f"{label}: field must be cases or deaths, and action confirm, correct or reject")
            continue
        extra = {k: rv[k] for k in ("scope", "data_as_of") if rv.get(k)}
        if "scope" in extra and not (isinstance(extra["scope"], list) and all(re.fullmatch(r"[A-Z]{3}", str(c)) for c in extra["scope"])):
            problems.append(f"{label}: scope must be a list of ISO3 codes")
            continue
        if "data_as_of" in extra:
            extra["data_as_of"] = str(extra["data_as_of"])[:10]
        if rv.get("quote") and rv.get("quote_from") != "table" and re.sub(r"\s+", " ", str(rv["quote"])).strip() not in re.sub(r"\s+", " ", report.get("text") or ""):
            problems.append(f"{label}: the quote is not in the notice word for word (the notice may have been revised)")
            continue
        if field not in where:
            if action == "correct" and isinstance(rv.get("value"), int) and rv.get("quote"):
                # a figure the program missed, supplied by a person with the notice's own words
                parent = report.setdefault("country_counts", {}).setdefault(country, {}) if country else report["counts"]
                parent[field] = {"value": rv["value"], "quote": str(rv["quote"])[:320], "sentence": str(rv["quote"])[:320], "method": "human_review", "method_version": "1", **extra,
                                 **({"case_definition": rv.get("case_definition", "unknown")} if field == "cases" else {}),
                                 "review": {"action": "added", "date": str(rv.get("reviewed", "")), "note": rv.get("note", "")}}
            else:
                problems.append(f"{label}: no automated reading to review")
            continue
        cur = where[field]
        if action == "reject":
            del where[field]
            report.setdefault("rejected_counts", []).append({"field": field, "country": country, "value": cur["value"], "date": str(rv.get("reviewed", "")), "note": rv.get("note", "")})
        elif action == "confirm":
            if "value" in rv and rv["value"] != cur["value"]:
                problems.append(f"{label}: review confirms {rv['value']} but the reading is {cur['value']} (the notice may have been revised)")
                continue
            cur["review"] = {"action": "confirmed", "date": str(rv.get("reviewed", "")), "note": rv.get("note", "")}
            cur.update(extra)
        else:
            if not isinstance(rv.get("value"), int):
                problems.append(f"{label}: a correction needs a whole-number value")
                continue
            cur["review"] = {"action": "corrected", "previous_value": cur["value"], "date": str(rv.get("reviewed", "")), "note": rv.get("note", "")}
            cur["value"] = rv["value"]
            cur.update(extra)
            if rv.get("quote"):   # the reading came from another sentence: show the one that states the right figure
                cur["quote"] = cur["sentence"] = str(rv["quote"])[:320]
            if rv.get("case_definition") and field == "cases":
                cur["case_definition"] = rv["case_definition"]
    if report.get("country_counts"):
        report["country_counts"] = {c: v for c, v in report["country_counts"].items() if v}
    return problems


ROUTE_RX = re.compile(r"\b(imported|importation|medical(?:ly)? evacuat\w*|evacuat\w*|repatriat\w*|travel history|history of travel|travell?ed (?:to|from)|returned from|returning from|arrived from)\b", re.I)
ONSET_RX = re.compile(r"\b(symptom onset|onset of symptoms|date of onset|onset date|developed symptoms on|became symptomatic on|onset on)\b", re.I)


def quoted_sentences(text: str, rx: re.Pattern, limit: int = 3, max_len: int = 260) -> list[str]:
    """Sentences from the notice that contain one of the given phrases, verbatim (clipped if long).

    Used to show a notice's own wording about travel, importation or symptom onset. Nothing is interpreted:
    the site quotes the sentence and links the notice; it never turns it into a route or a date of its own.
    """
    out: list[str] = []
    for sent in re.split(r"(?<=[.!?])\s+(?=[A-Z(])", text or ""):
        sent = sent.strip()
        if not sent or not rx.search(sent):
            continue
        if len(sent) > max_len:
            m = rx.search(sent)
            a = max(0, m.start() - max_len // 2)
            sent = ("… " if a else "") + sent[a:a + max_len].strip() + " …"
        if sent not in out:
            out.append(sent)
        if len(out) >= limit:
            break
    return out


def ongoing_from_text(text: str) -> str | None:
    """The phrase in which a notice says that its outbreak is ongoing, or None."""
    m = ONGOING_RX.search(text)
    return _clip(text, m.start(), m.end()) if m else None


def _dates(sentence: str, pub: dt.date) -> list[dt.date]:
    """Full dates in a sentence: "7 December 2026", "December 7, 2026" or "28 July" (read in the year of the notice,
    or the year before when that would be after the notice)."""
    out = []
    found = [(d, m, y) for d, m, y in DATE_RX.findall(sentence)] + [(d, m, y) for m, d, y in US_DATE_RX.findall(sentence)]
    for day, month, year in found:
        try:
            d = dt.date(int(year) if year else pub.year, MONTHS[month.lower()], int(day))
            if not year and d > pub:
                d = d.replace(year=pub.year - 1)
        except ValueError:
            continue
        out.append(d)
    return out


def _sentences(text: str) -> list[str]:
    # sources sometimes run two paragraphs together without a space ("... followed up.On 1 December ...")
    return SENTENCE_RX.split(re.sub(r"(?<=[a-z0-9)]\.)(?=[A-Z][a-z]*\s)", " ", text or ""))


def _around(sentence: str, a: int, b: int, width: int = 320) -> str:
    """The sentence, or the part of a very long one that holds the statement at ``a``..``b``."""
    if len(sentence) <= width:
        return sentence.strip()
    start = max(0, min(a, b - width // 2) - 40)
    return ("… " if start else "") + sentence[start:start + width].strip() + " …"


def _names_this_outbreak(words: str, text: str, disease: str | None, normalizer) -> bool:
    """Whether the words between "the end of the" and "outbreak" are only this event's disease (or nothing)."""
    left = re.sub(r"\([^)]*\)", " ", words).split()
    if "documented" in left:
        left = [w for w in left if w != "first"]   # "its first documented outbreak", but not "the first outbreak"
    left = [w for w in left if w.lower().strip(",") not in OBJECT_WORDS]
    if not left:
        return True
    if normalizer is None:
        return False
    phrase = " ".join(left)
    if len(left) == 1 and re.fullmatch(r"[A-Z][A-Za-z]{0,2}[A-Z]{1,4}", phrase):   # an abbreviation the notice explains
        for m in re.finditer(r"((?:\S+ ){1,9})\(" + re.escape(phrase) + r"\)", text):
            if normalizer.normalize(m.group(1))[0] == disease:
                return True
        return normalizer.normalize(phrase)[0] == disease
    if re.search(r"\b(?:phase|wave|campaign|response|emergency|surveillance|period|cluster|of)\b", phrase, re.I):
        return False
    return normalizer.normalize(phrase)[0] == disease


def endings_from_text(text: str, scope: list[str], geocoder, published: str, disease: str | None = None, normalizer=None, title: str = "") -> dict[str, dict]:
    """Countries whose outbreak a notice states to have ended: {iso3: {"quote", "date"}}.

    ``scope`` is the countries the notice is about. A notice on one country often reports the end of the outbreak in
    another (WHO's DR Congo notice of 18 December 2026 reports Nigeria's), so only sentences of three forms are used,
    and only when they name the country:

    * "COUNTRY declared the end of the DISEASE outbreak" (or "announced");
    * "the DISEASE outbreak in COUNTRY was declared over";
    * "outbreaks were declared over in COUNTRY, COUNTRY and COUNTRY".

    The outbreak must be of the event's disease. The sentence must not be a plan, a condition or a denial, speak of an
    earlier outbreak, name a second country or a place within the country, or say that cases go on. Its date must not be
    after the notice or more than ENDING_MAX_AGE_DAYS before it; without a date it counts only for the country the notice
    is about. The country itself, or its ministry or government, must be the
    one declaring. An ending is dropped when the rest of the notice says that the outbreak continues, or reports a case
    or an outbreak after it.
    """
    out: dict[str, dict] = {}
    pub = dt.date.fromisoformat(published)
    sents = _sentences(text)
    for i, sent in enumerate(sents):
        for form, rx in ENDING_FORMS:
            m = rx.search(sent)
            if m:
                break
        else:
            continue
        head, rest = sent[:m.start()], sent[m.end():]
        if NOT_YET_RX.search(sent[:m.end()]) or re.search(r"\b(?:if|unless|provided)\b", rest) or EARLIER_OUTBREAK_RX.search(sent):
            continue
        if form == "after":
            # one sentence may say that other outbreaks go on elsewhere; the list itself must hold only countries
            ended = geocoder.countries(m.group("place"))
            if geocoder.leftover(m.group("place")) or set(geocoder.countries(sent)) != set(ended):
                continue
        else:
            ended = geocoder.countries(head) if form == "before" else geocoder.countries(m.group("place"))
            if len(ended) != 1 or (form == "inside" and geocoder.leftover(m.group("place"))):
                continue
            if not _names_this_outbreak(m.group("object"), text, disease, normalizer):
                continue
            if STILL_GOING_RX.search(NEGATED_RX.sub(" ", sent)) or set(geocoder.countries(sent)) != set(ended):
                continue
            if form == "before":
                # the country itself must be the one declaring: not a state ("New Mexico"), and not a place set before it
                # ("In Nigeria, Kano State declared ...")
                who = DATE_RX.sub(" ", re.sub(r"\([^)]*\)", " ", re.split(r",(?![^(]*\))", head)[-1]))
                if geocoder.countries(who) != ended or re.sub(r"^on\b", "", DECLARER_RX.sub(" ", geocoder.leftover(who)).strip()).strip():
                    continue
                # "that affected nine districts" describes an outbreak that is over as a whole
                if not AFTER_ENDING_RX.match(rest) or WHERE_RX.search(re.split(r"[;]|\bthat (?:had )?affected\b", rest)[0]):
                    continue
        species = {x.lower() for x in SPECIES_RX.findall(title)}, {x.lower() for x in SPECIES_RX.findall(sent)}
        if all(species) and species[0] != species[1]:
            continue
        named = normalizer.normalize(sent)[0] if normalizer else None
        if named is not None and named != disease:
            continue
        dates = _dates(sent, pub)
        when = max(_dates(head, pub), default=None) or next(iter(_dates(sent[m.start():], pub)), None)
        if any(d > pub for d in dates) or (when and ((pub - when).days > ENDING_MAX_AGE_DAYS or max(dates) > when)) or (not when and YEAR_RX.search(sent)):
            continue
        for iso3 in ended:
            if (when is None and iso3 not in scope) or _goes_on(sents[:i] + sents[i + 1:], when, pub, iso3, scope, geocoder):
                continue
            out.setdefault(iso3, {"quote": _around(sent, m.start(), m.end()), "date": when.isoformat() if when else None})
    return out


def _goes_on(sents: list[str], ended: dt.date | None, pub: dt.date, iso3: str, scope: list[str], geocoder) -> bool:
    """Whether another sentence of the notice says that this country's outbreak goes on, or reports a case after its end."""
    for s in sents:
        named = geocoder.countries(s)
        if scope != [iso3] and ((iso3 not in named) if named else (iso3 not in scope)):
            continue   # about another country
        s = NEGATED_RX.sub(" ", s)
        if STILL_GOING_RX.search(s) or (SINCE_RX.search(s) and NEW_CASE_RX.search(s)):
            return True
        d = max(_dates(s, pub), default=None)
        if d and (ended is None or d > ended) and NEW_CASE_RX.search(s):
            return True
    return False


# ----------------------------------------------------------------------------- normalize, group, rank

def normalize_reports(reports: list[dict], normalizer: DiseaseNormalizer, geocoder: Geocoder, reviews: list[dict] | None = None,
                      problems: list[str] | None = None) -> tuple[list[dict], list[str]]:
    """Attach disease, countries, locations, counts and status to each report. Returns (reports, unmapped names)."""
    unmapped: list[str] = []
    by_report: dict[str, list[dict]] = {}
    for rv in reviews or []:
        by_report.setdefault(str(rv.get("report_id")), []).append(rv)
    for r in reports:
        dpart, ppart = title_parts(r["title"])
        away = TRAVEL_TITLE_RX.search(ppart)
        if away:   # "Germany (ex-Nigeria)" is about Germany; "Travelers Returning from Cuba" names no place
            ppart = ppart[:away.start()]
        countries = geocoder.countries(ppart) if ppart else []
        if not countries:
            found = title_place(re.sub(r"^Level\s+\d\s*[-–]\s*", "", r["title"].strip()), geocoder)
            if found:
                dpart, countries = found
        did, alias = normalizer.normalize(dpart)
        if did is None:
            did, alias = normalizer.normalize(r["title"])
        if did is None:
            did = "other"
            # notices write "WHO’s" with a curly apostrophe, the reviewed list with a straight one
            if fold(dpart.replace("’", "'")) not in normalizer.reviewed_unclassified:
                unmapped.append(dpart)
        rv = normalizer.reviewed_notices.get(r["report_id"])
        if rv and fold(rv["quote"]) in fold(r["text"]):
            did, alias = rv["disease"], None
        elif rv and problems is not None:
            problems.append(f"{r['report_id']}: the quote in config/diseases.yaml (reviewed_notices) is not in the notice; its disease was read from the title")
        r["disease"], r["disease_alias"], r["disease_name_in_source"] = did, alias, dpart
        if not countries and r.get("countries_hint"):
            countries = geocoder.countries(r["countries_hint"])
        r["countries"] = countries
        r["scope"] = "country" if countries else "multi-country or global (no single country named in the title)"
        r["locations"] = geocoder.locate(countries, r["text"], int(str(r["published"])[:4]))
        r["counts"] = extract_counts(r["text"])
        r["count_suggestion"] = None if "cases" in r["counts"] else suggest_count(r["text"], r["published"])
        r["country_counts"] = (extract_country_counts(r["text"], countries, geocoder, int(str(r["published"])[:4]))
                               if len(countries) > 1 else {})
        if r["report_id"] in by_report:
            bad = apply_count_reviews(r, by_report.pop(r["report_id"]))
            if problems is not None:
                problems.extend(bad)
        # The countries this notice is about, for reading its status: a title about travellers names one without
        # placing the outbreak there.
        r["status_scope"] = countries or geocoder.countries(r["title"])
        r["ended"] = endings_from_text(r["text"], r["status_scope"], geocoder, r["published"], did, normalizer, r["title"])
        ongoing = ongoing_from_text(r["text"])
        if r["status_scope"] and set(r["status_scope"]) <= set(r["ended"]):
            r["status_stated"], r["status_quote"] = "declared_over", r["ended"][r["status_scope"][0]]["quote"]
        else:
            r["status_stated"], r["status_quote"] = ("ongoing", ongoing) if ongoing else ("reported", None)
        r["statement"] = first_statement(r["text"], str(r["published"]), r["status_scope"], geocoder, did, dpart, normalizer)
        r["route_quotes"] = quoted_sentences(r["text"], ROUTE_RX)
        r["onset_quotes"] = quoted_sentences(r["text"], ONSET_RX)
    if problems is not None:
        problems.extend(f"{rid}: the review names a notice that is not in the current feeds" for rid in sorted(by_report))
    return reports, sorted(set(unmapped))


def may_join(r: dict, countries: list[str]) -> bool:
    """Whether a notice without a place of its own may be read as part of an event in ``countries``."""
    if r.get("broad") or r["countries"]:
        return False
    title = r.get("title", "")
    if WIDE_TITLE_RX.search(title) or (MULTI_TITLE_RX.search(title) and len(countries) < 2):
        return False
    return set(r.get("status_scope", [])) <= set(countries)


ID_PLACE_RX = re.compile(r"-([a-z]{3}|multi)-\d{6}-[0-9a-f]{6}$")


def id_fits(eid: str, countries: list[str]) -> bool:
    """Whether the place in an event id is one of the event's countries ("multi" when it has none)."""
    m = ID_PLACE_RX.search(eid)
    return not m or (m.group(1).upper() in countries if countries else m.group(1) == "multi")


def group_events(reports: list[dict], id_map: dict[str, str], today: dt.date) -> list[dict]:
    """Group reports of the same event (method ``group_by_disease_place_gap`` v4) and assign stable ids.

    Two reports belong together when they share a disease, name at least one common country (or both name
    none), and are no more than ``max_gap_days`` apart. 'other' diseases also need the same source wording.

    New in v4: a notice about the world or a region, or one that lists many countries, never joins an event of named
    countries, and a "multi-country" notice joins only an event that covers several. A notice whose title names a
    country it cannot be placed in joins only an event that covers that country.

    New in v2: notices that name no country in their title ("Ebola disease: multi-country outbreak") used to form
    a second event beside the country-level one for the same outbreak. A countryless group is now folded into a
    country group of the same disease when exactly one such group overlaps it in time (within ``max_gap_days``).
    If several overlap, nothing is merged: which outbreak the notice means is not decided by guessing.

    ``id_map`` (report_id -> event_id) persists between runs so ids never change once assigned. When a merge
    retires an id, the reserved key ``__superseded__`` remembers old id -> new id so old links still resolve.
    """
    groups: list[dict] = []
    for r in sorted(reports, key=lambda x: (x["published"], x["report_id"])):
        d = dt.date.fromisoformat(r["published"])
        # v3: a notice that lists more countries than MAX_NOTICE_COUNTRIES is a regional or global notice, not a
        # report about each of them. It must not glue separate outbreaks together or add its whole list to an
        # event, so for grouping it counts as naming no country. The report keeps its list and is marked broad.
        r["broad"] = len(r["countries"]) > MAX_NOTICE_COUNTRIES
        rc = [] if r["broad"] else r["countries"]
        matches = []
        for g in groups:
            if g["disease"] != r["disease"]:
                continue
            if (d - dt.date.fromisoformat(g["last_report"])).days > GROUP_METHOD["max_gap_days"]:
                continue
            if r["disease"] == "other" and fold(g["name_in_source"]) != fold(r["disease_name_in_source"]):
                continue
            if (set(g["countries"]) & set(rc)) or (not g["countries"] and not rc):
                matches.append(g)
        target = matches[0] if matches else None
        for extra in matches[1:]:  # a notice naming places from two open groups joins them into the earlier one
            target["reports"] += extra["reports"]
            target["reports"].sort(key=lambda x: (x["published"], x["report_id"]))
            target["countries"] += [c for c in extra["countries"] if c not in target["countries"]]
            target["last_report"] = max(target["last_report"], extra["last_report"])
            groups.remove(extra)
        if target is None:
            target = {"disease": r["disease"], "countries": [], "reports": [], "first_report": r["published"],
                      "last_report": r["published"], "name_in_source": r["disease_name_in_source"]}
            groups.append(target)
        target["reports"].append(r)
        target["last_report"] = r["published"]
        for c in rc:
            if c not in target["countries"]:
                target["countries"].append(c)
    # v2: fold countryless groups into the single country group they overlap ('other' is never merged this way)
    def span(g):
        return dt.date.fromisoformat(g["first_report"]), dt.date.fromisoformat(g["last_report"])

    gap = dt.timedelta(days=GROUP_METHOD["max_gap_days"])
    for g0 in [g for g in groups if not g["countries"] and g["disease"] != "other"]:
        # Each notice is judged by its own title: one about the world does not keep the others apart.
        alike = [g for g in groups if g is not g0 and g["disease"] == g0["disease"] and g["countries"]]
        joining = [r for r in g0["reports"] if any(may_join(r, g["countries"]) for g in alike)]
        if not joining:
            continue
        a0, b0 = dt.date.fromisoformat(joining[0]["published"]), dt.date.fromisoformat(joining[-1]["published"])
        over = [g for g in alike if span(g)[0] - gap <= b0 and a0 <= span(g)[1] + gap]
        if len(over) != 1 or not all(may_join(r, over[0]["countries"]) for r in joining):
            continue
        tgt = over[0]
        tgt["reports"] = sorted(tgt["reports"] + joining, key=lambda x: (x["published"], x["report_id"]))
        tgt["first_report"] = min(tgt["first_report"], joining[0]["published"])
        tgt["last_report"] = max(tgt["last_report"], joining[-1]["published"])
        tgt.setdefault("merged_countryless", 0)
        tgt["merged_countryless"] += len(joining)
        left = [r for r in g0["reports"] if r not in joining]
        if left:
            g0.update(reports=left, first_report=left[0]["published"], last_report=left[-1]["published"], name_in_source=left[0]["disease_name_in_source"])
        else:
            groups.remove(g0)
    superseded: dict = id_map.setdefault("__superseded__", {})
    events = []
    used: set[str] = set()
    before = [[id_map[r["report_id"]] for r in g["reports"] if r["report_id"] in id_map] for g in groups]
    order = sorted(range(len(groups)), key=lambda i: (groups[i]["reports"][0]["published"], groups[i]["reports"][0]["report_id"]))
    ids: dict[int, str] = {}
    # An id says where: it stays with the group whose countries include the place it names. The id of the earliest
    # placed notice is tried first, so a merge never steals another event's id. An event that no old id fits gets a
    # new one, and the old addresses lead to it.
    for i in order:
        g = groups[i]
        own = id_map.get(next((r["report_id"] for r in g["reports"] if r["countries"] and not r.get("broad")), g["reports"][0]["report_id"]))
        for eid in ([own] if own else []) + before[i]:
            if eid not in used and id_fits(eid, g["countries"]):
                ids[i] = eid
                used.add(eid)
                break
    for i in order:
        g = groups[i]
        if i not in ids:
            first = g["reports"][0]
            place = (g["countries"][0] if g["countries"] else "multi").lower()
            h = hashlib.sha1(first["report_id"].encode()).hexdigest()[:6]
            ids[i] = f"{g['disease'].replace('_', '-')}-{place}-{first['published'][:7].replace('-', '')}-{h}"
            used.add(ids[i])
    # Where a retired id leads: to the event that kept its notices, one with named countries first, then the larger.
    heirs: dict[str, tuple] = {}
    for i in order:
        for old in set(before[i]) - used:
            claim = (bool(groups[i]["countries"]), before[i].count(old), ids[i])
            heirs[old] = max(heirs.get(old, claim), claim)
    superseded.update({old: c[2] for old, c in heirs.items()})
    for i in order:
        for r in groups[i]["reports"]:
            id_map[r["report_id"]] = ids[i]
        events.append(build_event(ids[i], groups[i], today))
    live = {e["event_id"] for e in events}
    for old in [o for o in superseded if o in live]:
        del superseded[old]   # an id that is in use again is not an alias
    for old in superseded:    # an id retired earlier follows its event when that event's id is retired too
        seen = {old}
        while superseded[old] not in live and superseded[old] in superseded and superseded[old] not in seen:
            seen.add(superseded[old])
            superseded[old] = superseded[superseded[old]]
    for e in events:
        e["supersedes"] = sorted(o for o, n in superseded.items() if n == e["event_id"])
    return events


def carry_history(events: list[dict], history: dict) -> None:
    """An event under a new id keeps the record of the page it replaces (the most recent one if it replaces several).

    Without it a renamed event looks new: its earlier published values disappear, and an outbreak that was already shown
    as over would be judged again as if it were closing now.
    """
    for e in events:
        if not history.get(e["event_id"]):
            old = [history[o] for o in e.get("supersedes", []) if history.get(o)]
            if old:
                history[e["event_id"]] = [dict(h) for h in max(old, key=lambda h: h[-1]["snapshot_id"])]


def event_endings(reps: list[dict]) -> tuple[dict, list[str]]:
    """({country: ending}, every country the event's notices are about), reading the notices in order of date.

    A country is open again when a later notice reports on it, or on many or unnamed countries, without repeating the
    ending. An ending dated before the notice that opened a country again, or repeated without a date by a notice about
    another country, does not close it a second time.
    """
    over: dict[str, dict] = {}
    places: list[str] = []
    opened: dict[str, str] = {}
    for r in reps:
        scope = [] if r.get("broad") else r.get("status_scope", r["countries"])
        places += [c for c in scope if c not in places]
        ended = r.get("ended", {})
        if not scope:
            opened.update({c: r["published"] for c in over if c not in ended})
            over = {c: v for c, v in over.items() if c in ended}
        for c in scope:
            if c not in ended:
                over.pop(c, None)
                opened[c] = r["published"]
        for c, e in ended.items():
            if c in opened and (e["date"] < opened[c] if e["date"] else c not in scope):
                continue
            over[c] = {**e, "as_of": r["published"], "report_id": r["report_id"], "url": r["url"]}
    return {c: over[c] for c in places if c in over}, places


WHAT_RX = re.compile(r"\b(?:cases?|deaths?|infections?|outbreaks?|transmission)\b", re.I)
WHAT_VERB_RX = re.compile(r"\b(?:reported|notified|confirmed|informed|received|declared|detected|identified|recorded|registered|ongoing|continues?|remains?|increas\w+|spread\w*|affected|there (?:is|are|has|have))\b", re.I)
WHAT_COUNT_RX = re.compile(r"\b\d[\d,. ]*\s(?:\w+[- ]){0,3}(?:cases?|deaths?|infections?)\b", re.I)
# Sentences that lean on the one before them, deny something, or are about a part of the cases or about the web page.
WHAT_SKIP_RX = re.compile(r"^(?:of|among|while|however|this|these|those|they|it|such|during the same|in the same|in addition|additionally|moreover|furthermore|therefore)\b"
                          r"|\b(?:also|no(?!-)|not(?! (?:previously )?recommended)|none|neither|if|(?-i:may)|might|could|would|these diseases|the public|web ?page|website)\b", re.I)
WHAT_METHOD = {"name": "first_statement_quote", "version": "1", "max_chars": 280, "newest_notices": 3}


def first_statement(text: str, published: str, scope: list[str], geocoder, disease: str, name: str, normalizer) -> str | None:
    """The first sentence of a notice that says what was reported, unchanged, or None.

    It speaks of cases, deaths, infections, transmission or an outbreak, and names the disease or gives a count. It names
    no other disease and does not name only other countries than the notice is about. Never rewritten or shortened: a
    sentence that is too long is passed over. So are sentences about an earlier outbreak or year and about the end of an
    outbreak (an ending has its own rule). No sentence is better than a wrong one.
    """
    year = int(published[:4])
    for sent in _sentences(text):
        sent = sent.strip()
        if not 40 <= len(sent) <= WHAT_METHOD["max_chars"] or not sent.endswith(".") or not sent[0].isupper():
            continue
        if not WHAT_RX.search(sent) or not WHAT_VERB_RX.search(sent) or WHAT_SKIP_RX.search(sent) or CAPTION_CUE_RX.search(sent) or EARLIER_OUTBREAK_RX.search(sent):
            continue
        if any(int(y) < year - 1 for y in YEAR_RX.findall(sent)) or any(rx.search(sent) for _, rx in ENDING_FORMS):
            continue
        named = normalizer.normalize(sent)[0]
        this = named == disease if disease != "other" else fold(name) in fold(sent)
        if not this and (named or not WHAT_COUNT_RX.search(sent)):
            continue
        places = geocoder.countries(sent)
        if scope and places and not set(places) & set(scope):
            continue
        return sent
    return None


def what_happened(reps: list[dict]) -> dict | None:
    """The statement of the newest notice that has one, among the three newest notices of an event."""
    for r in reversed(reps[-WHAT_METHOD["newest_notices"]:]):
        if r.get("statement"):
            return {"quote": r["statement"], "published": r["published"], "report_id": r["report_id"], "url": r["url"], "source_id": r["source_id"],
                    "method": WHAT_METHOD["name"], "method_version": WHAT_METHOD["version"]}
    return None


def _checked_only(r: dict, key: str) -> dict:
    got = r.get(key) or {}
    if key == "counts":
        return {k: v for k, v in got.items() if v.get("review")}
    out = {c: {k: v for k, v in by.items() if v.get("review")} for c, by in got.items()}
    return {c: by for c, by in out.items() if by}


def _unchecked(r: dict) -> list[dict]:
    """Readings nobody has checked, with their values. For the pipeline's own checks and the reviewer's list; `public_reports`
    takes the values out before anything is published."""
    rows = [(None, k, v) for k, v in (r.get("counts") or {}).items()] + [(c, k, v) for c, by in (r.get("country_counts") or {}).items() for k, v in by.items()]
    return [{"field": k, "country": c, "value": v["value"], "case_definition": v.get("case_definition"), "quote": v.get("sentence") or v["quote"],
             "hold": hold_reasons(v.get("sentence") or v["quote"], r["published"])} for c, k, v in rows if not v.get("review")]


def review_entry(report_id: str, u: dict) -> str:
    """A ready entry for config/count_reviews.yaml. The person who copies it decides whether it is right."""
    return "\n".join([f"- report_id: {report_id}", f"  field: {u['field']}"] + ([f"  country: {u['country']}"] if u.get("country") else [])
                     + ["  action: confirm          # or correct (with value and quote), or reject", f"  value: {u['value']}", '  reviewed: "YYYY-MM-DD"'])


def public_reports(ev: dict) -> list[dict]:
    """The notices of an event as published: an unchecked reading keeps its sentence and loses its number, and a checked one
    carries the day its sentence states."""
    def dated(by: dict, pub: str) -> dict:
        return {k: {**c, "data_as_of": c.get("data_as_of") or data_date(c.get("sentence") or c["quote"], pub)} for k, c in by.items()}
    return [{**r, "counts": dated(r["counts"], r["published"]), "country_counts": {c: dated(by, r["published"]) for c, by in (r.get("country_counts") or {}).items()}, "unchecked": [{k: u[k] for k in ("field", "country", "quote")} for u in r.get("unchecked", [])]} for r in ev["reports"]]


def withhold_unchecked(ev: dict) -> dict:
    """An event as listed in an earlier briefing, with the figures nobody checked taken out."""
    out = {**ev, "country_counts": {c: by for c, by in (ev.get("country_counts") or {}).items() if by and all(v.get("checked") for v in by.values())},
           "counts_withheld": dict(ev.get("counts_withheld") or {})}
    for k in ("cases", "deaths"):
        c = ev.get(k)
        if c and not c.get("review"):
            out["counts_withheld"][k] = {x: c[x] for x in ("quote", "as_of", "report_id") if x in c}
            out[k] = None
    return out


def public_history(ev: dict, rows: list[dict]) -> list[dict]:
    """Earlier states of an event. A figure this site once published that no review confirms is not repeated as a number."""
    ok = {k: {r["counts"][k]["value"] for r in ev["reports"] if k in r["counts"]} | ({ev[k]["value"]} if ev.get(k) else set()) for k in ("cases", "deaths")}
    out = []
    for h in rows:
        bad = [k for k in ("cases", "deaths") if h.get(k) is not None and h[k] not in ok[k]]
        out.append({**h, **{k: None for k in bad}, **({"not_checked": bad} if bad else {})})
    return out


def build_event(eid: str, g: dict, today: dt.date) -> dict:
    reps = g["reports"]
    latest = reps[-1]
    days = (today - dt.date.fromisoformat(g["last_report"])).days
    over, places = event_endings(reps)
    stated, quote = latest["status_stated"], latest["status_quote"]
    if places and len(over) == len(places):
        last = max(over.values(), key=lambda v: v["as_of"])
        stated, quote = "declared_over", last["quote"]
    elif stated == "declared_over":   # the latest notice closes its own country, not the whole event
        ongoing = ongoing_from_text(latest["text"])
        stated, quote = ("ongoing", ongoing) if ongoing else ("reported", None)
    if stated == "declared_over":
        status, basis = "declared_over", "source-stated"
    elif days > NO_RECENT_UPDATE_DAYS:
        status, basis = "no_recent_update", "recency-indicator"
    else:
        status, basis = stated, "source-stated" if stated == "ongoing" else "source-published"
    # Only checked readings are figures. For each measure: the newest notice with a checked one, and the newest sentence
    # that still waits for a check when there is nothing newer that is checked.
    checked: dict = {}
    withheld: dict = {}
    for r in reps:
        for k in ("cases", "deaths"):
            c = (r.get("counts") or {}).get(k)
            if not c:
                continue
            src = {"as_of": r["published"], "report_id": r["report_id"], "url": r["url"]}
            if c.get("review"):
                checked[k] = {**c, "quote": c.get("sentence") or c["quote"], "data_as_of": c.get("data_as_of") or data_date(c.get("sentence") or c["quote"], r["published"]), **src}
                withheld.pop(k, None)
            else:
                withheld[k] = {"quote": c.get("sentence") or c["quote"], **src}
    locs, seen = [], set()
    for r in reps:
        if r.get("broad"):
            continue  # a regional or global notice does not place the event in every country it lists
        for l in r["locations"]:
            k = (l["iso3"], l["precision"], l["name"])
            if k not in seen:
                seen.add(k)
                locs.append({**l, "report_id": r["report_id"]})
    # Per country: the figure from the most recent notice that states one for that country alone.
    country_counts: dict = {}
    for r in reps:
        for iso3, got in (r.get("country_counts") or {}).items():
            for k, v in got.items():
                if not v.get("review"):
                    continue
                country_counts.setdefault(iso3, {})[k] = {**v, "data_as_of": v.get("data_as_of") or data_date(v["quote"], r["published"]), "as_of": r["published"], "report_id": r["report_id"], "url": r["url"]}
    # A total that a reviewer limited to one country is that country's figure too.
    for k, v in checked.items():
        if len(v.get("scope") or []) == 1 and len(g["countries"]) > 1:
            old = country_counts.get(v["scope"][0], {}).get(k)
            if not old or old["as_of"] <= v["as_of"]:
                country_counts.setdefault(v["scope"][0], {})[k] = v
    qf = (["counts-checked"] if checked else []) + (["counts-not-checked"] if withheld else []) or ["no-counts-read"]
    if g["disease"] == "other":
        qf.append("disease-unmapped")
    if not g["countries"]:
        qf.append("no-country-in-title")
    if g.get("merged_countryless"):
        qf.append("includes-notices-without-a-country")
    # A checked count still needs a stated definition before a card shows it as one headline number.
    suppressed = "definition-unknown" if checked.get("cases", {}).get("case_definition", "stated") in (None, "", "unknown") else None
    if suppressed:
        qf.append("counts-not-shown-as-headline")
    ev = {
        "event_id": eid, "disease": g["disease"], "name_in_source": g["name_in_source"], "pathogen": None,
        "countries": g["countries"], **({} if g["countries"] else {"geographic_scope": title_scope(reps)}), "locations": locs, "first_report": g["first_report"], "last_report": g["last_report"],
        "event_start_date": None, "status": status, "status_basis": basis, "status_quote": quote if status == stated else None,
        "days_since_last_report": days, "countries_over": over, "what": what_happened(reps),
        "cases": checked.get("cases"), "deaths": checked.get("deaths"), "counts_withheld": withheld,
        "counts_suppressed": suppressed,
        "country_counts": {c: country_counts[c] for c in dict.fromkeys([*g["countries"], *country_counts]) if c in country_counts},
        "source_ids": sorted({r["source_id"] for r in reps}), "quality_flags": qf, "origin_type": "site-derived",
        "methods": {"grouping": GROUP_METHOD, "place": PLACE_METHOD, "scope": SCOPE_METHOD, "status": STATUS_METHOD, "geocoding": GEOCODE_METHOD, "summary": SUMMARY_METHOD, "counts": COUNT_METHOD,
                    "country_counts": COUNTRY_COUNT_METHOD, "review": REVIEW_METHOD, "what": WHAT_METHOD},
        "reports": [{k: _checked_only(r, k) if k in ("counts", "country_counts") else r[k] for k in ("report_id", "source_id", "dataset_id", "title", "url", "published", "last_modified",
                                       "fetch_id", "raw_record_ref", "countries", "broad", "counts", "country_counts", "status_stated", "status_quote",
                                       "disease_name_in_source", "route_quotes", "onset_quotes")} | {"origin_type": "source-reported", "unchecked": _unchecked(r)}
                    | ({"table_images": r["table_images"]} if r.get("table_images") else {}) for r in reps],
        "source_weight": max(r["source_weight"] for r in reps),
    }
    ev["rank"] = rank_event(ev)
    return ev


def rank_event(ev: dict) -> dict:
    """Transparent ordering score for the active list (method ``active_rank`` v1). It orders a list; it is not a severity rating."""
    w = RANK_METHOD["weights"]
    comp = {
        "recency": math.exp(-ev["days_since_last_report"] / RANK_METHOD["recency_efold_days"]),
        "cases": min(1.0, math.log10(1 + ev["cases"]["value"]) / 5) if ev.get("cases") else 0.0,
        "deaths": min(1.0, math.log10(1 + ev["deaths"]["value"]) / 4) if ev.get("deaths") else 0.0,
        "countries": min(1.0, len(ev["countries"]) / 5),
        "source_type": ev["source_weight"],
    }
    score = sum(w[k] * comp[k] for k in w)
    active = ev["status"] != "declared_over" and ev["days_since_last_report"] <= RANK_METHOD["active_window_days"]
    return {"score": round(score, 4), "components": {k: round(v, 4) for k, v in comp.items()}, "active": active,
            "method": RANK_METHOD["name"], "method_version": RANK_METHOD["version"]}


def validate_events(reports: list[dict], prev_count: int) -> list[str]:
    problems = []
    if not reports:
        problems.append("no event reports parsed")
    ids = [r["report_id"] for r in reports]
    if len(ids) != len(set(ids)):
        problems.append("duplicate report ids")
    if prev_count and len(reports) - prev_count > max(50, 0.3 * prev_count):
        problems.append(f"sudden flood of new reports: {prev_count} -> {len(reports)}")
    if prev_count and len(reports) < 0.7 * prev_count:
        problems.append(f"report count fell from {prev_count} to {len(reports)}")
    return problems


def title_scope(reps: list[dict]) -> str:
    """The widest area that the titles state: global, multiple_countries, one WHO region (WHO notices only), or unknown."""
    titles = [r["title"].strip() for r in reps]
    if any(GLOBAL_TITLE_RX.search(t) for t in titles):
        return "global"
    regions = {k for r in reps if r["source_id"] == "who_don" for k, rx in WHO_REGION_TITLE_RX.items() if rx.search(r["title"])}
    if len(regions) > 1 or any(MULTI_TITLE_RX.search(t) for t in titles):
        return "multiple_countries"
    return regions.pop() if regions else "unknown"


def event_fingerprint(ev: dict) -> dict:
    return {"status": ev["status"], "cases": ev["cases"]["value"] if ev["cases"] else None,
            "deaths": ev["deaths"]["value"] if ev["deaths"] else None, "n_reports": len(ev["reports"]),
            "last_report": ev["last_report"], "countries": ev["countries"]}
