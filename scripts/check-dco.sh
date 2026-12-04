#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Verify that every non-merge commit in a range carries a Developer Certificate
# of Origin sign-off that matches the commit author.
#
# Usage: scripts/check-dco.sh <base-ref> <head-ref>

set -euo pipefail

if [[ $# -ne 2 ]]; then
    echo "usage: $0 <base-ref> <head-ref>" >&2
    exit 2
fi

base="$1"
head="$2"
failed=0
checked=0

while read -r sha; do
    [[ -z "$sha" ]] && continue
    author_name="$(git show -s --format='%an' "$sha")"
    author_email="$(git show -s --format='%ae' "$sha")"
    subject="$(git show -s --format='%s' "$sha")"

    # Automated dependency updates cannot sign off.
    if [[ "$author_email" == *"dependabot[bot]@users.noreply.github.com" ]]; then
        echo "skip  ${sha:0:12} (dependabot) $subject"
        continue
    fi

    checked=$((checked + 1))
    expected="Signed-off-by: ${author_name} <${author_email}>"
    if git show -s --format='%(trailers:key=Signed-off-by)' "$sha" | grep -qxF "$expected"; then
        echo "ok    ${sha:0:12} $subject"
    else
        echo "FAIL  ${sha:0:12} $subject"
        echo "      expected trailer: $expected"
        failed=1
    fi
done < <(git rev-list --no-merges "${base}..${head}")

if [[ $failed -ne 0 ]]; then
    echo
    echo "Some commits are not signed off. See CONTRIBUTING.md, section"
    echo "\"Developer Certificate of Origin\"."
    exit 1
fi

echo "DCO check passed (${checked} commit(s) checked)."
