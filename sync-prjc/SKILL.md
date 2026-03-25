---
name: sync-prjc
description: This skill should be used when the user asks to "sync Project-C", "port upstream scheduler commits", "sync sched commits to prjc", "update alt_core from mainline", or discusses porting kernel/sched changes to Project-C's alternative scheduler. Guides the full workflow of identifying, evaluating, adapting, and build-testing upstream scheduler commits for Project-C.
version: 1.0.0
---

# Sync Upstream Scheduler Commits to Project-C

This skill implements the methodology for porting upstream Linux kernel scheduler commits to the Project-C alternative scheduler (alt_core).

## Overview

Project-C maintains an alternative CPU scheduler (`kernel/sched/alt_core.c`, `alt_core.h`, and related `alt_*` files) that must be kept in sync with upstream `kernel/sched/` changes. Between kernel version tags or branches, every commit touching `kernel/sched/` must be evaluated for relevance to Project-C and adapted if applicable.

## Repository Layout

- **Repo:** `~/src/zen/zen-kernel`
- **Branch naming:** `<version>/prjc` (e.g., `6.19/prjc`) for Project-C work
- **Main branch:** `<version>/main` for build integration testing
- **Release tags:** `v<version>-prjc-r<N>` (e.g., `v6.19-prjc-r2`)

### Project-C Files

The alternative scheduler lives in these files under `kernel/sched/`:

- `alt_core.c` — main scheduler core (primary sync target)
- `alt_core.h` — core header
- `alt_sched.h` — scheduler header
- `alt_debug.c` — debug support
- `alt_topology.c` / `alt_topology.h` — topology handling
- `bmq.h` — BMQ scheduler policy
- `pds.h` — PDS scheduler policy (currently preferred)

## Workflow

### Step 1: Identify the Commit Range

The user provides two reference points (tags, branches, or commit SHAs) representing the upstream range to sync. Use `prjc-sync-status.py` (located alongside this skill at `~/.claude/skills/sync-prjc/prjc-sync-status.py`) to do the heavy lifting:

```bash
# From inside the kernel repo on the prjc branch:
python3 ~/.claude/skills/sync-prjc/prjc-sync-status.py <upstream-start> <upstream-end>

```

The script:
- Collects all upstream `kernel/sched/` commits in the range, excluding Project-C-only files (`alt_*`, `bmq.h`, `pds.h`)
- Scans the current branch for `[Sync]` commits and matches them to upstream by subject
- Reports three sections: **Synced**, **Missing**, and **Out-of-order**

**Commit ordering in the output:** all lists are in **chronological order (oldest first)**. When working through the Missing list, start from the top — those are the earliest upstream commits and should be ported first.

Optional flags:
- `--test-merge` — attempt a test merge of the current prjc branch into a temp branch at `<upstream-end>` to detect conflicts
- `--main-branch <name>` — use an existing branch (e.g., `6.19/main`) for the test merge instead of creating a temp one

### Step 2: Evaluate Each Commit for Relevance

For each commit in the range, determine if it applies to Project-C. Read the full diff:

```bash
git show <commit-hash> -- kernel/sched/
```

**Categories of commits:**

1. **Directly applicable** — Changes to shared code paths that exist in both mainline `core.c` and `alt_core.c` (e.g., `sched/mmcid`, `sched/core` changes to functions also present in alt_core). These MUST be ported.

2. **Not applicable** — Changes specific to mainline scheduler classes that Project-C replaces entirely (e.g., CFS/EEVDF internals in `fair.c`, `rt.c` class-specific logic, `ext.c`/sched_ext internals). These can be skipped.

3. **Partially applicable** — Changes that touch shared infrastructure but need adaptation for Project-C's different data structures and scheduling logic.

**Key indicators for applicability:**
- Does the commit modify functions that also exist in `alt_core.c`? (Check with `grep`)
- Does it touch `struct rq`, `struct task_struct` scheduler fields, or other shared structures?
- Is it a fix for a subsystem used by both schedulers (e.g., `mm_cid`, cpufreq, topology)?
- Does it modify `Kconfig`, `Makefile`, or headers included by `alt_sched.h`?

### Step 3: Adapt and Apply Each Relevant Commit

For each applicable commit, create a corresponding commit on the prjc branch.

**Commit message convention:**
```
sched/alt: [Sync] <upstream-commit-hash> <upstream-subject-line>
```

Example:
```
sched/alt: [Sync] 81f70f0ee9ea sched/mmcid: Avoid full tasklist walks
```

If the upstream commit hash is not available or the change is a batch sync:
```
sched/alt: [Sync] <upstream-subject-line>
```

**Adaptation guidelines:**
- The change must be applied to the `alt_*` files, NOT to mainline `core.c`/`fair.c`
- Project-C uses different run queue structures — adapt field names and locking accordingly
- Functions may have different signatures or not exist — create stubs or adapt as needed
- If the upstream commit modifies a function that Project-C overrides entirely, adapt the fix to Project-C's version of that function
- Preserve the intent/fix of the upstream commit even if the implementation differs significantly

### Step 4: Build Test

After porting a batch of commits (or all commits in the range), merge the prjc branch into the main branch temporarily and test a full kernel build:

```bash
# Switch to the main branch
git checkout <version>/main

# Merge the prjc branch
git merge <version>/prjc

# Extract current running kernel config for build testing
zcat /proc/config.gz > .config

# Update config for any new options
make olddefconfig

# Build vmlinux only (faster validation)
make -j$(nproc) vmlinux
```

**If the build fails:**
- Identify the error and which sync commit introduced it
- Fix on the prjc branch, then re-merge and re-test
- Common issues: missing function prototypes, changed struct fields, `#ifdef CONFIG_SCHED_ALT` guard mismatches

**After successful build:**
- The merge into main was only for testing — the prjc branch is the source of truth for sync commits
- Inform the user of results so they can decide whether to keep the merge or reset

### Step 5: Document Skipped Commits

For commits evaluated as not applicable, briefly note why so the user has a record. Group by reason:

- **CFS/EEVDF-only:** commits touching only `fair.c` internals
- **RT-class-only:** commits touching only `rt.c` class internals
- **sched_ext-only:** commits touching only `ext.c`/`ext_idle.c`
- **Deadline-class-only:** commits touching only `deadline.c` class internals (unless they affect shared PI-boosting paths)

## Important Notes

- Always read the existing `alt_core.c` implementation of a function before porting a change to understand Project-C's version of the code
- Some upstream commits may require changes across multiple `alt_*` files
- The `[Sync]` tag in commit messages is critical for tracking which upstream commits have been ported
- When in doubt about applicability, err on the side of porting — it's easier to revert an unnecessary port than to debug a missing one later
- **Do not add new comments or commentary to ported code.** Port the upstream change as-is without adding explanatory comments, TODO notes, or inline documentation. If you believe a comment is truly essential for correctness, ask the user before adding it
