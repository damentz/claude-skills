#!/bin/bash

# Check that a Liquorix release is out: wait for the Jenkins builds that the packaging tag started, then read the
# version that each public package repository carries.  Only reads.
#
#     verify-release.sh [--no-wait] X.Y-R     (--no-wait: print the builds' current state once, don't wait)
#
# The packaging checkout ($LIQUORIX_PACKAGE_DIR, default ~/src/zen/liquorix-package) must hold the tag.  The
# Jenkins URL and credentials come from ~/.shell_secrets.  Exits 0 only when it ends with "VERIFIED X.Y-R".

set -euo pipefail

declare -i wait=1 n=10
[[ "${1:-}" != "--no-wait" ]] || { wait=0; shift; }
declare tag=${1:-} pkg=${LIQUORIX_PACKAGE_DIR:-$HOME/src/zen/liquorix-package}
[[ "$tag" =~ ^[0-9]+\.[0-9]+-[0-9]+$ ]] || { echo "usage: verify-release.sh [--no-wait] X.Y-R" >&2; exit 2; }

declare series=${tag%-*} abiname tagged releases
abiname=$(git -C "$pkg" show "$tag:linux-liquorix/debian/config/defines" | grep -Po '^abiname:\s*\K\S+')
declare upstream="$series.${abiname%-*}" lqx="$series.${abiname%-*}.lqx${abiname#*-}"
# Builds older than the tag belong to an earlier tag of the same name that was deleted and cut again
tagged=$(git -C "$pkg" for-each-ref --format='%(creatordate:unix)' "refs/tags/$tag")
# The suites: Debian and Ubuntu as the tag's packaging lists them, Fedora as it lists them today
releases=$(git -C "$pkg" show "$tag:scripts/debian/env.sh" | grep -E '^releases_(debian|ubuntu)=')
declare -a releases_debian=() releases_ubuntu=() fedora=() failed=()
eval "$releases"
releases=$(make -s -C "$pkg" fedora-releases)
mapfile -t fedora <<< "$releases"

set +u
# shellcheck source=/dev/null
source ~/.shell_secrets > /dev/null 2>&1; set -u
declare host=${JENKINS_URL#*://}
host=${host%%[:/]*}

# Usage: build JOB.  Prints "number result duration_ms" of the newest build for this tag, nothing if there is none.
# The webhook's cause names the tag; a manual rerun is known by the version in its display name.
build() {
    curl -fsSg -A curl --max-time 30 --netrc-file <(printf 'machine %s login %s password %s\n' \
        "$host" "$JENKINS_USERNAME" "$JENKINS_API_KEY") "${JENKINS_URL%/}/job/$1/api/json?tree=\
builds[number,result,building,duration,timestamp,displayName,actions[causes[shortDescription],parameters[name,value]]]{0,20}" |
        jq -r --arg cause "Tag refs/tags/$tag pushed" --arg name " v($tag|$lqx)[.-]" --argjson since "$tagged" '
            first(.builds[] | select(.timestamp >= $since * 1000
                and ([.actions[].parameters[]? | select(.name == "SKIP_PUBLISH" and .value)] == [])
                and (any(.actions[].causes[]?; .shortDescription == $cause) or (.displayName | test($name)))))
            | "\(.number) \(if .building then "RUNNING" else .result // "RUNNING" end) \(.duration)"'
}

declare -a jobs=(BuildArchlinux BuildDebianUbuntu BuildFedora) left
declare job line number result ms
declare -i deadline=$(( SECONDS + 9000 )) last
while (( ${#jobs[@]} )); do
    left=()
    last=$(( !wait || SECONDS >= deadline ))
    for job in "${jobs[@]}"; do
        line=$(build "$job") || line='- unreachable 0'
        read -r number result ms <<< "${line:-- waiting 0}"
        if [[ "$result" =~ ^(RUNNING|waiting|unreachable)$ ]] && (( !last )); then
            left+=("$job")
            continue
        fi
        echo "$job #$number $result $(( ms / 60000 ))m$(( ms / 1000 % 60 ))s"
        [[ "$result" == SUCCESS ]] || failed+=("$job $result")
    done
    jobs=("${left[@]}")
    (( ${#jobs[@]} == 0 )) || sleep 60
done

get() { curl -fsSL -A curl --retry 2 --max-time 60 "$1"; }
# Each of these prints the versions that one repository carries
apt_versions() {  # DISTRO SUITE; several series live side by side, so only this one counts
    get "https://liquorix.net/$1/dists/$2/main/binary-amd64/Packages" |
        awk '/^Package: / { p = $2 } /^Version: / && p ~ /^linux-image-/ { print $2 }' |
        sed -E 's/(\.[0-9]+|ubuntu[0-9]+)~.*//' | grep "^${series//./\\.}-"
}
fedora_versions() {  # RELEASE
    local url="https://liquorix.net/fedora/$1/x86_64" primary
    primary=$(get "$url/repodata/repomd.xml" | grep -Po 'href="\K[^"]*-primary\.xml\.zst')
    get "$url/$primary" | zstd -dc |
        sed -n '/<name>kernel-liquorix<\/name>/,/<version /s/.*<version .*ver="\([^"]*\)".*/\1/p'
}
arch_versions() {
    get https://liquorix.net/archlinux/liquorix/x86_64/liquorix.db | zstd -dc | tar -tf - |
        sed -n 's,^linux-lqx-\([0-9][^/]*\)/$,\1,p'
}
aur_versions() { get 'https://aur.archlinux.org/rpc/v5/info?arg%5B%5D=linux-lqx' | jq -r '.results[].Version'; }

# Usage: check LABEL WANT COMMAND...  One line: the newest version found, and whether it is the wanted one
check() {
    local label=$1 want=$2 found status=MISSING
    shift 2
    found=$("$@" 2> /dev/null | sort -V | tail -n1) || found=''
    if [[ "$found" == "$want" || "$found" == "$want"-* ]]; then
        status=ok
    elif [[ -n "$found" && $(printf '%s\n' "$want" "$found" | sort -V | tail -n1) == "$found" ]]; then
        status="MISSING (newer version found, wanted $want)"
    fi
    printf '%-18s %-18s %s\n' "$label" "${found:-none}" "$status"
}

# Usage: spawn LABEL WANT COMMAND...  Runs check in the background, the files keep the lines in order
declare tmp suite
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
spawn() { n+=1; check "$@" > "$tmp/$n" & }
for suite in "${releases_debian[@]}"; do spawn "debian $suite" "$tag" apt_versions debian "$suite"; done
for suite in "${releases_ubuntu[@]}"; do spawn "ubuntu $suite" "$tag" apt_versions ubuntu "$suite"; done
for suite in "${fedora[@]}"; do spawn "fedora $suite" "$lqx" fedora_versions "$suite"; done
spawn "arch linux-lqx" "$lqx" arch_versions
spawn "aur linux-lqx" "$lqx-1" aur_versions
wait
cat "$tmp"/*
echo "Launchpad PPA builds are not checked"

mapfile -t -O "${#failed[@]}" failed < <(awk '/ MISSING/ { print $1, $2 }' "$tmp"/*)
if (( ${#failed[@]} )); then
    printf -v line '%s, ' "${failed[@]}"
    echo "NOT VERIFIED $tag: ${line%, } (kernel $upstream)"
    exit 1
fi
echo "VERIFIED $tag"
