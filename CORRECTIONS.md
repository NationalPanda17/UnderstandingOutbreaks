# Corrections

Hand-edited log of corrected errors on the site. Each entry starts with `## YYYY-MM-DD — title`. An optional
`<!-- type: correction|mapping|pipeline -->` line sets the label shown on the public changelog page.

## 2026-12-24 — The Ebola outbreak in the DR Congo was shown as declared over
<!-- type: correction -->
From 18 December 2026 this site showed the Ebola event covering the DR Congo, Uganda, Kenya and Nigeria as "declared
over". That was wrong. The World Health Organization's notice of 18 December says that transmission in the DR Congo
continues. The same notice reports that Nigeria had declared the end of its own, imported outbreak, and the site read
that sentence as the end of the whole event. The error also removed the event from the list of active outbreaks, the
home page and the map. An event now counts as over only when notices state the end in every country it covers.

Four older events were also shown as declared over because of a sentence about an earlier outbreak: cholera in
Mozambique (2023), hepatitis E in Chad (2022), polio in Sudan (2023) and Ebola in the DR Congo (2022). They now show
"no recent update". The Ebola event of 2022 did have a declared end in July 2022, but a later notice reported a new
case. No counts were affected.

## 2026-11-25 — Archive notices from 1998 to 2021 were shown as recent outbreaks
<!-- type: correction -->
The World Health Organization re-issued its archive of older Disease Outbreak News under new dates (most of them
in February and March 2024, others in 2022). This site read that re-issue date as the date of publication, so 299 notices first
published between 1998 and 2021 appeared as notices from 2022 to 2024, and 128 outbreak pages were built from them
alone (for example a yellow fever notice of January 2000 shown as March 2024). The site now uses the date each
notice was first published, which WHO's feed also carries, and shows only notices first published since 1 January
2022. The outbreak list went from 330 to 202 events. Counts on the remaining pages are unchanged. The addresses of
the withdrawn pages now say that the page was withdrawn and link here. The error was on the site from its first
public snapshot (10 November 2026) until this correction.

## 2026-11-10 — Removed values are no longer shown again in earlier-snapshot views
<!-- type: correction -->
Before the first public snapshot, reconstructing "data as of" an earlier snapshot could bring back a value that the
source had since removed. Fixed in the pipeline and in the generated Python code before any snapshot was published.

## 2026-11-10 — Outbreak notices naming several countries are grouped into one event
<!-- type: mapping -->
A notice that named countries from two separate open events (for example a travel notice for one country and an
outbreak notice for another) left the events split. Such notices now join the events into the earlier one.
