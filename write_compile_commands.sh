#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright © 2026      GSI Helmholtzzentrum fuer Schwerionenforschung GmbH
#                       Matthias Kretz <m.kretz@gsi.de>

out="$1"
cxx="$2"
src="$3"
shift 3

archs=()
while [[ "$1" != "--" ]]; do
  archs+=("$1")
  shift
done
shift

flags=''
while (( $# > 0 )); do
  flags+=", \"$1\""
  shift
done

srcdir="${0%/*}"

echo '[' > "$out"
first=true
for a in ${archs[@]}; do
  $first || echo ','
  $first && first=false
  cat <<EOF
  { "directory": "$srcdir",
    "arguments": ["$cxx"$flags, "-march=$a", "-include", "$srcdir/obj/$a.hpp", "-S", "$src"],
    "file": "$src" }
EOF
done >> "$out"
echo ']' >> "$out"
