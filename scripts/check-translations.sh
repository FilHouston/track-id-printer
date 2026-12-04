#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Warn when an English document with a German translation changed in a range
# of commits but its translation did not. The English version is
# authoritative (CONTRIBUTING.md); this only reminds, it never fails.
#
# Usage: scripts/check-translations.sh <base-ref> <head-ref>
#
# In GitHub Actions the reminder is printed as a warning annotation.

set -euo pipefail

if [[ $# -ne 2 ]]; then
    echo "usage: $0 <base-ref> <head-ref>" >&2
    exit 2
fi

# English document and its German translation.
pairs=(
    "README.md README.de.md"
    "docs/build-guide.md docs/build-guide.de.md"
)

changed="$(git diff --name-only "$1...$2")"
reminders=0

for pair in "${pairs[@]}"; do
    read -r english german <<< "${pair}"
    if grep -qxF "${english}" <<< "${changed}" && ! grep -qxF "${german}" <<< "${changed}"; then
        message="${english} changed, ${german} did not: update the translation or say in the pull request that it needs updating."
        if [[ -n ${GITHUB_ACTIONS:-} ]]; then
            echo "::warning file=${german}::${message}"
        else
            echo "warning: ${message}"
        fi
        reminders=$((reminders + 1))
    fi
done

echo "translations: ${reminders} reminder(s)"
