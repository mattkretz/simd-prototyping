#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright © 2025–2026 GSI Helmholtzzentrum fuer Schwerionenforschung GmbH
#                       Matthias Kretz <m.kretz@gsi.de>
#
# Usage run_test.sh <sim> <output check/ file>

set -u

sim="$1"
out_file="$2"
exec_file="${out_file#check/}.exe"

mkdir -p "${out_file%/*}"
rm -f "${out_file}.failed"

$sim "${exec_file}" > "${out_file}" 2>&1 && {
    touch -r "${exec_file}" "${out_file}"
} || {
    cat "${out_file}"
    mv "${out_file}" "${out_file}.failed"
    exit 1
}
