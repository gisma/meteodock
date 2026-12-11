# Adapted from Burgwaldhydro analysis/data_acquisition/precipitation.
dwd_root <- "https://opendata.dwd.de"
dwd_user_agent <- Sys.getenv("METEODOCK_USER_AGENT", Sys.getenv("ICOND2ARCH_USER_AGENT", "meteodock/0.1"))

index_links <- function(base) {
  page <- rawToChar(curl::curl_fetch_memory(base, handle = curl::new_handle(
    failonerror = TRUE, connecttimeout = 15, timeout = 90, useragent = dwd_user_agent
  ))$content)
  links <- regmatches(page, gregexpr('href="[^"]+"', page))[[1]]
  unique(substring(links, 7L, nchar(links) - 1L))
}

download_files <- function(urls, paths, refresh = rep(FALSE, length(urls)), batch_size = 24L) {
  needed <- refresh | !file.exists(paths) | file.size(paths) == 0
  if (!any(needed)) return(invisible(rep(TRUE, length(paths))))
  for (directory in unique(dirname(paths[needed]))) {
    dir.create(directory, recursive = TRUE, showWarnings = FALSE)
  }
  pending <- which(needed)
  temporary <- paste0(paths[pending], ".partial")
  on.exit(unlink(temporary))
  batches <- split(seq_along(pending), ceiling(seq_along(pending) / batch_size))
  for (batch in batches) {
    target <- pending[batch]
    scratch <- temporary[batch]
    outcome <- curl::multi_download(urls[target], scratch, progress = FALSE, resume = FALSE,
                                    timeout = 180, connecttimeout = 15, failonerror = TRUE,
                                    useragent = dwd_user_agent)
    complete <- outcome$success & file.exists(scratch) & file.size(scratch) > 0
    complete[is.na(complete)] <- FALSE
    complete[complete] <- file.rename(scratch[complete], paths[target][complete])
    if (any(!complete)) {
      detail <- unique(outcome$error[!complete & !is.na(outcome$error)])
      warning("Could not retrieve ", sum(!complete), " of ", length(batch), " files. ",
              paste(head(detail, 2L), collapse = "; "))
    }
  }
  available <- file.exists(paths) & file.size(paths) > 0
  available[is.na(available)] <- FALSE
  invisible(available)
}
station_metadata <- function(path, bbox, start, end) {
  metadata <- utils::read.fwf(
    path, widths = c(6, 9, 9, 15, 12, 10, 41, 41, 4), skip = 2,
    col.names = c("id", "active_from", "active_to", "elevation_m",
                  "latitude", "longitude", "station", "state", "operator"),
    strip.white = TRUE, fileEncoding = "Latin1", comment.char = ""
  )
  metadata <- subset(metadata, is.finite(longitude) & is.finite(latitude))
  metadata$active_from <- as.Date(as.character(metadata$active_from), format = "%Y%m%d")
  metadata$active_to <- as.Date(as.character(metadata$active_to), format = "%Y%m%d")
  metadata <- subset(metadata, !is.na(id) & active_from < end & active_to >= start)
  metadata$station_id <- sprintf("%05d", metadata$id)
  points <- sf::st_as_sf(metadata, coords = c("longitude", "latitude"), crs = 4326, remove = FALSE)
  area <- sf::st_as_sfc(sf::st_bbox(bbox, crs = sf::st_crs(4326)))
  search_area <- sf::st_buffer(sf::st_transform(area, 25832), 50000)
  inside <- lengths(sf::st_intersects(sf::st_transform(points, 25832), search_area)) > 0L
  sf::st_drop_geometry(points[inside, setdiff(names(points), "id")])
}

station_archives <- function(base, links, ids, start, end, type) {
  pattern <- switch(type,
    historical = "^5minutenwerte_nieder_([0-9]{5})_([0-9]{8})_([0-9]{8})_hist[.]zip$",
    recent = "^5minutenwerte_nieder_([0-9]{5})_akt[.]zip$",
    now = "^5minutenwerte_nieder_([0-9]{5})_now[.]zip$"
  )
  files <- links[grepl(pattern, links)]
  stations <- sub(pattern, "\\1", files)
  selected <- stations %in% ids
  if (type == "historical") {
    begins <- as.Date(sub(pattern, "\\2", files), format = "%Y%m%d")
    ends <- as.Date(sub(pattern, "\\3", files), format = "%Y%m%d")
    selected <- selected & begins < end & ends >= start
  }
  data.frame(file = files[selected], station_id = stations[selected],
             type = rep(type, sum(selected)),
             url = paste0(base, files[selected], recycle0 = TRUE))
}

read_station_archive <- function(path, start, end) {
  members <- utils::unzip(path, list = TRUE)$Name
  product <- members[grepl("^produkt_.*[.]txt$", basename(members))]
  if (length(product) != 1L) stop("Expected one product table in ", basename(path))
  temporary <- tempfile()
  dir.create(temporary)
  on.exit(unlink(temporary, recursive = TRUE))
  table <- utils::unzip(path, files = product, exdir = temporary, junkpaths = TRUE)
  rows <- data.table::fread(table, sep = ";", strip.white = TRUE,
                            select = c("STATIONS_ID", "MESS_DATUM", "RS_05", "QN_5min"))
  interval_end <- as.POSIXct(strptime(as.character(rows$MESS_DATUM), "%Y%m%d%H%M", tz = "UTC"))
  interval_start <- interval_end - 300
  keep <- !is.na(interval_end) & interval_start >= start & interval_end <= end
  values <- rows$RS_05[keep]
  values[values < 0] <- NA_real_
  data.table::data.table(station_id = sprintf("%05d", rows$STATIONS_ID[keep]),
                         interval_start = interval_start[keep], interval_end = interval_end[keep],
                         precipitation_mm = values, quality_flag = rows$QN_5min[keep])
}

merge_station_rows <- function(rows) {
  rows[, missing := is.na(precipitation_mm)]
  rows[, priority := match(type, c("historical", "recent", "now"))]
  data.table::setorder(rows, station_id, interval_end, missing, priority)
  rows <- unique(rows, by = c("station_id", "interval_end"))
  rows[, c("missing", "priority") := NULL]
  rows
}

retrieve_stations <- function(data_dir, bbox, start, end, output, cached = FALSE) {
  base <- paste0(dwd_root, "/climate_environment/CDC/observations_germany/climate/5_minutes/precipitation/")
  raw <- file.path(data_dir, "raw", "dwd", "stations_5min")
  metadata_path <- file.path(raw, "5min_rr_Beschreibung_Stationen.txt")
  if (!cached) download_files(paste0(base, "historical/", basename(metadata_path)), metadata_path, TRUE)
  stations <- station_metadata(metadata_path, bbox, start, end)
  ids <- unique(stations$station_id)
  if (!length(ids)) stop("No stations in the acquisition area")
  historical <- paste0(base, "historical/")
  years <- paste0(seq(as.integer(format(start, "%Y")), as.integer(format(end - 1, "%Y"))), "/")
  lists <- if (cached) character() else intersect(years, index_links(historical))
  recent <- paste0(base, "recent/")
  catalogs <- if (cached) lapply(c("historical", "recent", "now"), function(type) {
    station_archives(paste0(base, type, "/"), list.files(file.path(raw, type)), ids, start, end, type)
  }) else c(lapply(lists, function(year) {
    url <- paste0(historical, year)
    station_archives(url, index_links(url), ids, start, end, "historical")
  }), list(station_archives(recent, index_links(recent), ids, start, end, "recent")))
  if (!cached && end >= Sys.Date()) {
    now <- paste0(base, "now/")
    catalogs <- c(catalogs, list(station_archives(now, index_links(now), ids, start, end, "now")))
  }
  catalog <- do.call(rbind, catalogs)
  if (cached) catalog$url[catalog$type == "historical"] <- NA_character_
  catalog$path <- file.path(raw, catalog$type, catalog$file)
  catalog$downloaded <- if (cached) file.exists(catalog$path) else
    download_files(catalog$url, catalog$path, catalog$type != "historical")
  ready <- which(catalog$downloaded)
  if (!length(ready)) stop("No station archives available")
  start_utc <- as.POSIXct(start, tz = "UTC")
  end_utc <- as.POSIXct(end, tz = "UTC")
  records <- data.table::rbindlist(lapply(ready, function(i) {
    rows <- read_station_archive(catalog$path[i], start_utc, end_utc)
    rows[, `:=`(type = catalog$type[i], source_file = catalog$file[i])]
    rows
  }))
  unique_rows <- merge_station_rows(records)
  if (!nrow(unique_rows)) stop("No observations in the requested period")
  dir.create(output, recursive = TRUE, showWarnings = FALSE)
  data.table::fwrite(unique_rows, file.path(output, "precipitation.csv.gz"), compress = "gzip")
  data.table::fwrite(stations, file.path(output, "stations.csv"))
  data.table::fwrite(catalog, file.path(output, "sources.csv"))
  expected <- as.integer(end - start) * 288L
  coverage <- unique_rows[, .(records = .N, valid_values = sum(!is.na(precipitation_mm)),
                              first_interval = min(interval_start), last_interval = max(interval_end)),
                          by = station_id]
  coverage[, expected_intervals := expected]
  data.table::fwrite(coverage, file.path(output, "coverage.csv"))
  message(nrow(unique_rows), " station observations from ", nrow(coverage), " stations; ",
          nrow(records) - nrow(unique_rows), " overlapping records removed")
}

args <- commandArgs(trailingOnly = TRUE)
stopifnot(length(args) == 6L)
Sys.setenv(TZ = "UTC")
bounds <- setNames(as.numeric(strsplit(args[5], ",", fixed = TRUE)[[1]]), c("xmin", "ymin", "xmax", "ymax"))
retrieve_stations(args[1], bounds, as.Date(args[2]), as.Date(args[3]), args[4], args[6] == "cached")
