#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright © 2025–2026 GSI Helmholtzzentrum fuer Schwerionenforschung GmbH
#                       Matthias Kretz <m.kretz@gsi.de>
#
# Usage: ./compile.sh <compiler> <compiler-args...>

set -u

compiler="$1"
shift 1

diag_transform=$(cat <<'EOF'
sed -e 's/std::simd::_ArchFlags{[^{}]*}/_ArchFlags/g' \
      -e 's/std::simd::_OptFlags{[^{}]*}/_OptFlags/g' \
      -e 's/std::simd::_TargetTraits{[^{}]*}/_TargetTraits/g' \
      -e 's/\<std::simd::/simd::/g'
EOF
)

{ { "$compiler" "$@" 2>&1; echo $? >&2; } | eval "$diag_transform"; } 3>&2 2>&1 1>&3 | { read -r s; exit "$s"; }
