---
name: sync-prjc
description: Use when Steven asks to sync Project-C or to port upstream scheduler commits to X.Y/prjc (alt_core, alt_sched), after a stable merge or for a new kernel series, or when a release check reports an unported scheduler commit.
---

# Sync upstream scheduler commits to Project-C

Project-C has its own copies of mainline scheduler functions in `kernel/sched/alt_*`, `pds.h` and `bmq.h`.  A merge of mainline or stable changes `core.c` and `sched.h` and leaves those **copies** behind.  A sync brings one mainline commit to its copy.

The rules for `X.Y/prjc` are in `~/src/zen/AGENTS.md`, sections "Project-C", "Build gate" and "Commit messages": which files a commit may touch, when a commit is ported, comments, and the language of a commit body.  This skill adds the steps.  The repository is `~/src/zen/zen-kernel`.

## 1. List what is owed

```bash
cd ~/src/zen/zen-kernel && python3 ~/.claude/skills/sync-prjc/prjc-sync-status.py <start> <end>
```

| Case | Range |
| --- | --- |
| a stable merge | the "Next range" of the newest `~/Documents/prjc-sync-*/LEDGER.md` to `v<new stable>` |
| a new series | `v<previous series>` to `vX.Y`, on top of Project-C's own release for it (remote `linux-prjc`) |

The end is always a released tag: a commit that is only in `linus` or `tip` waits for its release.  The script reads `X.Y/prjc` without a checkout (`--branch` for another ref).

- **Missing** commits change a function or type that `alt_*` also defines and have no `[Sync]` commit.  Work through them oldest first.
- **No copy** commits (`--show-excluded`) had no match by name.  Read the subjects, and the diff of each one that is not `sched_ext:`, `sched/fair:`, `sched/deadline:` or `sched/pelt:`, for a change that the name match cannot see.

## 2. Judge each missing commit

The same ledger lists the commits that were already judged and skipped.  They are closed.

Read the whole mainline diff and the copy side by side.  The question is whether the copy still has the lines that the commit changes.

- **It has them: port.**  Port it also when the defect cannot occur in Project-C today, and say so in the body.  The purpose is that the two copies stay the same.
- **It does not have them:** the commit works on something that Project-C replaced, such as CFS delayed dequeue, scheduling classes, proxy execution or core scheduling.  Skip it, with that reason.
- **The change is in a shared file** (`syscalls.c`, `topology.c`, `cputime.c`, `include/`): the merge into main brings it.  Port only the part that has a copy in `alt_*`.

Every missing commit ends as a port or as a skip with a reason.

## 3. Port, one commit each

Work in a scratch worktree of the branch: `git worktree add /tmp/prjc-sync X.Y/prjc`.

Make the change as mainline does it, in the shape of the copy.  Subject, with the first 12 digits of the **mainline** hash (a stable commit names it in its body) and the unchanged mainline subject:

```
sched/alt: [Sync] f9530b318335 sched: Add assert_balance_callbacks_empty helper
```

The body of a sync says, in this order, and this order replaces the two paragraphs of a fix commit:

1. what the mainline commit changes, and which stable release has it as which commit;
2. what the function does and what was wrong;
3. the change, "as mainline does";
4. that Project-C has its own copy in which file, that the merge does not change it, and what differs for Project-C.

`Signed-off-by:` is the only trailer; `Fixes:` names a mainline commit and stays out.  Models: the `[Sync]` commits for `3b1c7c74a6da` and `7dbc307b6c72` (`git log --grep`).  Small changes without an effect on scheduling can share one commit, `sched/alt: [Sync] Small updates from mainline`, whose body names each as `Commit <hash> ("<subject>")`.  The script reads the hashes from both forms and takes every hash in a `[Sync]` body as ported, so name only commits that the port covers.

## 4. Build and hand over

Run the build gate with the objects of the changed files, then run step 1 again: only the skipped commits may still be listed.

Show Steven the new commits, the skips with their reasons, and the build result.  The merge into `X.Y/main` and each push wait for his go.  Then remove the worktree.

The script lists a skipped commit again on every run over its range.  Write each skip with its reason into the ledger, and the new "Next range".
