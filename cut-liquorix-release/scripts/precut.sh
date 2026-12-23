#!/bin/bash

# List the reasons not to cut the next Liquorix release yet.  Reads both repositories and fetches, nothing else.
# Each finding starts with "!! "; the exit status is 0 only without findings.
#
#     precut.sh [X.Y/main]     (default: the newest X.Y/main on origin)
#
# $ZEN_KERNEL_DIR and $LIQUORIX_PACKAGE_DIR name the checkouts.  For tests, $MAIN_REF replaces origin/X.Y/main
# (and skips the fetch) and $LAST_TAG names the last release.

set -euo pipefail

declare ZEN=${ZEN_KERNEL_DIR:-~/src/zen/zen-kernel} PKG=${LIQUORIX_PACKAGE_DIR:-~/src/zen/liquorix-package}
# shellcheck source=/dev/null
source "$PKG/scripts/lib.sh"

zk() { git -C "$ZEN" "$@"; }
declare -i findings=0
finding() { echo "!! $*"; findings+=1; }
section() { printf '\n== %s\n' "$*"; }

declare main series
main=$(cd "$ZEN" && zk_main_branch "${1:-}")
series=${main%/main}
if [[ -z "${MAIN_REF:-}" ]]; then
    zk fetch -q -j30 origin "+refs/heads/$series/*:refs/remotes/origin/$series/*" "refs/tags/v$series.*:refs/tags/v$series.*" \
        || finding "fetching zen-kernel failed (a tag moved on origin?)"
    git -C "$PKG" fetch -q -j30 origin || finding "fetching liquorix-package failed"
fi
declare ref=${MAIN_REF:-origin/$main}

section "Versions"
declare version
version=$(zk show "$ref:Makefile" | awk -F' = ' '
    $1 == "VERSION" { v = $2 } $1 == "PATCHLEVEL" { p = $2 } $1 == "SUBLEVEL" { s = $2 }
    END { print v "." p "." s }')
declare version_kernel version_pkgrev version_tag
eval "$("$PKG/scripts/version" env)"
declare -i pkgrev=1
[[ "$version_kernel" != "$series" ]] || pkgrev=$(( version_pkgrev + 1 ))
declare next_pkg="$series-$pkgrev"

declare remote_tags newest last pending=''
remote_tags=$(zk ls-remote --tags origin "refs/tags/v$series.*")
newest=${LAST_TAG:-$(grep -Po "refs/tags/\Kv${series//./\\.}\.\d+-lqx\d+$" <<< "$remote_tags" | sort -V | tail -n1 || true)}
[[ -n "$newest" ]] || { log_error "No v$series lqx tag on origin: cut the first one of a series by hand"; exit 1; }
last=$newest
# A tag on origin that is newer than the packaged one is not a release yet
if [[ -z "${LAST_TAG:-}" && "$version_kernel" == "$series" && "$newest" != "$version_tag" ]] \
    && [[ $(printf '%s\n' "$newest" "$version_tag" | sort -V | tail -n1) == "$newest" ]]; then
    pending=$newest last=$version_tag
fi
declare last_version=${last#v}
last_version=${last_version%-lqx*}

declare cut="v$version-lqx1"
[[ "$newest" != "v$version-lqx"* ]] || cut="v$version-lqx$(( ${newest##*-lqx} + 1 ))"
echo "main $(zk rev-parse --short "$ref") is $version, last release $last"
if [[ -n "$pending" ]]; then
    echo "$pending is on origin but not packaged yet"
    ! zk merge-base --is-ancestor "$ref" "$pending" || cut=$pending
fi
echo "zen tag: $cut, packaging tag: $next_pkg"
[[ "$cut" == "$pending" ]] || ! zk merge-base --is-ancestor "$ref" "$last" || finding "nothing new on main since $last"
# Local tags that origin does not have, or has differently, mislead zk-cut-release.sh
while read -r object name; do
    grep -qF "$object"$'\t'"$name" <<< "$remote_tags" || finding "leftover local tag ${name#refs/tags/}, not on origin"
done < <(zk for-each-ref --format='%(objectname) %(refname)' "refs/tags/v$series.*-lqx*")

section "New commits since $last"
zk log --no-merges --invert-grep --grep='^Cut v' --format='   - %s' "$last..$ref" "^v${version%.0}" | grep . \
    || echo "none besides the stable release"

section "Unmerged branches"
declare -i last_time count
last_time=$(zk log -1 --format=%ct "$last^{commit}")
while read -r time object name; do
    count=$(zk rev-list --count --no-merges "$ref..$object")
    if (( count == 0 )); then continue; fi
    if (( time > last_time )); then
        finding "$name has $count commit(s) outside main"
    else
        echo "$name: $count commit(s), older than the last release"
    fi
done < <(zk for-each-ref --format='%(committerdate:unix) %(objectname) %(refname:short)' \
    "refs/heads/$series/" "refs/remotes/origin/$series/" | grep -vE "[ /]$main\$" | sort -k2,2 -u)
[[ $(zk rev-parse "refs/heads/$main") == $(zk rev-parse "refs/remotes/origin/$main") ]] \
    || finding "local $main differs from origin/$main"

section "Unported scheduler commits"
declare -a own=('kernel/sched/alt_*' kernel/sched/pds.h kernel/sched/bmq.h)
declare synced commit hash symbol match found
synced=$(zk log --format=%s "v$series..$ref")
while [[ "$last_version" != "$version" ]] && read -r commit; do
    hash=$(zk log -1 --format=%B "$commit" | grep -Po '^(commit |\[ Upstream commit )\K[0-9a-f]{40}' | head -n1) || true
    [[ -z "$hash" ]] || ! grep -qF "[Sync] ${hash:0:12}" <<< "$synced" || continue
    found=''
    # Functions named by a hunk header or by a changed line that starts a definition
    while read -r symbol; do
        match=$(zk grep -nP "^(#define\s+|([A-Za-z_][\w\s*]*[\s*])?)$symbol\s*\((?!.*;\s*$)" "$ref" -- "${own[@]}" \
            | head -n1 | cut -d: -f2,3) || true
        [[ -z "$match" ]] || found+=" $symbol ($match)"
    done < <(zk show --format= "$commit" -- kernel/sched \
        | sed -nE 's/^(@@ [^@]*@@ |[-+])([A-Za-z_#].*)/\2/p' | grep -Po '^[^(=]*?\K\b\w+(?=\()' | sort -u)
    if [[ -n "$found" ]]; then
        finding "$(zk log -1 --format='%h %s' "$commit"):$found"
    else
        echo "$(zk log -1 --format='%h %s' "$commit"): no copy in alt_*"
    fi
done < <(zk log --no-merges --format=%h "v${last_version%.0}..v${version%.0}" -- kernel/sched "${own[@]/#/:(exclude)}")

section "Files to build"
{
    zk log --no-merges --format= --name-only "$last..$ref" "^v${version%.0}" -- "${own[@]}"
    for commit in $(zk rev-list --merges --first-parent "$last..$ref"); do
        zk show --remerge-diff --format= "$commit" | sed -n 's/^remerge CONFLICT.*Merge conflict in //p'
    done
} | sort -u | grep -vxE 'Makefile|' || echo "none"

section "Packaging repository"
[[ $(git -C "$PKG" branch --show-current) == "$series/master" ]] || finding "not on $series/master"
[[ -z $(git -C "$PKG" status --porcelain --untracked-files=no) ]] || finding "uncommitted changes"
[[ $(git -C "$PKG" rev-parse HEAD) == $(git -C "$PKG" rev-parse "origin/$series/master") ]] \
    || finding "HEAD differs from origin/$series/master"
if git -C "$PKG" rev-parse -q --verify "refs/tags/$next_pkg" > /dev/null \
    || [[ -n $(git -C "$PKG" ls-remote --tags origin "refs/tags/$next_pkg") ]]; then
    finding "tag $next_pkg already exists"
fi

echo
if (( findings )); then
    echo "STOP: $findings finding(s)"
    exit 1
fi
echo "READY $cut / $next_pkg"
