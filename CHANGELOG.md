# Changelog

Release notes. Each entry starts with `## YYYY-MM-DD — title` and is shown on the public changelog page.

## 2026-12-27 — Tables that screen readers can name
<!-- type: release -->
- Every data table now has a name, taken from the heading above it, and its column headers are marked as such.
- Influenza: countries with fewer than 100 tested samples are named below the ranking instead of being placed in it.

## 2026-12-25 — Charts that show who reported
<!-- type: release -->
- Bars under every world total show how many countries reported each period.
- Disease pages compare the latest total with the period before and a year earlier, counting only countries that
  reported both.
- Downloaded charts and maps carry their key.
- Unfinished weeks are dashed when years are compared, and a menu chooses the country.
- Outbreaks in the same country share one numbered dot on the home map.
- A country that stopped reporting no longer has a figure called "Last 52 weeks".

## 2026-12-25 — New design
<!-- type: release -->
- The site now looks like the reference publication it is: a white page, ruled tables and one typeface.
- The home page lists outbreaks and world totals as tables, so they can be scanned by disease, place and date.
- Navy and yellow come from the two ends of the map scale. Any other colour marks data, a link or a status.
- New mark: an epidemic curve whose last bar is open, because the newest week is still being reported.
- Correction of a label: counts read from a notice said "data as of" with the date of the notice. They now say "from
  the notice of" that date, because the notice may describe an earlier day.
- Searching for a disease and a country opens with the notices about that disease, also when there is no chart for it.
- Laboratory detections of influenza are no longer shown as a rate per 100,000 people. They are not a count of people ill.
- A country's latest figure can be cited in one step. Search understands phrases such as "is there ebola in kenya".
- Charts are drawn at the size of the screen, so their labels can be read on a phone.
- Keyboard: focus stays visible, menus and guides close with Escape, and charts can be read with the arrow keys.
- No published figures, sources, addresses or downloads changed.

## 2026-12-24 — Clearer first page and outbreak summaries
<!-- type: release -->
- Each outbreak now says what was reported in one unchanged sentence from an official notice, with its source and date.
- A world total says when one country reported more than half of it.
- The home page is shorter. Filters, the table, downloads, citing and embedding are under "More" below the map, and
  always visible under "More options".
- Figures of outbreaks in several countries are quoted with a note, instead of being left out.
- About, Methodology, Sources, Data quality, Glossary and the Reporter's guide can be read without scripts.
- Buttons and links are easier to tap on phones.

## 2026-11-25 — Correct notice dates, German states, offline reading, review tools
<!-- type: release -->
- Correction: WHO notices are dated by when they were first published, not by a later re-issue. 299 archive
  notices from 1998 to 2021 are no longer shown as recent, and 128 outbreak pages built from them were withdrawn
  (see the corrections log). A withdrawn page's address now says so.
- Germany by federal state: laboratory-confirmed influenza cases per complete year, from the Robert Koch
  Institute's open data (CC BY 4.0).
- England by region: laboratory-confirmed measles cases per complete year for England's nine regions, from the
  UKHSA data dashboard (Open Government Licence v3.0). Scotland, Wales and Northern Ireland are not in the source.
- Offline reading: pages and data a browser has already opened are kept on that device and open again without a
  connection, with a notice that they may be out of date. Nothing is fetched ahead of time or sent anywhere.
- Glossary: provisional, cumulative, laboratory-confirmed and automated reading added; the outbreak page links the
  case definition and the "automated" label to their entries.
- For maintainers: `scripts/count_review_queue.py` lists the notices whose tables are published as pictures and
  every automated reading nobody has checked, with entries ready for `config/count_reviews.yaml`.
  `translations-report.mjs --sheets` writes a review sheet per language and `translation-review-apply.mjs` applies
  a completed one. `docs/READER_TEST.md` is a script for testing the site with three readers.
- Not done, and why: tables in notices are pictures, which the site does not read; WHO's "Epidemiology" field was
  tried as a source of counts and rejected because it describes the disease in general, not the event.

## 2026-11-25 — Context, story kits, US states, dark appearance
<!-- type: release -->
- Context for the headline figure: disease pages show the same week (or month) in each of the last five years, with
  the number of countries behind each total; country pages show the highest and lowest period of the past year and
  the same period a year earlier.
- Outbreak pages: a figure for one country is shown when a notice states it as a total in a sentence naming only
  that country. This is deliberately narrow; figures in tables are not read. A person can confirm, correct or
  reject any automated reading in `config/count_reviews.yaml`, and the page then says so.
- Story kit: a printable page for each outbreak with the key facts, every notice, the sources' own words for each
  figure, the sources and a ready citation.
- United States by state: measles, mpox and cholera, from the US CDC weekly notifiable-disease tables (provisional
  year-end cumulative counts). New York State is the sum of the state and New York City rows.
- Pre-built pages now contain their headline content as plain HTML, so they are readable before scripts load.
- Dark appearance, following the device setting or chosen in the footer. Charts and maps stay on light paper.
- Methodology page: contents beside the text; a duplicated parameters block removed.
- Regional maps of countries that cross the date line (the United States, Russia, Fiji) are centred correctly.
- ECDC: licence recorded as CC BY 4.0 unless otherwise stated, from ECDC's own notice.

## 2026-11-25 — Checks before publishing
<!-- type: pipeline -->
- The browser checks that ran against the live site after each deploy now also run against the freshly built site
  before it is published, and in CI. A build that breaks the map, search, an embed, the briefing or link previews
  is not deployed.

## 2026-11-18 — Identity, weekly briefing, policies and update history
<!-- type: release -->
- Shared links: every page now has its own title, description and preview card, and the site has a sitemap.
- Look: a wordmark, the site's own typefaces (Inter and Source Serif 4, served by this site), one style for every
  chart, and exported images that end with the same band: name, data date and address.
- New pages: privacy, accessibility, corrections policy and editorial standards, linked from every page's footer,
  and a designed "page not found" with search.
- This week in official reports: a one-page briefing for each week at a permanent address (for example
  /en/briefing/2026-W47), with a ready citation and a print layout.
- The home summary leads with outbreak events that name a country, and quotes the notice's count where it has one.
- Status page: an update history showing when each update ran, whether it published anything and which sources
  could not be read, plus every data version published.
- Loading placeholders instead of "Loading…", and one style for empty sections.

## 2026-11-18 — Fixes to updates and checks
<!-- type: pipeline -->
- The Monday weekly build had been refused by GitHub since its permissions changed; it starts again.
- A deploy that fails on a malformed answer from the hosting service is retried instead of failing the run.
- The live-site check retries once before reporting a failure, and a source-failure issue is closed automatically
  when that source is read successfully again.
- Dengue: the Philippines' regions are recorded as a different kind of unit from the boundary file's provinces.

## 2026-11-12 — Clearer pages
<!-- type: release -->
- Home page: one sentence, a large "Find a country or disease" box, then a summary in plain sentences built from the
  data (the latest official outbreak notices and the latest complete world totals), each linking to its page.
- Navigation fits on one row; reference pages are under "More". The Simple / Analyst switch left the header:
  "More options" on the page and on each chart turns the detailed view on where it is needed.
- Country pages open with one sentence and three figures: the latest complete period, the last year, and how up to
  date the country's reporting is.
- Plain labels: "Reported cases" instead of "Cases (notified (reported))", "DR Congo" instead of "Congo - Kinshasa",
  and source chips that read "Source: …" or "Calculated from …".
- Data versions are shown as dates and times, not as snapshot identifiers.
- Each card's explanations and caveats are folded behind one "How to read this" line; the site-wide caveat and the
  date of the data stay visible under the header.
- Larger text and more spacing throughout.
- The home map opens on influenza, the freshest series (weekly), instead of measles (monthly, about three months
  behind). Under the title it now says which period is mapped and how far the next one has filled in.

## 2026-11-12 — Updates start on time
<!-- type: pipeline -->
- GitHub was starting the hourly notice check and the six-hourly update hours late or not at all. A small external
  timer now starts them at the published times; GitHub's own schedule remains as a fallback.

## 2026-11-12 — Citing, following and comparing
<!-- type: feature -->
- Cite: every chart, map, headline figure, event and map country now opens a panel with a ready-to-paste sentence,
  the original source, the date of the data, how the number was made, and a link pinned to that exact version.
- Feeds: disease, country and outbreak pages link to their feed of official notices; feed readers can find the
  all-notices feed from any page. Feed entries name the countries a notice covers.
- What changed between two dates: readable dates, a one-day default, a link that keeps the chosen dates, and a new
  table of outbreak events that are new or whose status, stated counts, notices or countries changed.
- Outbreak list: a timeline strip showing each event from its first official notice to its latest.
- Reporting: how up to date and how complete each country's reporting is now appears in the disease table and in
  the map's country panel, not only on country pages.
- Keyboard and screen readers: the map is one tab stop; arrow keys move between countries, a letter jumps to a
  country by name, Enter opens it, and the current country is announced. Scrollable tables can be reached by
  keyboard. An automated accessibility audit of twelve pages reports no remaining issues.
- Dengue regions: 22 more source names are drawn after review; names that cannot be drawn on these boundaries are
  recorded with the reason in `config/admin1_aliases.yaml`.

## 2026-11-12 — Correctness and credibility pass
<!-- type: correction -->
- Influenza percent positive could exceed 100% where detections and samples came from different surveillance
  systems. It is now computed only within systems that report both, and shown as not computable otherwise.
- Weeks with samples tested and no influenza found were stored as missing; they are now zeros.
- Influenza flags need at least 100 samples and must clear the threshold after allowing for sampling uncertainty.
- Recent periods with fewer countries reporting than usual are now marked incomplete.
- A single notice naming hundreds of countries no longer creates a world-sized event.
- Polio: the headline now uses the series that includes both wild and vaccine-derived cases, with the split shown.
- Maps use one fixed colour scale per measure; partial windows are scaled and show how many weeks were reported.
- Machine-drafted Spanish, French and German are no longer offered in the language menu until reviewed.
- New: source status page, fuller method parameters, links in the reporter's guide.

## 2026-11-11 — More frequent updates
<!-- type: feature -->
- The site now checks the official notice feeds every hour and runs a full update as soon as a new notice is listed.
- The full update runs every six hours instead of once a day. A run that finds nothing new publishes nothing.

## 2026-11-11 — Outbreak Spread Explorer
<!-- type: feature -->
- New tool: step through one outbreak notice by notice. Countries appear on the date of the first official notice
  naming them, with each country's reporting record beside it. It is a map of reporting: no routes are drawn or
  inferred, wording about importation or onset is quoted from the notice, and nothing is projected forward.
- Adjacent countries are marked as adjacent only; regions named in a notice are rings, towns are dots only when a
  notice names them. Routine series for the affected countries sit side by side on shared axes.
- Exports: GeoJSON, CSV with provenance, and a link pinned to the snapshot and notice date.
- Context links: Pathoplexus sequence pages and US CDC wastewater datasets (United States only).

## 2026-11-10 — Maps, regions, search, ECDC notices
<!-- type: feature -->
- Map: equal-area view, small multiples (per period or per disease), globe projection, region presets, a basemap
  with place labels in the page language, and separate patterns for "not yet reported" and "no report".
- Event notices on the overview map; points sized by recency, with a ring showing how precisely a notice
  locates the event.
- Dengue by first-level region for 30 countries (annual counts; names matched to boundaries exactly or not at all).
- Site search for diseases, countries, disease-in-country, events and pages, matched in the browser.
- ECDC epidemiological updates added as an event source.
- Faster first load: lighter world boundaries and two small summary files for the home page.

## 2026-11-10 — First build
Time series for influenza, COVID-19, mpox, measles, cholera, dengue and polio; event notices from WHO Disease Outbreak
News and US CDC travel health notices; source registry and record-level provenance; revision history; reporting-lag
marking; automated signal flags; exports, embeds and pinned views; analysis workbench; educational simulation sandbox;
English with machine-drafted Spanish, French and German.
