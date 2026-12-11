# Bounding rectangle of Hessen, Niedersachsen and Nordrhein-Westfalen from GADM 4.1
# (level 1). Prints the [area] block for config.toml.
# Usage: Rscript scripts/box_from_gadm.R /path/to/gadm41_DEU_1_pk.rds
args <- commandArgs(trailingOnly = TRUE)
stopifnot(length(args) == 1)
v <- terra::unwrap(readRDS(args[1]))
states <- c("Hessen", "Niedersachsen", "Nordrhein-Westfalen")
sel <- v[v$NAME_1 %in% states, ]
if (nrow(sel) != length(states)) {
  stop("not all states found; NAME_1 values: ", paste(sort(unique(v$NAME_1)), collapse = ", "))
}
e <- as.vector(terra::ext(sel))
cat(sprintf("west = %.4f\neast = %.4f\nsouth = %.4f\nnorth = %.4f\n",
            floor(e["xmin"] * 1e4) / 1e4, ceiling(e["xmax"] * 1e4) / 1e4,
            floor(e["ymin"] * 1e4) / 1e4, ceiling(e["ymax"] * 1e4) / 1e4))
cat(sprintf('provenance = "GADM 4.1 level 1 (%s), %s, extent of %s"\n',
            basename(args[1]), format(Sys.Date()), paste(states, collapse = ", ")))
