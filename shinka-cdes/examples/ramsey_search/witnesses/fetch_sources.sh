#!/bin/sh
# Download the witness sources that build_witnesses.py reads.  Usage: sh fetch_sources.sh DOWNLOAD_DIR
set -e
D=${1:?usage: fetch_sources.sh DOWNLOAD_DIR}
mkdir -p "$D/leaps" "$D/allen/graphs" "$D/tears" "$D/gr" "$D/mckay"
GH=https://raw.githubusercontent.com
tree() { curl -s "https://api.github.com/repos/$1/git/trees/HEAD?recursive=1"; }

# Leaps in Bounds certificates
tree daniel-munro/leaps-in-bounds | python3 -c '
import sys, json, re
for x in json.load(sys.stdin)["tree"]:
    if re.match(r"certificates/ramsey/ramsey-\d+-\d+-lower-\d+\.(g6|yml)$", x["path"]): print(x["path"])' |
  xargs -P 8 -I{} sh -c "curl -s -o \"$D/leaps/\$(basename {})\" $GH/daniel-munro/leaps-in-bounds/main/{}"

# jamesal1/ramsey_records: records.json and the classical-cell graphs
curl -s -o "$D/allen/records.json" $GH/jamesal1/ramsey_records/main/records.json
python3 -c '
import json, re, sys
for e in json.load(open(sys.argv[1])):
    if re.match(r"R\(K\d+, ?K\d+\)$", e["cell"]): print(e["files"]["graph6"]["path"])' "$D/allen/records.json" |
  sort -u | xargs -P 8 -I{} curl -s -o "$D/allen/{}" $GH/jamesal1/ramsey_records/main/{}

# tearsofphoenix/ramsey-lower-bounds witnesses
for f in R4_17_n200 R4_21_n266 R10_12_n858 R10_22_n2492 R21_10_n2468; do
  curl -s -o "$D/tears/$f.g6" $GH/tearsofphoenix/ramsey-lower-bounds/HEAD/witnesses/$f.g6
done

# google-research AlphaEvolve graphs
B=$GH/google-research/google-research/master/ramsey_number_bounds/improved_bounds
curl -s "https://api.github.com/repos/google-research/google-research/contents/ramsey_number_bounds/improved_bounds" |
  python3 -c 'import sys, json; [print(x["name"]) for x in json.load(sys.stdin) if x["name"].endswith(".txt")]' |
  while IFS= read -r f; do
    curl -s -o "$D/gr/$f" "$B/$(python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1]))' "$f")"
  done

# McKay's data page
for f in r46_35some.g6 r55_42some.g6 r39_35.g6; do
  curl -s -o "$D/mckay/$f" https://users.cecs.anu.edu.au/~bdm/data/$f
done
echo "downloaded into $D"
