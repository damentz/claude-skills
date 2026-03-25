#!/usr/bin/env python3
# pylint: disable=invalid-name  # script name uses hyphens intentionally
"""
prjc-sync-status: Compare upstream kernel/sched/ commits against [Sync] commits
on the current (Project-C) branch.

Upstream commits are identified by touching kernel/sched/ files EXCLUDING the
Project-C files (alt_*, bmq.h, pds.h). This means the tool works regardless of
which git tree the upstream hashes originate from.

Reports:
  - Which upstream commits have been synced
  - Which upstream commits are missing
  - Whether synced commits are out of upstream order

Usage:
  prjc-sync-status.py <upstream-start> <upstream-end> [--test-merge] [--main-branch <name>]

Examples:
  prjc-sync-status.py v6.18 v6.19
  prjc-sync-status.py v6.18 v6.19 --test-merge
"""

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass, field

# Project-C owns these files — commits touching ONLY these are not upstream
PRJC_FILES = {
    "alt_core.c",
    "alt_core.h",
    "alt_sched.h",
    "alt_debug.c",
    "alt_topology.c",
    "alt_topology.h",
    "bmq.h",
    "pds.h",
}
PRJC_PREFIX = "alt_"

# Commits touching ONLY these files will never apply to Project-C.
# Project-C replaces fair.c/EEVDF with alt_core.c, has no deadline or
# sched_ext scheduler classes, and does not use PELT load tracking.
NEVER_APPLICABLE_FILES = {
    "fair.c",
    "deadline.c",
    "cpudeadline.c",
    "cpudeadline.h",
    "ext.c",
    "ext.h",
    "ext_idle.c",
    "ext_idle.h",
    "ext_internal.h",
    "pelt.c",
    "pelt.h",
    "sched-pelt.h",
    "core_sched.c",  # SMT core-scheduling (cookie) — Project-C has no sched_class
}

# When ext.c is among the changed files, a commit is sched_ext-driven even if
# it also touches sched.h or core.c (e.g. to rename an ext-only field).
# These files are "passthrough" — their presence alongside ext.c does not make
# the commit applicable to Project-C.
EXT_DRIVEN_PASSTHROUGH_FILES = {
    "sched.h",
    "core.c",
}


def is_prjc_file(path: str) -> bool:
    """Check if a kernel/sched/ file belongs to Project-C."""
    basename = path.rsplit("/", 1)[-1]
    return basename in PRJC_FILES or basename.startswith(PRJC_PREFIX)


def is_never_applicable_file(path: str) -> bool:
    """Check if a kernel/sched/ file is from a subsystem Project-C will never use."""
    basename = path.rsplit("/", 1)[-1]
    return basename in NEVER_APPLICABLE_FILES


@dataclass
class Commit:
    """A single git commit with short and full hashes."""

    hash: str
    hash_short: str
    subject: str


@dataclass
class SyncCommit(Commit):
    """A Project-C [Sync] commit with a reference to its upstream counterpart."""

    upstream_hash: str | None = None
    upstream_subject: str = ""


@dataclass
class SyncReport:
    """Full sync comparison result between upstream and the Project-C branch."""

    upstream_commits: list[Commit] = field(default_factory=list)
    excluded_commits: list[Commit] = field(default_factory=list)
    sync_commits: list[SyncCommit] = field(default_factory=list)
    synced: list[tuple[Commit, SyncCommit]] = field(default_factory=list)
    missing: list[Commit] = field(default_factory=list)
    out_of_order: list[tuple[SyncCommit, int, int]] = field(default_factory=list)


def run_git(*args: str) -> str:
    """Run a git command and return stdout; exit on failure."""
    result = subprocess.run(
        ["git"] + list(args), capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        print(f"error: git {' '.join(args)}", file=sys.stderr)
        print(result.stderr.strip(), file=sys.stderr)
        sys.exit(1)
    return result.stdout.strip()


def run_git_ok(*args: str) -> tuple[bool, str]:
    """Run a git command and return (success, stdout) without exiting on failure."""
    result = subprocess.run(
        ["git"] + list(args), capture_output=True, text=True, check=False
    )
    return result.returncode == 0, result.stdout.strip()


def parse_log_lines(output: str) -> list[tuple[str, str]]:
    """Parse 'git log --format=%H %s' output into (hash, subject) pairs."""
    entries = []
    for line in output.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(" ", 1)
        if len(parts) == 2:
            entries.append((parts[0], parts[1]))
    return entries


def get_commit_files(commit_hash: str) -> list[str]:
    """Get files changed by a commit (under kernel/sched/ only)."""
    output = run_git(
        "diff-tree",
        "--no-commit-id",
        "-r",
        "--name-only",
        commit_hash,
        "--",
        "kernel/sched/",
    )
    return [f for f in output.splitlines() if f.strip()]


def classify_commit_files(commit_hash: str) -> tuple[bool, bool]:
    """
    Classify files changed by a commit in kernel/sched/.

    Returns (has_upstream_file, never_applicable) where:
      has_upstream_file  — touches at least one non-Project-C file
      never_applicable   — commit will never apply to Project-C, detected by:
                           (a) every non-Project-C file is in NEVER_APPLICABLE_FILES, or
                           (b) ext.c is present and every remaining non-Project-C file is
                               in NEVER_APPLICABLE_FILES ∪ EXT_DRIVEN_PASSTHROUGH_FILES
                               (i.e. the commit is sched_ext-driven even though it also
                               touches sched.h or core.c as a side effect)
    """
    files = get_commit_files(commit_hash)
    upstream_files = [f for f in files if not is_prjc_file(f)]
    if not upstream_files:
        return False, False

    basenames = {f.rsplit("/", 1)[-1] for f in upstream_files}

    # Rule (a): all files are in the never-applicable set
    if all(is_never_applicable_file(f) for f in upstream_files):
        return True, True

    # Rule (b): ext.c is present and every file is in never-applicable ∪ passthrough
    if "ext.c" in basenames:
        allowed = NEVER_APPLICABLE_FILES | EXT_DRIVEN_PASSTHROUGH_FILES
        if all(b in allowed for b in basenames):
            return True, True

    return True, False


def get_upstream_commits(
    start_ref: str, end_ref: str
) -> tuple[list[Commit], list[Commit]]:
    """
    Get commits in range touching kernel/sched/ that modify non-Project-C files.

    Returns (applicable, excluded) where excluded commits touch only files from
    subsystems Project-C will never use (fair.c, deadline.c, ext*.c/h, pelt*.c/h).
    """
    output = run_git(
        "log",
        "--format=%H %s",
        "--no-merges",
        f"{start_ref}..{end_ref}",
        "--",
        "kernel/sched/",
    )
    applicable = []
    excluded = []
    for full_hash, subject in parse_log_lines(output):
        has_upstream, all_never = classify_commit_files(full_hash)
        if not has_upstream:
            continue
        commit = Commit(
            hash=full_hash,
            hash_short=full_hash[:12],
            subject=subject,
        )
        if all_never:
            excluded.append(commit)
        else:
            applicable.append(commit)
    # git log returns newest-first; reverse for chronological
    applicable.reverse()
    excluded.reverse()
    return applicable, excluded


SYNC_PATTERN = re.compile(
    r"\[Sync\]\s+(?:([0-9a-f]{7,40})\s+)?(.*)",
    re.IGNORECASE,
)


def get_sync_commits() -> list[SyncCommit]:
    """Get all [Sync] commits on the current branch."""
    cmd = ["log", "--format=%H %s", "--no-merges", "--grep=\\[Sync\\]"]
    output = run_git(*cmd)
    commits = []
    for full_hash, subject in parse_log_lines(output):
        upstream_hash = None
        upstream_subject = ""
        m = SYNC_PATTERN.search(subject)
        if m:
            upstream_hash = m.group(1)
            upstream_subject = m.group(2).strip()
        commits.append(
            SyncCommit(
                hash=full_hash,
                hash_short=full_hash[:12],
                subject=subject,
                upstream_hash=upstream_hash,
                upstream_subject=upstream_subject,
            )
        )
    commits.reverse()
    return commits


def _normalize_subject(s: str) -> str:
    """Strip common sched prefixes for comparison."""
    for prefix in ("sched/alt: [Sync]", "sched/alt:", "sched/core:", "sched:"):
        if s.startswith(prefix):
            s = s[len(prefix) :]
            break
    return s.strip().lower()


def _subject_similarity(a: str, b: str) -> float:
    """Word-overlap similarity between two commit subjects."""
    a = _normalize_subject(a)
    b = _normalize_subject(b)
    words_a = set(a.split())
    words_b = set(b.split())
    if not words_a or not words_b:
        return 0.0
    intersection = words_a & words_b
    return len(intersection) / max(len(words_a), len(words_b))


def _fuzzy_match(
    sc: SyncCommit,
    upstream: list[Commit],
    matched_upstream: set[str],
) -> tuple[Commit | None, int]:
    """Return the best-matching upstream commit and its index, or (None, -1)."""
    compare_subject = sc.upstream_subject or sc.subject
    best_match: Commit | None = None
    best_score = 0.0
    best_idx = -1
    for idx, uc in enumerate(upstream):
        if uc.hash in matched_upstream:
            continue
        score = _subject_similarity(compare_subject, uc.subject)
        if score > best_score:
            best_score = score
            best_match = uc
            best_idx = idx
    if best_match and best_score >= 0.6:
        return best_match, best_idx
    return None, -1


def _check_ordering(
    sync_order: list[tuple[SyncCommit, int]],
    synced: list[SyncCommit],
) -> list[tuple[SyncCommit, int, int]]:
    """Return out-of-order sync entries relative to their upstream positions."""
    out_of_order = []
    sync_order.sort(key=lambda x: synced.index(x[0]))
    for i in range(1, len(sync_order)):
        _, idx_prev = sync_order[i - 1]
        sc_curr, idx_curr = sync_order[i]
        if idx_curr < idx_prev:
            out_of_order.append((sc_curr, idx_curr, idx_prev))
    return out_of_order


def match_commits(upstream: list[Commit], synced: list[SyncCommit]) -> SyncReport:
    """Match upstream commits to [Sync] commits by subject similarity."""
    report = SyncReport(upstream_commits=upstream, sync_commits=synced)

    # Build subject index for upstream commits
    upstream_by_subject: dict[str, list[tuple[int, Commit]]] = {}
    for idx, c in enumerate(upstream):
        key = _normalize_subject(c.subject)
        upstream_by_subject.setdefault(key, []).append((idx, c))

    matched_upstream: set[str] = set()
    matched_sync: set[str] = set()
    sync_order: list[tuple[SyncCommit, int]] = []

    # Pass 1: exact subject match (after normalization)
    for sc in synced:
        key = _normalize_subject(sc.upstream_subject or sc.subject)
        if key in upstream_by_subject:
            for idx, uc in upstream_by_subject[key]:
                if uc.hash not in matched_upstream:
                    report.synced.append((uc, sc))
                    matched_upstream.add(uc.hash)
                    matched_sync.add(sc.hash)
                    sync_order.append((sc, idx))
                    break

    # Pass 2: fuzzy match remaining by word overlap
    unmatched_sync_list = [s for s in synced if s.hash not in matched_sync]
    for sc in unmatched_sync_list:
        best_match, best_idx = _fuzzy_match(sc, upstream, matched_upstream)
        if best_match is not None:
            report.synced.append((best_match, sc))
            matched_upstream.add(best_match.hash)
            matched_sync.add(sc.hash)
            sync_order.append((sc, best_idx))

    report.missing = [c for c in upstream if c.hash not in matched_upstream]
    report.out_of_order = _check_ordering(sync_order, synced)

    return report


def test_merge(upstream_end: str, main_branch: str | None) -> bool:
    """Optionally test-merge current branch into upstream end tag."""
    current_branch = run_git("rev-parse", "--abbrev-ref", "HEAD")
    current_sha = run_git("rev-parse", "HEAD")
    tmp_branch = f"_prjc-sync-test-{upstream_end.replace('/', '-')}"
    created_tmp = False

    try:
        if main_branch:
            ok, _ = run_git_ok("rev-parse", "--verify", main_branch)
            if not ok:
                print(f"error: main branch '{main_branch}' not found", file=sys.stderr)
                return False
            print(
                f"\n--- Test merge: merging '{current_branch}'"
                f" into '{main_branch}' ---"
            )
            run_git("checkout", main_branch)
        else:
            print(
                f"\n--- Test merge: merging '{current_branch}'"
                f" into temp branch from '{upstream_end}' ---"
            )
            run_git("checkout", "-b", tmp_branch, upstream_end)
            created_tmp = True

        ok, _ = run_git_ok("merge", "--no-commit", "--no-ff", current_sha)
        if ok:
            print("Merge: CLEAN (no conflicts)")
            run_git("merge", "--abort")
            return True
        print("Merge: CONFLICTS detected")
        status = run_git("diff", "--name-only", "--diff-filter=U")
        if status:
            print("Conflicted files:")
            for f in status.splitlines():
                print(f"  {f}")
        run_git("merge", "--abort")
        return False
    finally:
        run_git("checkout", current_branch)
        if created_tmp:
            run_git("branch", "-D", tmp_branch)


def print_report(report: SyncReport, show_excluded: bool = False) -> None:
    """Print a formatted sync status report to stdout."""
    total_upstream = len(report.upstream_commits)
    total_excluded = len(report.excluded_commits)
    total_synced = len(report.synced)
    total_missing = len(report.missing)

    print("\n" + "=" * 72)
    print("  Project-C Sync Status Report")
    print("=" * 72)
    print(f"\n  Upstream sched commits:  {total_upstream}")
    print(f"  Excluded (never apply):  {total_excluded}  (fair/deadline/ext/pelt only)")
    print(f"  Synced:                  {total_synced}")
    print(f"  Missing:                 {total_missing}")
    if report.out_of_order:
        print(f"  Out-of-order syncs:      {len(report.out_of_order)}")
    print()

    if report.synced:
        print(f"--- Synced ({total_synced}) ---")
        for uc, sc in report.synced:
            print(f"  {uc.hash_short} -> {sc.hash_short}  {uc.subject}")
        print()

    if report.missing:
        print(f"--- Missing ({total_missing}) ---")
        for c in report.missing:
            print(f"  {c.hash_short}  {c.subject}")
        print()

    if report.out_of_order:
        print("--- Out-of-order syncs (applied in different order than upstream) ---")
        print("  Note: This may be benign if commits are independent.")
        for sc, actual_idx, expected_after_idx in report.out_of_order:
            print(f"  {sc.hash_short}  {sc.subject}")
            print(
                f"    ^ upstream position {actual_idx}"
                f" applied after position {expected_after_idx}"
            )
        print()

    if show_excluded and report.excluded_commits:
        print(
            f"--- Excluded ({total_excluded})"
            " — touches only fair/deadline/ext/pelt files ---"
        )
        for c in report.excluded_commits:
            print(f"  {c.hash_short}  {c.subject}")
        print()

    if not report.missing and not report.out_of_order:
        print("All upstream sched commits are synced and in order.")


def main() -> None:
    """Entry point: parse args, run scan, print report."""
    parser = argparse.ArgumentParser(
        description=(
            "Compare upstream kernel/sched/ commits against"
            " [Sync] commits on the current Project-C branch."
        )
    )
    parser.add_argument(
        "upstream_start", help="Start of upstream range (exclusive), e.g. v6.18"
    )
    parser.add_argument(
        "upstream_end", help="End of upstream range (inclusive), e.g. v6.19"
    )
    parser.add_argument(
        "--test-merge",
        action="store_true",
        help="Test-merge current branch into upstream end tag (uses a temporary branch)",
    )
    parser.add_argument(
        "--main-branch",
        help="Existing branch to use for test merge instead of creating a temporary one",
        default=None,
    )
    parser.add_argument(
        "--show-excluded",
        action="store_true",
        help="Also print commits excluded because they only touch fair/deadline/ext/pelt files",
    )

    args = parser.parse_args()

    ok, _ = run_git_ok("rev-parse", "--is-inside-work-tree")
    if not ok:
        print("error: not inside a git repository", file=sys.stderr)
        sys.exit(1)

    for ref in [args.upstream_start, args.upstream_end]:
        ok, _ = run_git_ok("rev-parse", "--verify", ref)
        if not ok:
            print(f"error: ref '{ref}' not found", file=sys.stderr)
            sys.exit(1)

    print(f"Upstream range: {args.upstream_start}..{args.upstream_end}")
    print(f"Project-C branch: {run_git('rev-parse', '--abbrev-ref', 'HEAD')}")
    print("Scanning [Sync] commits: full branch history")

    print("\nScanning upstream commits (filtering out Project-C-only changes)...")
    upstream, excluded = get_upstream_commits(args.upstream_start, args.upstream_end)
    synced = get_sync_commits()

    if not upstream and not excluded:
        print(
            f"\nNo upstream commits touching kernel/sched/"
            f" in {args.upstream_start}..{args.upstream_end}"
        )
        sys.exit(0)

    report = match_commits(upstream, synced)
    report.excluded_commits = excluded
    print_report(report, show_excluded=args.show_excluded)

    if args.test_merge:
        test_merge(args.upstream_end, args.main_branch)

    sys.exit(0 if not report.missing else 1)


if __name__ == "__main__":
    main()
