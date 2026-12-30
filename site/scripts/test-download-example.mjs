// Run locally with node scripts/test-download-example.mjs /path/to/bulk/events
import { WebR } from 'webr';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
const r = new WebR();
await r.init();
try {
  for (const name of ['events', 'event_locations', 'event_counts']) {
    const file = name + '.csv.gz';
    await r.FS.writeFile(file, readFileSync(join(process.argv[2], file)));
  }
  await r.evalRVoid(readFileSync(new URL('../src/examples/events.R', import.meta.url), 'utf8'));
  console.log(await r.evalRNumber('nrow(summary_rows)'));
  await r.evalRVoid(`
    stopifnot(nrow(summary_rows)==nrow(events), !anyDuplicated(summary_rows$event_id))
    counts <- data.frame(event_id="a", report_id="b", measure="cases", qualifier="exact",
                         scope="COD", population="group", period_start="2026-11-01", data_as_of="2026-12-15",
                         review_status="confirmed", value="0")
    select <- function(country) country_measure("a","b",country,"group","2026-11-01","2026-12-15","cases")
    stopifnot(nrow(select("UGA"))==0, identical(select("COD")$value,"0"))
    counts$scope <- NA_character_
    stopifnot(nrow(select("COD"))==0)
  `);
} finally {
  r.close();
}
