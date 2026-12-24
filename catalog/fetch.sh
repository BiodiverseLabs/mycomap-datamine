#!/bin/bash
# Download every input for build.py into RAW (default ./raw). About 15 GB; no account needed.
# Finished pieces are skipped, so it can be re-run after an interruption.
# SKIP_NCBI=1 leaves out NCBI's bulk files, which update.py fetches and reduces by itself.
set -euo pipefail
RAW=${1:-raw}
mkdir -p "$RAW"/{ncbi,geo} "$RAW"/ena/{amplicon,studies}
BUCKET=https://sra-pub-metadata-us-east-1.s3.amazonaws.com
export ENA=https://www.ebi.ac.uk/ena/portal/api/search RAW BUCKET

[ -n "${SKIP_NCBI:-}" ] || curl -sSf "$BUCKET/?list-type=2&prefix=sra/metadata/&max-keys=1000" | grep -o '<Key>[^<]*' | sed 's/<Key>//' |
  xargs -P 8 -I{} sh -c '[ -s "$RAW/ncbi/$(basename "$1")" ] ||
    { curl -sSf --retry 5 -o "$RAW/ncbi/.part.$(basename "$1")" "$BUCKET/$1" &&
      mv "$RAW/ncbi/.part.$(basename "$1")" "$RAW/ncbi/$(basename "$1")"; }' _ {}

# ena FILE RESULT QUERY FIELDS
# ENA sometimes sends only part of an answer without an error, so the rows are compared with its own count.
ena() {
  [ -s "$1" ] && return 0
  local try count
  for try in 1 2 3 4 5 6; do
    count=$(curl -sSf -m 300 "${ENA%search}count" -d "result=$2" --data-urlencode "query=$3" | tail -1) || count=
    if [[ $count =~ ^[0-9]+$ ]] && curl -sSf -m 1500 --compressed "$ENA" -d "result=$2" --data-urlencode "query=$3" -d "fields=$4" \
        -d format=tsv -d limit=0 -o "$1.part" && head -1 "$1.part" | grep -q accession &&
        [ $(($(wc -l < "$1.part") - 1)) -ge $((count - 10)) ]; then
      case $1 in *.gz) gzip -c "$1.part" > "$1.tmp" && mv "$1.tmp" "$1" && rm "$1.part" ;; *) mv "$1.part" "$1" ;; esac
      return 0
    fi
    sleep $((try * 20))
  done
  echo "FAILED $1" >&2
  return 1
}
runs() {
  ena "$RAW/ena/amplicon/$1.tsv.gz" read_run \
    "library_strategy=\"AMPLICON\" AND NOT tax_id=2697049 AND first_public>=$1 AND first_public<$2" \
    run_accession,study_accession,secondary_study_accession,study_title,experiment_title,library_construction_protocol,sample_title,sample_description,target_gene,taxonomic_identity_marker,project_name,country,lat,lon,read_count,fastq_bytes,fastq_ftp
}
studies() {
  ena "$RAW/ena/studies/$1.tsv.gz" study "first_public>=$1 AND first_public<$2" \
    study_accession,secondary_study_accession,study_title,study_description,center_name,first_public
}
export -f ena runs studies

# Each period runs up to the first day of the next. "Up to the last day" would leave that day out: ENA takes it as its midnight.
months() {
  echo 2007-01-01 2011-01-01
  local m=2011-01-01
  while [[ $m < $(date +%F) ]]; do
    echo "$m $(date -d "$m +1 month" +%F)"
    m=$(date -d "$m +1 month" +%F)
  done
}
halves() {
  echo 1980-01-01 2011-01-01
  local y
  for y in $(seq 2011 "$(date +%Y)"); do echo "$y-01-01 $y-07-01"; echo "$y-07-01 $((y + 1))-01-01"; done
}
# Three requests at a time, to be polite to ENA.
months | xargs -P 3 -L1 bash -c 'runs "$@"' _
halves | xargs -P 3 -L1 bash -c 'studies "$@"' _
# Names of the submitted files that hold "ITS". Some say what the labels of a run get wrong. ENA can search the run's
# alias, which often is the file name, but not the names of files sent through its own web form, whose runs are "ena...".
file_names() {
  ena "$RAW/ena/$1.all" read_run "$2" run_accession,run_alias,submitted_ftp
  { head -1 "$RAW/ena/$1.all"; tail -n +2 "$RAW/ena/$1.all" | grep -i its || true; } > "$RAW/ena/$1.tsv"
  rm "$RAW/ena/$1.all"
}
[ -s "$RAW/ena/file_names_1.tsv" ] || file_names file_names_1 'run_alias="*ITS*"'
[ -s "$RAW/ena/file_names_2.tsv" ] || file_names file_names_2 'run_alias="ena*" AND library_strategy="AMPLICON" AND NOT tax_id=2697049'
ena "$RAW/ena/fungal_taxa.tsv" read_run 'library_strategy="AMPLICON" AND tax_tree(4751)' run_accession,scientific_name

NE=https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson
[ -s "$RAW/geo/admin0.geojson" ] || curl -sSf --compressed -o "$RAW/geo/admin0.geojson" "$NE/ne_10m_admin_0_countries.geojson"
[ -s "$RAW/geo/admin1.geojson" ] || curl -sSf --compressed -o "$RAW/geo/admin1.geojson" "$NE/ne_10m_admin_1_states_provinces.geojson"
