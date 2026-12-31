# Methodology

Understanding Outbreaks aggregates and explains official public reports. It is not a surveillance system, not an
early-warning service, not a forecasting service, and not medical advice. The same text, in plain language and in
four languages, is on the site's Methodology page; this file is the reference version. Method changes are logged in
`docs/METHODS_CHANGELOG.md`.

## Pipeline

`python -m uo.build` runs: fetch → archive raw files (SHA-256) → change detection → validate → record revisions →
derive series → lag estimates and signal flags → events → publish atomically. Network errors are retried with
exponential backoff. A schema change (missing column, non-200 response, wrong format) is a hard failure for that
dataset.

**Validation gates** (`timeseries.validate_dataset`, `events.validate_events`): row count at least the configured
minimum; known case definitions and period types; dates not in the future and not before 1900; finite values;
negative values only where the dataset allows them (source corrections); no duplicate record for a series and period;
compared with the previous snapshot, no drop of more than 20% in rows, no mass change to zero (more than 200 values
of 50 or more, or 1%), no flood of new events (more than 50 and 30%), no loss of 30% of events. Any failure
**quarantines** the dataset: the last good data stays live, the data-quality page shows it, and an issue request is
written with the failing source, the error, the last good snapshot and a schema diff where detected.

### How often it runs

- **Twice a day** (05:17 and 17:17 UTC) the full pipeline runs. Notice feeds are read on every run;
  time-series sources are re-downloaded at most once a day (weekly sources daily, monthly weekly, yearly monthly).
  The 05:17 run always rebuilds and deploys. The 17:17 run deploys only when something changed (a new or revised
  value, or a change to an outbreak); otherwise nothing is published and no snapshot is saved.
- **Every two hours** in between, `uo.notice_check` reads the recent part of the three notice feeds and compares the
  notice ids with the list the last run published (`events/report_ids.json`). If a feed lists a notice the site does
  not have, it starts a full run. The check writes no data. A source it cannot read is skipped; the full run is what
  reports source failures.
- **Update history.** Each run appends one line to `state/run_log.json` (start time, whether anything was published,
  which sources failed and why). The last 200 lines are published as `runs.json` and shown on the status page. A run
  that finds nothing new publishes nothing, so its line appears at the next publication.
- **What starts the runs.** GitHub starts scheduled workflows on a best-effort basis and was observed starting them
  up to seven hours late. A small external timer (`scheduler/`, a Cloudflare Worker with cron triggers) therefore
  starts both workflows at the times above. The schedules in the workflow files remain as a fallback; a fallback
  full update is skipped when another full update ran in the previous six hours.
- So a new official notice normally appears on the site within about two hours and a quarter of the source listing
  it. Edits to a notice already on the site are picked up by the next full run.

## Normalization

- Places: ISO 3166-1 alpha-3. Two-letter codes are converted with the GeoNames country table.
- Periods: ISO weeks starting Monday; months; years. Daily values are summed into ISO weeks and an unfinished final
  week is dropped (`sum_daily_to_iso_week` v1). Mpox is also summed into calendar months (`sum_daily_to_month` v1),
  and the site leads with those: about 50 countries report once a month, all dated in the same week, which made the
  weekly world total jump every fourth or fifth week although nothing had changed. A month holds four or five weekly
  reports, so a month with five can look about a quarter higher; changes between these months are not listed in the
  briefing.
- Values are kept exactly as published. Missing is never zero.
- Each series keeps its source, metric, case definition (confirmed, probable, suspected, notified, unknown, mixed,
  not applicable), the source's own wording for the definition, and its surveillance system. Different definitions
  always have different series ids and are never summed.

## Rates

`rate_per_100k = value / population × 100,000`, with the World Bank's most recent total population for the country.
One reference year is used for the whole series. Influenza uses percent positive (detections / specimens tested)
instead, because laboratory detections are not counts of people.

Map and ranking values use a window of complete periods (`window_rate` v1): the 4 most recent complete weeks, the
most recent complete month, or the most recent complete year, and need at least half of the window's periods.

## Recent reports beside a yearly headline

`recent_reports` v1. For cholera and dengue the page also lists, for each country with a report in the last 366 days, the
newest month, or the newest four weeks when all four are present (otherwise the newest week alone), and the same span one
year before when every period of it is present. Nothing is filled in, and countries are not ranked, because the spans
differ. A world total is drawn for cholera and AWD only; for dengue the countries report for different periods.

## Totals printed by the source

`config/published_totals.yaml` holds totals that a source printed itself. Each new file is added up for the same places and
dates. A difference above 5% opens an issue; above 15% the new file is not published and the last good data stays.

## Default display series

Set per disease in `config/diseases.yaml`. Rule: prefer the primary official publisher, then the finest time
resolution it offers with national coverage. Other series remain selectable in Analyst mode and are never blended in.

| Disease | Default series |
|---|---|
| Influenza | WHO FluNet laboratory detections, summed over surveillance systems (site-derived) |
| COVID-19 | WHO confirmed cases, weekly |
| Mpox | WHO confirmed cases, monthly sums of daily values (site-derived); the weekly sums are also available |
| Measles | WHO provisional monthly total (lab-confirmed + epi-linked + clinically compatible) |
| Cholera | Annual reported cases (Our World in Data, from WHO). Weekly cholera and AWD counts are shown beside it |
| Polio | Annual officially reported cases (WHO immunization data) |
| Dengue | Annual value built from OpenDengue with the broadest definition available (site-derived, "mixed") |

## Revision history (data vintage)

Each run compares every value with the previous snapshot and stores only what is new, changed or removed
(`timeseries.record_revisions`). The data "as of" a snapshot is the last stored change at or before it
(`timeseries.as_of`). Snapshot ids are UTC timestamps, permanent and immutable. The frontend rebuilds earlier views
from `/data/v1/revisions/`. **Vintage reflects what this site retrieved and published, not necessarily when a source
first released a number.** Events record status, counts, notices and countries per snapshot in the same way.

## Checks before publishing

Every update checks what it is about to say (`uo.checks`):

- an event does not close while its case count is still rising (by 5% and 10 cases or more between its last two notices
  with a count). The change is held, the event keeps its last status, and a person decides in
  `config/status_reviews.yaml`;
- a title that names a country the site did not use, and an event whose id, countries and notices do not agree, are
  reported;
- a headline that trails the newest period reported by at least 90% of the usual countries by more than four weeks or
  two months is reported (`headline_max_behind` sets another limit for a dataset);
- a change listed in the briefing uses two figures from the source, and the source must have published or revised the
  newer one that week. Yearly figures are not listed.

Reports are GitHub issues. The rest of the update goes on.

## Reporting lag and "likely incomplete"

`revision_lag` v2 (`signals.estimate_lag`): earlier snapshots, one per week and at least 14 days old (45 for monthly
sources), are compared with the newest one. For each age, counted from the newest period the source had at the time,
the changes since then are added up over all countries and divided by the total. The lag is the number of newest periods
before that share stays below 5% for two ages in a row, at least the configured default and at most 12. All values
count, also those that never changed, and only the 13 newest periods are compared, so corrections to old data cannot
hide recent weeks. Until two such snapshots and 20 values per age exist, the configured default is used and labelled
"configured default" (weekly 2, mpox 4 weeks or 1 month, monthly 2, yearly 0). Single countries can still be revised
after a period counts as settled. A figure that a country reports late for the first time is not a change: thin recent
periods are found by the count of reporting countries below. One large country that is always late is found by neither
rule, so a recent world total can still rise when its report arrives.

`reporter_completeness` v1 (`signals.completeness_lag`), weekly and monthly sources: "usual" is the median number of
places reporting per period over the periods 16 to 5 before the newest one. Walking back from the newest period, a
period counts as incomplete while fewer than 90% of the usual number have reported (at most 8 periods). The lag used
is the larger of this count and the revision-based estimate, and the series metadata says which one applied
(`lag.basis`, `lag.completeness`). This is what marks a week with 71% of the usual influenza reporters as incomplete
even though the configured default would not.

The last `lag` periods up to the source's data edge are marked likely incomplete. They are shaded on charts, hatched
in tables, excluded from trend values, percentage changes, map windows, movers and signal flags, and can be hidden.

## Cross-source reconciliation

`reconcile_pairwise` v1: where two datasets report the same disease, place, period, period type, metric and case
definition, both are shown. They are flagged as disagreeing when they differ by more than 5 and by more than 5% of
the larger value. Nothing is averaged or merged, and derived series are not compared.

## Comparing world totals

A world total moves when disease activity changes and also when more or fewer countries report. `same_places` v2 gives the
headline period beside the period before and the same period a year earlier, adding up only the countries that reported
both. It is always given, with the share of each full total that these countries make up, because a comparison that covers half of
a total has to be read as one. The "same countries" line
(`constant_panel_total` v1) keeps to countries that reported at least 90% of the complete periods shown. A period that one
of them missed looks lower, so the number that reported is published with it.

## Zeros that may be missing reports

`unconfirmed_zero` v1. Some monthly and weekly figures are the difference between two running totals. When a country has not
reported, the total stays the same and the difference is zero, which looks like "no cases". A zero is marked unconfirmed when the
country reported in at least four of the six periods before, usually with cases, and 20 cases or more together. It stays zero in every total, is counted apart from other
zeros, and is named on the disease page.

## Automated signal flags

`rolling_baseline_c2` v1 (`signals.compute_flags`), in the spirit of the EARS C2 method (Hutwagner et al. 2003), on
each country's default weekly or monthly series:

- baseline = 7 periods ending 3 periods before the tested period, with at least 5 values;
- flagged when `value > mean + 3 × sd`, `value ≥ 2 × mean`, and `value ≥ 20` (weekly) or `30` (monthly);
- `sd` is never taken below `sqrt(mean)`, which protects low counts;
- never in periods marked likely incomplete;
- not in holiday weeks (ISO weeks 52, 53, 1), and not when the previous period is missing or zero (batch reporting);
- influenza, and measles because its reports rise in the same months of many years, must also exceed `mean + 3 × sd` of the same time of year (± 2 periods) in at least
  2 earlier years.

Influenza is flagged on the percentage of samples positive (`rolling_baseline_c2` v2 for this basis):

- `paired_positivity` v1 (`timeseries.flu_paired`): detections and samples are divided only when the same
  surveillance system reported both for the same week. A system that reports detections without samples does not
  enter the ratio, and a system-week with more detections than samples is dropped as not computable. Dividing the
  national sum of detections by the national sum of samples mixed systems and produced values above 100%.
- FluNet has no row for the United Kingdom. Its four nations report under WHO's own codes (X09 to X12). The United
  Kingdom is everything they reported (`sum_nations` v1), for weeks in which all four reported something. The series of a
  single surveillance system needs all four in that system, so it has more gaps.
- FluNet leaves the detections field blank, never 0, when samples were tested and none was positive (the file
  contains no zero; wherever the negative count is filled in on such rows it equals the samples processed). A blank
  detections field beside a positive number of samples is therefore read as zero. It stays missing when no samples
  were processed or when the negative count is lower than the samples processed.
- A week needs at least 100 paired samples and at least 10% positive. The lower end of the week's own 95% Wilson
  interval must also be above the threshold; otherwise the candidate is recorded as
  `suppressed-within-sampling-uncertainty`.
- "Possible batch reporting" applies only after a week with no report. A candidate that follows a reported week with
  too few samples is recorded as `suppressed-previous-week-too-few-samples`. A 0% week is a value, not a gap.
- The map value for a country is paired detections ÷ paired samples over the window, shown only from 50 paired
  samples; otherwise the country is drawn as "not computable" with the reason.

The seasonal rule is strict on purpose. During a normal season nearly every candidate is set aside as
`suppressed-within-seasonal-range`, because a rise at that time of year is expected (for example about 30% positive
in Canada in week 48). A week is flagged only when it is well above the same weeks of earlier seasons, or when the
rise is outside the season. The alternative, flagging every seasonal rise, would flag most temperate countries every
winter.

Suppressed candidates are published with the reason, so every decision can be inspected. Flags are informational
labels with a fixed neutral wording. They produce false positives (reporting changes, testing drives, backlogs) and
miss real changes. Annual series are not flagged. In simulated stable series without any unusual event the check still
flagged up to about 4 in 100 periods, so a single flag means little. "Recent" flags cover 12 weeks or 12 months. Parameters are published in `/data/v1/flags/{disease}.json`.

## Event notices

- **Disease normalization:** a declarative alias table; the longest alias wins; unmatched names go to "Other /
  unclassified" and into an issue request. Nothing is guessed.
- **Date of a notice:** the date it was first published. WHO's feed carries two dates; `PublicationDate` was reset
  when WHO re-issued its archive, so `PublicationDateAndTime` is used. Notices first published before 1 January
  2022 are not shown.
- **Tables:** many notices give per-country figures in a table published as a picture. Pictures are never read.
  They are listed, with every automated reading nobody has checked, by `scripts/count_review_queue.py`, so that a
  person can record the figures in `config/count_reviews.yaml`.
- **Place in a title** (`title_place` v2): the part after a dash, a comma or "in", however the dash is written, when it
  names every country the title names. A title about returning travellers names no place.
- **Area when no country is named** (`title_scope` v1): read from the notice titles only: global, multiple countries, or one WHO region (from
  WHO notices). When titles differ, the widest area counts. Otherwise the site says "place not identified".
- **Grouping** (`group_by_disease_place_gap` v4): same disease, at least one common country (or neither names one),
  at most 120 days apart. A notice that matches two open groups joins them. A notice about the world or a region, or
  one that lists more than ten countries, never joins an event of named countries. A "multi-country" notice joins only
  an event that covers several. Event ids persist between runs. An id names a place, so when an event is split the
  part in that place keeps it, and otherwise the old address leads to the event the page was about.
- **Counts** (`regex_count_extraction` v2, `single_country_sentence_count` v1, `count_review_gate` v1): a program reads the first stated case
  and death counts, with the sentence and the definition. A reading is published as a number only when a person has confirmed or
  corrected it in `config/count_reviews.yaml`. Until then the page gives the sentence. A reviewed figure states the countries it
  covers (`scope`) and the day it refers to (`data_as_of`).
- **Cases newly reported** (`checked_total_difference` v1): the difference between two checked totals with the same definition, the same countries and a
  stated day each. It counts reports, not onsets, and is not given where one of these differs.
- **What WHO says** (`who_statement_review` v1): up to three sentences per outbreak, on risk, emergency status and travel, copied unchanged
  from WHO notices by a person into `config/who_statements.yaml`. A sentence that is not in its notice word for word is left out and reported.
- **State per country** (`country_status_review` v1): ongoing, waiting period, imported cases only, declared over, or not read, entered by
  a person with its sentence in `config/status_reviews.yaml`. The event as a whole is
  ongoing while an entry quoted from its newest notice says so for one country; after a newer notice it is "reported" until a person has read that one.
- **What happened** (`first_statement_quote` v1): one unchanged sentence from one of the three newest notices, the first
  that says something about cases, deaths, transmission or an outbreak and names the disease or gives a count. Sentences
  that name another disease or only other countries, lean on the sentence before, or are longer than 280 characters, about an
  earlier year or outbreak, or about the end of an outbreak are passed over. If none qualifies, the page says so.
- **Status** (`status_from_notice` v2): "ongoing" only when the latest notice says so. "Declared over" only when
  notices state the end of the outbreak in every country they are about. The rule is strict on purpose: a missed ending
  is less harmful than a false one.
  - Only three forms of sentence count, and only when they name the country: "COUNTRY declared (or announced) the end of
    the DISEASE outbreak", "the DISEASE outbreak in COUNTRY was declared over", and "outbreaks were declared over in A,
    B and C". A sentence that names no country, such as "the Ministry of Health declared the end", is not used, and
    neither is one in which a state, a province or another country declares.
  - The sentence is not used when it is about a plan, a condition, a denial, an earlier outbreak, another disease, a
    phase or a response campaign, when it names a second country or a place within the country, when its date is after
    the notice or more than 45 days before it, or when it or another sentence of the notice says that the outbreak
    continues or reports a new case or outbreak after the ending. These checks compare wording, so a phrase they do not
    know can still be missed.
  - A country is open again when a later notice reports on it, or on many or unnamed countries, without repeating the
    ending.
  - Each ending is published with its sentence, date and notice (`countries_over`).
  - Otherwise the status is "reported", and after 90 days without a notice "no recent update", a recency indicator and
    not a judgment. A real ending worded in another way therefore shows as "reported" at first.
- **Summaries** (`template_summary` v1) are assembled in the interface from structured fields, with quoted phrases
  marked and the original notice linked. They contain no advice or speculation.

## Geocoding and precision

`gazetteer_match` v4, offline only. The longest name is matched first and then taken out of the text, so "San Miguel de Tucumán" is not
also read as "San Miguel". Countries come from the notice title (or a feed's country list), matched
longest-name-first. A region or district is added when the notice calls it one, alone or in a list ("Ituri and Tshopo provinces",
"districts of A and B", "eight provinces: A, B and C"), and its name fits exactly one place of the countries concerned; a city of
100,000 or more when written as "city of X" or "X city", or when the notice puts the cases "in Urumqi, Xinjiang": a city followed at
once by the region it lies in. Sentences about an earlier year, another outbreak, or where a disease
could spread are not used, and neither is a state named only through its laboratory or health department. A region that shares its
country's name needs the word after it, because "a region of Mexico" is any region. Region and district positions are the
population-weighted centre of their GeoNames cities; a district without a listed city is not placed. Every location carries its
precision (country, admin1, admin2, point).

Case counts that a notice writes as a word ("seven laboratory-confirmed cases") are not shown. For active outbreaks without a count they
are listed in a GitHub issue with a ready entry for `config/count_reviews.yaml`, and appear only after a person adds it.

## Vaccination coverage

`vaccine_coverage` v1. Country pages show WHO/UNICEF estimates of the share of children who had three doses of a diphtheria, tetanus and pertussis
vaccine (DTP3) and two doses of a measles vaccine (MCV2), for each year from 2000. The figures are copied from data.who.int, which offers them under
CC BY 4.0. They are WHO's and UNICEF's estimates, not counts, and enter no rate, flag, ranking or outbreak on this site.

- **Zeros.** WHO's file gives 0 for MCV2 in many years. On 2026-12-31 the 173 countries that could be matched by name were compared with WHO's
  immunization database: all 1,263 of their zeros had no figure there. A 0 is therefore published as "no figure" and its year is listed in `zero_years`.
- **Age.** The file dates from 15 July 2025 and ends in 2024. In the same comparison WHO had since revised 125 of 4,308 DTP3 values (by up to
  44 points) and 99 of 3,045 MCV2 values (by up to 79 points). The newer figures are under WHO's general terms, so the page links to them.
- **Checks.** A file is refused when a column, the indicator's name or its unit range changes, when a country has two values for a year, or when
  fewer than 185 countries are present. The last good files then stay. The files are asked for once a month.
- **Dated links.** Earlier versions are not kept, so a page opened as of an earlier day leaves this section out.

## Subnational data (first-level regions)

Method `dengue_admin1_annual` v1 (`pipeline/uo/subnational.py`). One product so far: annual dengue counts by
first-level region, for the countries where OpenDengue reports at that level.

- **Annual values.** For each region and year: an annual record if the source has one; otherwise the sum of 12
  monthly records; otherwise the sum of at least 52 weekly records. Where several case definitions exist the
  broadest is used, and the definition is published with every value. The current year is left out.
- **Matching names to boundaries.** A source name is matched to a Natural Earth admin-1 region of the same country
  only when the two are identical after removing case, accents, punctuation and generic words such as "province"
  (spacing is also ignored, so "Chonburi" matches "Chon Buri"). A name that fits two regions is ambiguous and not
  matched. Nothing is matched by similarity. A person can add a reviewed mapping in `config/admin1_aliases.yaml`. A name that was reviewed and cannot be drawn
  (a part of a boundary region, a region newer than the boundary file, a different kind of unit, or a duplicate
  spelling that would conflict) is listed there under `not_mappable` with its reason; it stays in the tables.
- **United States by state.** For measles, mpox and cholera, the value for a state and year is the cumulative
  year-to-date count in the last week (52 or 53) of that year in the US CDC NNDSS weekly tables, as published that
  week. The tables are provisional, so later corrections are not included, and the current year is never used. A
  "-" in the table is a zero; any other flag means no figure. Measles is the sum of imported and indigenous cases,
  and only when both have a figure. New York State is the sum of the "New York" and "New York City" rows, which the
  source reports separately. Territories are listed but not drawn.
- **Germany by federal state.** For influenza, the value for a state and year is the sum, over the reporting weeks
  of that ISO-week year, of laboratory-confirmed cases notified under the German Infection Protection Act, all
  ages, from the Robert Koch Institute's open data file. The file has no rows with zero cases, so a week without a
  row for a state is a week without notified cases there; this was checked by adding up the states, which equals
  the national row for every complete year. A year is used only when the national row is present for each of its
  weeks, and the current year is never used. Counts of confirmed cases depend on how much testing is done.
- **England by region.** For measles, the value for a region and year is the sum of laboratory-confirmed cases by
  week of symptom onset over that ISO-week year, from the UKHSA data dashboard. A year is used only when every week
  is present and none is flagged by the source as still within its reporting delay; the current year is never
  used. The source covers England only: Scotland, Wales and Northern Ireland are drawn without data. The boundary
  file has no outline for England's nine regions, so each is made by combining the areas the boundary file itself
  assigns to that region and removing the borders they share. Three region names differ between the two and are
  mapped by a reviewed entry in `config/admin1_aliases.yaml`.
- **Several sources for one disease.** Regional figures for a disease can come from different sources in different
  countries (measles: United States and England). Each country's file names its own source and method; figures
  from two sources are never combined for one country.
- **Unmatched names** stay in the published table, marked as not on the map, and are listed in a GitHub issue.
- **Two names for one region.** If two source names match the same region and both report the same year, the
  region is left off the map for that year and the table says so; the values are never added together.
- **Counts, not rates, on yearly maps.** Weekly maps use rates where an official regional population is recorded (see below).
- **Not done.** Second-level (district, municipality) records are not added up into regions.
- **Boundaries** are simplified (outline thinning at 0.01 degrees, three decimal places, islets below about 4 km²
  dropped unless they are a region's only polygon). They are approximate.

## Country boundaries

`un_boundary_conventions` v1. Maps follow the conventions of United Nations maps. The United Nations' own boundary files may not be republished as open
data, so this site redraws the public-domain shapes of Natural Earth 1:50m by the list in `config/boundary_policy.yaml`. Each area was compared
with the boundary service of the World Health Organization on 26 December 2026. The maps are this site's own; the United Nations has not approved
them, and they imply no opinion on the legal status of any territory.

- Crimea is drawn in Ukraine, the Golan Heights in Syria, Northern Cyprus in Cyprus, Somaliland in Somalia, and Western Sahara in one piece.
- Jammu and Kashmir, Aksai Chin and Abyei belong to no country: grey, with a dashed outline and no figure. National totals can still include them.
- Western Sahara, Arunachal Pradesh, the Ilemi Triangle and Kosovo get a dashed outline.
- Kosovo, Taiwan, Hong Kong and Macao are drawn apart, unlike on WHO's maps, because some sources report them separately. Coloured as part of Serbia
  or China they would show a figure that is not theirs.
- The Hala'ib Triangle and Bir Tawil are not marked, because Natural Earth's file has no shape for them.
- Regional maps show regions as sources report them, with the same dashed areas on top.

Shapes are grouped by country code before a label point is
chosen, and that point always lies inside the country's largest part. Overseas regions with their own code (French Guiana, Réunion,
Mayotte, Guadeloupe, Martinique) have their own shapes and never take the colour of the country they belong to. The dashed areas are published in `disputed.geojson`.
Water is neutral grey, because a blue sea looks like a class of the colour scale. White stripes mark an influenza percentage based on fewer than 100
samples (below 50 over four weeks, or 20 in one week, none is given). Events without a position are named under the map.

## Weekly regional maps, spread and clusters

`pipeline/uo/regional.py`. Regions by week: US states (measles, mpox, cholera), German states (influenza), English regions
(measles) and the countries whose dengue regions OpenDengue lists by week.

- **`regional_weekly` v1.** A map value adds up four weeks in a row. A region with a missing week is left blank. For the
  United States each week is the growth of the cumulative count since the table before, because the count for a single week
  misses late reports; it belongs to the week of the report. A cumulative count that fell gives no figure. For Germany the
  last two weeks, and for England the weeks the source flags, are treated as incomplete.
- **Rates** use `config/region_population.yaml`: official figures for the United States (Census Bureau) and Germany
  (Eurostat). A test checks that the regions add up to the national total. England and the dengue countries show counts.
- **`regional_spread` v1.** Counts regions with at least one case in the four weeks. A region is "newly reporting" when it had
  no case in the eight reported weeks before. Neighbours share a border of the boundary file, not just a corner. The same is
  done for countries (cholera with AWD by week; measles and mpox by month, with three quiet months). It says nothing about
  how or from where a disease moved.
- **`regional_clusters` v1.** Local Getis-Ord Gi* with 9,999 conditional permutations on rates smoothed towards the national rate
  (Marshall's empirical Bayes estimator), one-sided, with a 5% false discovery rate over all regions. It runs only with at
  least 10 regions, reports from 80% of them and 30 cases. Regions without neighbours are not tested. The random seed is
  fixed, so the same data give the same result. In 150 simulated maps per setting, maps without a cluster gave one in 0 to
  3% of cases. On the US map a planted cluster of five states with four times the usual rate was found in 17%, 79% and 95% of
  maps with 60, 500 and 5,000 cases; the marked states were usually its centre, not all of it. On the German map, with 16
  states, such a cluster was found in at most 14%.
- **What it is not.** No alert, forecast or risk rating. Differences in testing and reporting also make clusters. Clusters are
  not computed between countries, because reporting differs too much between them.

## Maps

Class breaks are fixed and shared by every map, period and view of a measure: rates per 100,000 use tenfold steps
(0.01, 0.1, 1, 10, 100) and percent positive uses 2, 5, 10, 20, 40. A colour therefore always means the same range.
(Earlier versions used sextiles of whatever was on screen, so the top class could span 0.76 to 168 per 100,000.)

A rate is shown only when every week of the window was reported. When some weeks are missing, the map shows no rate, and
the sum of the reported weeks and their number are given instead. Nothing is filled in.

- **Why a place has no value.** For a given period a place is either "not yet reported" (it has reported to this
  source before, and this period is later than its last report; dotted) or "no report for this period" (hatched).
  The tooltip and the table also say when a place has never reported to the source. None of these means no disease.
- **Projections.** The interactive map offers Web Mercator and a globe. Mercator inflates areas far from the
  equator. The equal-area view and the small multiples use the Equal Earth projection, drawn as plain SVG.
- **Small multiples** by period share one colour scale; by disease each panel has its own scale and its own latest
  complete period, and the page says so.
- **Event points** are sized by how recent the latest notice is. A faint ring marks a notice that names only a
  country or a first-level region: the wider the ring, the vaguer the location. The middle of a country is not
  drawn when the notice names a finer place in that country; the table of places still lists the country.
- **Colour-vision check (2026-11-11).** The colour scales and the event markers were run through a simulation of
  protanopia, deuteranopia and tritanopia (Machado et al. 2009 matrices, full severity). The rate scale keeps a
  strictly decreasing lightness in all four conditions, with a smallest step between neighbouring classes of
  CIE76 ΔE 9 (protan, the two palest classes) and ΔE 11 or more elsewhere. The reporting-completeness scale was
  redrawn after the check: its two palest steps were ΔE 5.6 and 8.2 even for typical vision; they are now 9.7 or
  more in every condition. Event markers were darkened from `#7a5c00` to `#4d3900`: against every class of the
  rate scale either the marker or its white ring now has a luminance contrast of at least 3.4:1 (the old colour
  fell to 2.6:1 on the middle class). This is a computed check, not a test with colour-blind readers.
- **Basemap.** OpenStreetMap data as Protomaps PMTiles, built by `.github/workflows/build-basemap.yml` and served
  from the project's own bucket. Shaded areas are drawn beneath the basemap's place labels.

## Outbreak Spread Explorer

The Spread Explorer (`/spread/{event_id}`) replays one event notice by notice. It is a map of reporting, not of
transmission, and it is built only from the event file the pipeline already publishes (`events/{id}.json`).

- **Date shown for a country**: the publication date of the earliest notice in the event that lists the country in
  its country field (or, failing that, the earliest notice from which the site located a place in that country). It
  is labelled "first official notice", never "first case". If an earlier notice mentions the country only in its
  text, and one of the sentences the pipeline quotes shows that, the sentence is displayed beside the country; the
  map date does not change.
- **Routes**: none are drawn and none are inferred. There are no lines or arrows between places. Sentences about
  importation, travel or evacuation (`route_quotes`) and about symptom onset (`onset_quotes`) are shown verbatim.
  They are picked by keyword (`events.py`, `ROUTE_RX`, `ONSET_RX`) and can miss context.
- **Adjacent countries**: land neighbours (Natural Earth) of countries with a notice are hatched and labelled
  "adjacent". This is geography only.
- **Regions and towns**: a first-level region named in a notice is drawn as a dashed ring at the region's
  population-weighted centre; the position within the region is unknown. A dot is drawn only for a town a notice
  names, and marks the town, not a case.
- **Counts**: the label under the map is the most recent case count a notice had stated by the selected date, in the
  notice's words. It is omitted for events whose counts are suppressed (several countries or mixed definitions).
- **Reporting completeness**: each country carries its `reporting_health` text for the disease's routine series,
  or a statement that the site holds no such series.
- **Side-by-side series**: the routine default series for up to six countries, on one time axis and optionally one
  vertical scale, with the incomplete recent periods drawn as in every other chart.
- **No projection**: nothing on the page extends past the last notice.
- **Exports**: GeoJSON (points with precision and notice provenance; a `metadata` member with sources, snapshot and
  caveats), a CSV bundle with provenance sidecar and data dictionary, and a link pinned to the snapshot and date.

## List order of outbreaks

`active_rank` v2: `0.40 × recency + 0.25 × cases + 0.10 × deaths + 0.05 × countries + 0.20 × source type`.

- `recency = exp(−days since last notice / 30)`. This is an e-folding scale (37% after 30 days), not a half-life.
- `cases = min(1, log10(1 + cases) / 5)` and `deaths = min(1, log10(1 + deaths) / 4)`: they saturate at 100,000 cases
  and 10,000 deaths.
- `countries = min(1, countries / 5)`. An event whose notices name no single country scores 0 here.
- `source type`: 1.0 WHO Disease Outbreak News, 0.8 ECDC epidemiological updates, 0.6 CDC travel notices
  (`source_type_weight` in `config/datasets.yaml`).
- v2 raised the weight of source type (0.10 → 0.20) and lowered breadth (0.10 → 0.05), so a standing travel notice,
  which is re-dated often and states no counts, no longer sits above a WHO outbreak notice with counts.

Events not declared over with a notice in the last 180 days are "active". The score orders a list; it is not a
severity rating.

## Workbench transforms

Fixed order: per-capita → rolling average (trailing; blank if any period in the window is missing) → cumulative →
percent of peak → align by first report. Log scale is display only. Active transforms appear in the chart subtitle,
the trace panel and every export. "Copy as code" reproduces a view from the revision history at a fixed snapshot.

Safeguards built into the tools: warnings when a query, chart or pivot combines case definitions, sources, diseases
or likely-incomplete periods, with a one-click restriction; defaults use the default series, per-capita rates and
exclude incomplete periods; user overlays are labelled and left out of data exports.

## Data quality page

Built from pipeline outputs: last successful fetch, cadence, latest period and its age, completeness (share of
ever-reporting places present in the most recent complete periods, calculated on the series that the site shows, which is named), revision rate, lag, link-check status, license.
A source is stale when its latest period is older than twice its cadence plus 14 days.

## Simulation engine

See `docs/SIMULATION.md`. The engine cannot read the reported data; there is no fitting, calibration,
reproduction-number estimation, nowcasting or forecasting on this site.

## Limitations and a warning

See `docs/LIMITATIONS.md`. **Do not compare counts across diseases**: each is counted by a different surveillance
system under a different case definition. Compare a disease with itself over time, or places within one disease and
definition, preferably per 100,000 people.
