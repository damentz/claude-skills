#!/usr/bin/env python3
# pylint: disable=invalid-name  # script name uses hyphens intentionally
"""
Which commits of an upstream range still need a port to Project-C?

A commit is ported when a [Sync] commit on the branch names its hash or its
mainline hash.  Any other commit is missing when Project-C has its own copy of
a symbol that the commit changes.  Exit status: 0 nothing missing, 1 missing
commits, 2 error.

  prjc-sync-status.py v7.3.10 v7.3.11 [--branch REF] [--missing]
"""

import argparse
import re
import subprocess
import sys

OWN = re.compile(r"kernel/sched/(alt_\w+\.[ch]|pds\.h|bmq\.h)")
EXCLUDE = [f":(exclude)kernel/sched/{name}" for name in ("alt_*", "pds.h", "bmq.h")]
TYPE = re.compile(r"(?:typedef\s+|static\s+)?(struct|enum|union)\s+(\w+)\s*(?:\{|$)")


def git(*args):
    """Return the output of a git command, or exit with status 2."""
    result = subprocess.run(
        ["git", *args], capture_output=True, check=False, errors="replace", text=True
    )
    if result.returncode:
        print(f"error: git {' '.join(args)}\n{result.stderr}", file=sys.stderr, end="")
        sys.exit(2)
    return result.stdout


def definition(line):
    """Return the name that a line at column 0 starts to define, or None."""
    if found := re.match(r"#\s*define\s+(\w+)", line):
        return found[1]
    if not re.match(r"[A-Za-z_]", line) or line.rstrip().endswith(";"):
        return None
    if found := TYPE.match(line):
        return f"{found[1]} {found[2]}"
    # SYSCALL_DEFINE3(name, ...), DEFINE_LOCK_GUARD_1(name, ...)
    if found := re.match(r"(\w*(?:DEFINE|DECLARE)\w*\(\w+)", line):
        return found[1] + ")"
    # A table or an initialised object, else a function
    found = re.match(r"[^(=]*?\b(\w+)\s*(?:\[[^\]]*\]\s*)*=\s*\{", line)
    found = found or re.match(r"[^(=]*?\b(\w+)\s*\(", line)
    return found[1] if found else None


def changed_symbols(patch):
    """Return the names of the definitions that a patch changes."""
    names, current, in_hunk = set(), None, False
    for line in patch.splitlines():
        if line.startswith("diff --git"):
            in_hunk = False
        elif header := re.match(r"@@ [^@]*@@ ?(.*)", line):
            current, in_hunk = definition(header[1]), True
        elif in_hunk and line[:1] in (" ", "+", "-"):
            text = line[1:]
            current = definition(text) or current
            if line[0] != " " and current and text.strip():
                names.add(current)
            # The definition ends here
            if text.startswith(("}", "#define")) and not text.endswith("\\"):
                current = None
    return names


def definitions(path, text):
    """Return {name: "path:line"} for the definitions in a C file."""
    code = re.sub(
        r"/\*.*?\*/|//[^\n]*", lambda c: "\n" * c[0].count("\n"), text, flags=re.S
    )
    found = {}
    for line in re.finditer(r"^.+$", code, re.M):
        name = definition(line[0])
        if not name:
            continue
        if not line[0].startswith("#"):
            end = re.compile(r"[{;]").search(code, line.start())
            if not end or end[0] == ";":  # a prototype
                continue
        number = code.count("\n", 0, line.start()) + 1
        found.setdefault(name, f"{path}:{number}")
    return found


def branch_definitions(ref):
    """Return the definitions of the Project-C files at a ref."""
    paths = git("ls-tree", "-r", "--name-only", ref, "--", "kernel/sched/").split()
    own = [path for path in paths if OWN.fullmatch(path)]
    if not own:
        print(f"error: {ref} has no Project-C files", file=sys.stderr)
        sys.exit(2)
    found = {}
    for path in own:
        for name, where in definitions(path, git("show", f"{ref}:{path}")).items():
            found.setdefault(name, where)
    return found


def plain_subject(subject):
    """Strip the [Sync] and subsystem prefixes from a subject."""
    subject = re.sub(r"^(sched/alt:\s*)?\[Sync\]\s*([0-9a-f]{7,40}\s+)?", "", subject)
    return re.sub(r"^sched[\w/]*:\s*", "", subject).lower()


def parse_sync(short, message):
    """Return (short hash, plain subject, named hashes) of a [Sync] commit."""
    subject = message.split("\n", 1)[0]
    named = re.sub(r"(?m)^\s*Fixes:.*$", "", message)
    return short, plain_subject(subject), re.findall(r"\b[0-9a-f]{12,40}\b", named)


def mainline_hash(commit, message):
    """Return the mainline hash of a commit, which a stable commit quotes."""
    found = re.search(
        r"^(?:commit ([0-9a-f]{40}) upstream\.|\[ Upstream commit ([0-9a-f]{40}) \])",
        message,
        re.M,
    )
    return (found[1] or found[2]) if found else commit


def add_mainline_hashes(syncs):
    """A [Sync] commit can name a stable commit: add the mainline hash of it."""
    names = sorted({name for _, _, named in syncs for name in named})
    log = git(
        "log", "--no-walk", "--ignore-missing", "--format=%x01%H%x02%B", *names, "--"
    )
    for entry in log.split("\x01")[1:]:
        commit, message = entry.split("\x02")
        upstream = mainline_hash(commit, message)
        for _, _, named in syncs:
            if any(commit.startswith(name) for name in named):
                named.append(upstream)


def find_port(commit, message, syncs):
    """Return the short hash of the [Sync] commit that ports a commit, or None."""
    hashes = (commit, mainline_hash(commit, message))
    for short, _, named in syncs:
        if any(full.startswith(name) for name in named for full in hashes):
            return short
    subject = plain_subject(message.split("\n", 1)[0])
    # Old [Sync] commits name no hash
    return next(
        (s for s, plain, named in syncs if not named and plain == subject), None
    )


def scan(start, end, ref):
    """Sort the commits of a range into ported, missing and without a copy."""
    log = git("log", "--no-merges", "--fixed-strings", "--grep=[Sync]",
              "--format=%x01%h%x02%B", ref, f"^{start}")  # fmt: skip
    syncs = [entry.split("\x02") for entry in log.split("\x01")[1:]]
    syncs = [parse_sync(*s) for s in syncs if "[Sync]" in s[1].split("\n", 1)[0]]
    add_mainline_hashes(syncs)
    own = branch_definitions(ref)
    ported, missing, no_copy = [], [], []
    log = git("log", "--no-merges", "--reverse", "-p", "--format=%x01%H%x02%B%x02",
              f"{start}..{end}", "--", "kernel/sched/", *EXCLUDE)  # fmt: skip
    for entry in log.split("\x01")[1:]:
        commit, message, patch = entry.split("\x02")
        title = f"{commit[:12]} " + message.split("\n", 1)[0]
        if port := find_port(commit, message, syncs):
            ported.append(f"{title}  <- {port}")
        elif names := sorted(changed_symbols(patch) & own.keys()):
            where = " ".join(f"{name} ({own[name]})" for name in names)
            missing.append(f"{title}: {where}")
        else:
            no_copy.append(title)
    return ported, missing, no_copy


def default_branch(end):
    """Return X.Y/prjc for a range that ends in a release tag, else HEAD."""
    tag = re.fullmatch(r"v(\d+\.\d+)(\.\d+)?", end)
    return f"{tag[1]}/prjc" if tag else "HEAD"


def main():
    """Parse the arguments, scan the range and print the result."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    parser.add_argument("start", help="start of the upstream range (exclusive)")
    parser.add_argument("end", help="end of the upstream range (inclusive)")
    parser.add_argument("--branch", help="Project-C ref (default: X.Y/prjc of end)")
    parser.add_argument("--missing", action="store_true", help="only missing commits")
    parser.add_argument(
        "--show-excluded", action="store_true", help="also list commits with no copy"
    )
    args = parser.parse_args()
    ref = args.branch or default_branch(args.end)
    ported, missing, no_copy = scan(args.start, args.end, ref)

    if args.missing:
        print("".join(f"{line}\n" for line in missing), end="")
    else:
        print(f"Upstream range: {args.start}..{args.end}, Project-C: {ref}")
        print(
            f"Ported: {len(ported)}, missing: {len(missing)}, no copy: {len(no_copy)}"
        )
        sections = [("Ported", ported), ("Missing", missing)]
        if args.show_excluded:
            sections.append(("No copy", no_copy))
        for name, lines in sections:
            if lines:
                print(f"\n--- {name} ---", *lines, sep="\n  ")
    sys.exit(1 if missing else 0)


if __name__ == "__main__":
    main()
