# Methods changelog

Versioned log of method changes. Each entry starts with `## YYYY-MM-DD — title`. Method versions appear in every trace
panel and export, so a change here must come with a version bump in the code.

## 2026-12-31 — Vaccination coverage on country pages
<!-- type: methodology -->

`vaccine_coverage` v1 (new). Country pages show WHO/UNICEF estimates of coverage with DTP3 and MCV2 from data.who.int, by year since 2000. Where WHO's
file gives 0 the site shows "no figure", because WHO's immunization database has none for those years. The estimates are background and enter no
calculation. No case figure changed.

## 2026-12-31 — The area stated in a notice's title
<!-- type: methodology -->

`title_scope` v1 (new). An outbreak whose notices name no country was headed "geographic scope unknown", even when the title gave an area. It now shows
what the titles state: global, multiple countries, or a WHO region, such as "WHO African Region". When titles differ, the widest area counts.
Where no title gives an area, the site says "place not identified". No country, count or map position is added. No figure changed.

## 2026-12-31 — One marker per place, and plain figures
<!-- type: methodology -->

Outbreak maps no longer draw the middle of a country beside a finer place in that country. Tables and downloads still list both. A checked figure
whose sentence has no "at least" or "about" is printed without the words "qualifier unknown"; downloads keep that value in the qualifier
columns. "More than" and "over" are now read as "at least", and "nearly", "almost" and "roughly" as "about". No figure changed.

## 2026-12-31 — Cities named with their region, and two influenza notices
<!-- type: methodology -->

`gazetteer_match` v4 also places a city when a notice puts the cases "in Urumqi, Xinjiang": a city followed by the region it lies in. Before, the
outbreak of MERS in China in December 2026 stood at the centre of the country. Two notices about people infected with swine-origin influenza
viruses (Brazil 2023, Germany 2022) moved from seasonal influenza to avian and other zoonotic influenza. The German
one has a title that fits both, so a person's reading of its text decides (`reviewed_notices` in `config/diseases.yaml`).

## 2026-12-30 — Reports from ReliefWeb, by title and link
<!-- type: methodology -->

`linked_reports` v1 (new). Once per full update the site asks ReliefWeb for reports of the last 60 days with the theme Health. A report is
listed on a disease page when its own title names that disease, and on an outbreak or country page when ReliefWeb also tags it with one of
the countries. Copies of WHO Disease Outbreak News are left out, because the site already lists them. Only the title, date, publisher, countries and link are
requested; no report text is fetched. These reports never create or change an outbreak, a status or a figure. A report about a disease its
title does not name is missed. No figure changed.

## 2026-12-27 — Influenza rankings need at least 100 samples
<!-- type: methodology -->

The table "Highest reported values" on the influenza page leaves out countries with fewer than 100 tested samples in the weeks shown, and
names them below the table. A share from so few samples can swing by many points. Maps already hatch these countries, and still show their
figure. No figure changed.

## 2026-12-26 — Counts from notices need a person's check
<!-- type: methodology -->

`count_review_gate` v1 (new). `regex_count_extraction` v2 and `single_country_sentence_count` v1 still read notices, but a reading is
published as a number only when `config/count_reviews.yaml` confirms or corrects it. An unchecked reading keeps its sentence, in
`counts_withheld`, and loses its number everywhere: event files, index, history, earlier briefings and bulk files. A review can name
the countries a total covers (`scope`) and the day it refers to (`data_as_of`, also read from "As of ..."). `as_of` is still the
date of the notice. `hold_reasons` lists why a sentence deserves a second look; it never publishes or changes a figure. `active_rank`
uses checked counts only, so outbreaks whose counts wait for a check move down the list.

## 2026-12-26 — Comparisons, rankings, zeros and weekly changes
<!-- type: methodology -->

- `same_places` v2 always compares the countries that reported both periods and gives their share of each total. Before, the comparison was left
  out when they made up less than 90%.
- `unconfirmed_zero` v1 (new) marks a zero that may be a missing report.
- `weekly_changes` v2: a briefing now covers Monday to Sunday. Before, two briefings in a row could cover the same day. A change is listed in the week its
  newer figure first counts as complete, or is revised after that. The rule and the number of all changes are printed.
- Disease tables leave out countries with fewer than 20 cases and name them. Dengue is listed by name.
- `quality_metrics` v2: the data quality page calculates completeness on the series the site shows. The methodology page states how often `signal_flags` marks a period.

## 2026-12-26 — Outbreak tables that can be joined
<!-- type: methodology -->

`events` now has one row per outbreak. Before, it repeated an outbreak's totals on each of its places, so adding up the file counted them
many times. `event_locations` and `event_counts` are new and join on `event_id`. The old layout stays for one release as
`events_by_location`.

## 2026-12-26 — Maps follow United Nations conventions
<!-- type: methodology -->

`un_boundary_conventions` v1 (new). Until now maps showed who holds an area in practice. Crimea is now drawn in Ukraine, the Golan Heights in Syria, Northern
Cyprus in Cyprus, Somaliland in Somalia, and Western Sahara in one piece. Jammu and Kashmir, Aksai Chin and Abyei belong to no country and show no figure.
No figure changed. The list is in `config/boundary_policy.yaml`.

## 2026-12-26 — Map shapes, label points and disputed areas
<!-- type: methodology -->

Label points lie inside their country; Australia's was in the Timor Sea. Overseas regions with their own code have their own shapes. Disputed areas get a dashed
outline (see the entry above). `gazetteer_match` v3 matches the longest place name first. Influenza percentages based on fewer than 100 samples are striped.

## 2026-12-26 — State per country and WHO statements, entered by a person
<!-- type: methodology -->

`country_status_review` v1 and `who_statement_review` v1 (new), described in the methodology. `checked_total_difference` v1 (new) lists the cases
newly reported from one checked total to the next.

## 2026-12-26 — Outbreak places read from lists, districts added, background sentences ignored
<!-- type: methodology -->

`gazetteer_match` v2 reads lists of places ("Jagtial and Karimnagar districts", "eight provinces: Ituri, Tshopo and ..."), adds districts,
and no longer uses sentences about earlier years, other outbreaks or where a disease could spread. A state named only through
its laboratory or health department is not a place of the outbreak. A name that fits two places is not guessed. Case counts that a notice
writes as a word are listed in a GitHub issue for a person to check and are not shown.

## 2026-12-26 — Weekly regional maps, spread over time and a cluster check
<!-- type: methodology -->

New methods `regional_weekly` v1, `regional_spread` v1 and `regional_clusters` v1, described in the methodology. Regional rates now
use official populations for the United States and Germany. Yearly regional maps are unchanged.

## 2026-12-26 — Newer dengue and cholera data; checks against printed totals
<!-- type: methodology -->

OpenDengue moved from V1.3.1 to V1.4, which adds 2025 and part of 2026. `recent_reports` v1 shows the newest weekly or monthly
counts beside the yearly headline for dengue and cholera. The weekly cholera source also counts acute watery diarrhoea, so it
is a separate series. Totals printed by a source are compared with this site's sums on every update. A newer OpenDengue
release now opens an issue; it is never taken over automatically, because releases change earlier figures.

## 2026-12-25 — United Kingdom influenza, counts in notices, comparisons and flags

- `sum_nations` v1 (new): a country that a source lists only in parts is the sum of its parts, for each surveillance
  system and week in which every part reported it. The total over all systems is everything the parts reported, for weeks
  in which every part reported something. Used for the United Kingdom in FluNet.
- `regex_count_extraction` v2: a count never starts inside a word, a decimal or a range ("COVID-19 cases", "4.5 cases
  per 100 000", "10-12 cases"), and a year is not a count ("in 2025 cases rose").
- `window_rate` v2: a rate is shown only when every week of the window was reported. v1 scaled the reported weeks up,
  which put weeks into the rate that nobody had reported.
- `same_places` v1 (new, `global.same_places`): the headline total beside the period before and the same period a year
  earlier, from places that reported both. Left out when those places are less than 90% of either total.
- `constant_panel_total`: the number of panel countries that reported each period is published (`global_panel.n`).
- Flags: measles rises are also compared with the same months of earlier years (`seasonal_check`), because reports
  rise in the same months of many years. Monthly series are flagged over 12 months, not 52. A value that follows a
  negative correction is not flagged, and no percentage is given when either value is negative.
- Weekly briefing: "newly flagged" now means first shown by this site since the last briefing. It compared dates with a
  window that no complete period could reach, so it was always zero.
- `thin_years` v1 (new): a new year does not become the headline while fewer than 75% of the usual countries have
  reported it.
- Staleness is counted from the newest period that at least half of the usual places have reported, and a dataset can
  state its own rhythm (`expected_cadence`).
- `reconcile_pairwise` v2: files about one kind of poliovirus are no longer compared with all-polio totals.
- Unusual changes in a source file (places that disappear, figures that change by a factor, unknown codes) open an
  issue for a person. They do not hold the update back.

## 2026-12-24 — One sentence that says what happened; totals that rest on one country

- `first_statement_quote` v1 (new): events carry `what`, one unchanged sentence from one of the three newest notices
  that says what was reported. Nothing is rewritten. When no sentence qualifies, none is shown.
- `global.top` (new) names the country behind a world total when it reported more than half of it.
- Figures of events that cover several countries, or whose case definition is not stated, are now shown on event
  lists and pages as a quotation with a note saying so. They are still never shown as a headline number.
- The data quality page lists the newest period shown for each dataset (`latest_shown`).

## 2026-12-24 — Recent weeks, places in titles, mpox by month, checks before publishing

- `revision_lag` v2: measured on recent periods only, over all values, and counted from the source's newest period. v1
  used the age of revised values alone, from the calendar date. Corrections to values from 2023 and 2024 gave ages of
  117 weeks (COVID-19) and 167 weeks (influenza), so both series were cut off at the maximum of 12 weeks.
- `title_place` v2 (was unversioned) and `group_by_disease_place_gap` v4: see METHODOLOGY, "Events".
- `sum_daily_to_month` v1 (new): mpox by month, now the default mpox series. The weekly series is unchanged.
- Weekly briefing: yearly figures are no longer listed, and the previous figure is the source's own (`prev_value`).
- Checks before publishing (new): see METHODOLOGY.
- An event that gets a new address keeps the record of the page it replaces.
- The published `lag` object: `p90_age` is gone (v2 does not use it), `n_values_compared` and `change_by_age` are new.
  `n_revised_points` now counts the compared values that changed.

## 2026-12-24 — When an outbreak counts as declared over

- `status_from_notice` v2 (was unversioned): the end of an outbreak is read country by country, from whole sentences,
  and an event is over only when every country in it is stated to have ended. Before, any "declared the end of" in the
  latest notice closed the whole event. See METHODOLOGY, "Status", and the corrections log.
- Events carry `countries_over`: each ended country with the sentence, the notice and its date.
- Names of pathogens that contain a place name (Crimean-Congo, Sudan virus, Zaire ebolavirus) no longer name a country.

## 2026-11-25 — Notice dates, German states

- WHO Disease Outbreak News: the publication date is now `PublicationDateAndTime` (the date a notice was first
  published) instead of `PublicationDate` (which WHO reset when it re-issued its archive). Notices first published
  before the dataset's `start` date are left out. Grouping, counting and ranking methods are unchanged, but their
  input is: 266 notices instead of 565.
- Tried and rejected: reading counts from the feed's `Epidemiology` field. All 28 readings it added were checked
  by hand and none described the event (they were global totals since 2003, yearly burden estimates or earlier
  outbreaks). The field is not requested and never read.
- `rki_state_calendar_year` v1 (new): see METHODOLOGY, "Germany by federal state".
- `ukhsa_region_onset_year` v1 (new): see METHODOLOGY, "England by region". Region outlines are built by combining
  boundary areas (`dissolve`, `group_shapes`).
- Images that a notice labels as a table are listed for human review (`table_images`); they are never read.

## 2026-11-25

- `single_country_sentence_count` v1 (new). A case or death count is attributed to one country of a multi-country
  notice only when a single sentence states it, names that country and no other, contains a totals phrase ("a
  total of", "cumulative", "as of", "to date", "so far"), contains no wording of an increment, subset or caption,
  and mentions no year before the notice's own. The first such sentence per country and measure is used.
- Human review of automated readings (new): `config/count_reviews.yaml` can confirm, correct, reject or add a
  reading; the outcome is published with the figure.
- `nndss_state_year_end` v1 (new): see METHODOLOGY, "United States by state".
- Regional name matching: a reviewed alias that two boundary regions answer to is settled in favour of the region
  whose own name it is (used for the state of Washington). Automatic matching is unchanged.

## 2026-11-12 — Correctness pass: influenza positivity, lag, event grouping v3, ranking v2, polio default
<!-- type: methodology -->
- `paired_positivity` v1: percent positive divides detections by samples only within a surveillance system that
  reported both; a system-week with more detections than samples is not computable. Values above 100% (for example
  1,209 detections over 4 samples) can no longer occur, and a test now fails the build if one is published.
- FluNet blank detections beside processed samples are read as zero (parser version 2). The first run after this
  change records the added zeros as new values in the revision history.
- Influenza flags, `rolling_baseline_c2` v2 on percent positive: minimum 100 samples (was 50); the lower end of the
  week's 95% Wilson interval must clear the threshold; "possible batch reporting" only after a week with no report,
  with a separate reason after a week with too few samples.
- `reporter_completeness` v1: recent weekly and monthly periods with fewer than 90% of the usual reporters are
  marked likely incomplete, in addition to the revision-based lag.
- Map windows with missing weeks are scaled to the full window and show the week count. Map legends use fixed,
  shared class breaks.
- `group_by_disease_place_gap` v3: a notice listing more than 10 countries is treated as a regional or global
  notice. It no longer adds its countries to an event or merges separate outbreaks (a single measles notice had
  produced a 237-country event).
- `active_rank` v2: weights 0.40 recency, 0.25 cases, 0.10 deaths, 0.05 countries, 0.20 source type.
- Polio default series changed from WHO WIISE to Our World in Data (wild plus vaccine-derived paralytic cases), with
  the wild and vaccine-derived parts shown under the headline. WIISE stays available as its own series; see
  LIMITATIONS for the anomalies that led to the change.
- Headline totals show what they are built from (measles: suspected, WHO total, laboratory-confirmed) and the same
  total for the constant panel of consistently reporting countries.

## 2026-11-11 — Event grouping v2, headline-count rule, positivity flags, constant panel, date basis
<!-- type: methodology -->
- `group_by_disease_place_gap` v2: notices that name no country are folded into the single country-level event of
  the same disease they overlap in time; if several overlap, nothing is merged. Retired event ids forward to the
  event that replaced them.
- Event cards show an extracted count only for events covering at most three named countries and with a stated
  case definition. Otherwise the figures stay on the event page, each with its quoted phrase.
- Influenza flags (`rolling_baseline_c2` v1) are now computed on percent positive (at least 10%, from periods with
  at least 50 samples) instead of on the number of detections, which rises whenever testing does.
- `constant_panel_total` v1: an optional world total over the countries that reported in at least 90% of the
  complete periods shown.
- Every series carries a `date_basis` (report date, source-assigned period, or calendar year) with the source's
  own field name. `freshness_days` can no longer be negative.

## 2026-11-10 — Dengue by first-level region; map missing-data reasons
<!-- type: methodology -->
`dengue_admin1_annual` v1: annual dengue counts by first-level region from the OpenDengue spatial extract, using the
same full-year rule as `dengue_annual_mixed`. Region names are matched to Natural Earth admin-1 boundaries only when
identical after case, accent and punctuation folding (or listed by a person in `config/admin1_aliases.yaml`);
unmatched names are published in the table and raised as an issue, never drawn. Counts only: no rates at this level.
Maps now distinguish "not yet reported for this period" (dotted) from "no report for this period" (hatched).

## 2026-11-10 — Signal flags v1 thresholds set after a first look at real data
<!-- type: methodology -->
`rolling_baseline_c2` v1: minimum count raised to 20 (weekly) and 30 (monthly); a flagged value must also be at least
twice the baseline mean; the seasonal check uses mean + 3 standard deviations. Reason: with the first real data the
plain three-standard-deviation rule flagged about 6% of country-weeks, mostly small fluctuations in low counts.

## 2026-11-10 — Initial method versions
<!-- type: methodology -->
`sum_daily_to_iso_week` v1, `sum_surveillance_systems` v1, `dengue_annual_mixed` v1, `window_rate` v1,
`revision_lag` v1, `reconcile_pairwise` v1, `group_by_disease_place_gap` v1, `gazetteer_match` v1,
`regex_count_extraction` v1, `active_rank` v1. Simulation engine 1.0.0, model spec 1.0.
