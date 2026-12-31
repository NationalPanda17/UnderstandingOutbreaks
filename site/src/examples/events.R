read_table <- function(name) {
  read.csv(paste0(name, ".csv.gz"), colClasses="character", na.strings="")
}
events <- read_table("events")
places <- read_table("event_locations")
counts <- read_table("event_counts")
summary_rows <- events[c("event_id", "snapshot_id", "n_reports")]
stopifnot(!anyNA(summary_rows[c("event_id", "snapshot_id")]),
          !anyDuplicated(events$event_id), length(unique(events$snapshot_id)) == 1)
for (label in c("places", "measures")) {
  child <- if (label == "places") places else counts
  stopifnot(all(child$snapshot_id %in% events$snapshot_id),
            all(child$event_id %in% events$event_id))
  sizes <- table(child$event_id)
  grouped <- data.frame(event_id=as.character(names(sizes)), n=as.integer(sizes))
  stopifnot(!anyDuplicated(grouped$event_id))
  summary_rows <- merge(summary_rows, grouped, by="event_id", all.x=TRUE)
  summary_rows[[label]] <- ifelse(is.na(summary_rows$n), 0L, summary_rows$n)
  summary_rows$n <- NULL
}
print(length(unique(events$event_id)))
print(head(summary_rows))

# Supply independently checked source details. No place join.
country_measure <- function(event, report, iso3, population, start, cutoff, measure) {
  fields <- list(event_id=event, report_id=report, scope=iso3,
                 population=population, period_start=start, data_as_of=cutoff, measure=measure)
  valid <- function(x) is.character(x) && length(x)==1 && !is.na(x) && nzchar(trimws(x))
  if (!all(c(names(fields), "qualifier") %in% names(counts)) ||
      !all(vapply(fields, valid, logical(1))) || nchar(iso3)!=3) return(counts[0, ])
  ok <- counts$review_status %in% c("confirmed", "corrected", "added") &
        !is.na(counts$value) & counts$qualifier %in% c("exact", "minimum", "maximum", "approximate")
  for (field in names(fields)) ok <- ok & counts[[field]] == fields[[field]]
  rows <- counts[which(ok), ]
  if (nrow(rows)==1) rows else counts[0, ]
}
