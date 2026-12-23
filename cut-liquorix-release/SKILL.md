---
name: cut-liquorix-release
description: Use when Steven asks to cut, push, package, recreate or check a Liquorix kernel release (zen tag vX.Y.Z-lqxN, packaging tag X.Y-R), for example after a stable merge or a feature branch landed on X.Y/main.
---

# Cut a Liquorix release

A release is two signed tags: the **zen tag** `vX.Y.Z-lqxN` in `~/src/zen/zen-kernel`, and the **packaging tag** `X.Y-R` in `~/src/zen/liquorix-package`, whose push starts the Jenkins builds that publish to users.

Steps 1 to 5 stay **local**: a local tag can be deleted and cut again under the same number.  A pushed tag is final, and the next change becomes the next `lqxN`.

Run it on the laptop, which holds the signing key.  `PKG` below is `~/src/zen/liquorix-package`, `ZEN` is `~/src/zen/zen-kernel`, `SKILL` is this directory.

## 1. Check before the cut

Run `$SKILL/scripts/precut.sh`.  `READY` names both tags: go on.

`STOP` means that no tag is cut yet.  Give Steven every `!!` line and wait for his answer to each.  Your own analysis goes beside the finding and does not settle it.  Two kinds have caused a second release or a recut:

- **Unported scheduler commit:** he ports it (`sync-prjc` skill) even when the bug cannot occur in Project-C today, so that the copies stay the same.
- **Unmerged feature branch:** he may believe that it is already in main.

The check reads `origin/X.Y/main`, so a fix counts only when it is on its feature branch, merged into main and pushed.  Steven usually does that himself; offer to do it, and get his go for the merge and the pushes.  Then run the check again.

`no copy in alt_*` is a match on function names only.  Read the diff of each such commit whose subject does not start with `sched_ext:`: a changed struct, table or constant that `alt_*` also has is a finding too.

## 2. Build what is risky

Build the files under "Files to build" as `~/src/zen/AGENTS.md`, "Build gate", describes, in a worktree detached at `origin/X.Y/main`.  For a scheduler header (`alt_*.h`, `pds.h`, `bmq.h`) build `alt_core.o`, `build_utility.o` and `build_policy.o`.  "none" skips this step.  A failure goes to Steven like a `!!` line.

## 3. Cut the zen tag

```bash
git -C $ZEN worktree add --detach /tmp/zk-cut origin/X.Y/main
( cd /tmp/zk-cut && $PKG/scripts/zk-cut-release.sh -n X.Y/main )
git -C $ZEN worktree remove /tmp/zk-cut
```

`-n` is what keeps the tag local.  When the check says that the zen tag is already on origin, Steven cut it himself: run `$PKG/scripts/zk-fetch-release.sh vX.Y.Z-lqxN` in `$ZEN` instead, and leave out the pushes in step 6 that are already done.

## 4. Package it

```bash
$PKG/scripts/release.sh --yes --no-push [-m ...] vX.Y.Z-lqxN
```

Always pass both flags: `--yes` without `--no-push` pushes.  The script makes three commits, runs the tests and signs the packaging tag.

| The release carries | `-m` arguments |
| --- | --- |
| only a stable merge | none; the script writes `merge vX.Y.Z` |
| a stable merge and commits | `'merge vX.Y.Z'` first, because any `-m` replaces the automatic bullet, then a group |
| only commits | a group |

A **group** is one bullet that names it, then each subject from "New commits" in the printed order as `-m '   - <subject>'`.  Group names in use: `port sched updates to Project-C`, `apply more fixes / optimizations to Project-C`, `apply interactive tuning from zen-sauce`, `merge an assortment of fixes and optimizations` (mixed).

## 5. Verify, show, ask

- `git tag -v` is good for both tags.
- `git diff origin/X.Y/main vX.Y.Z-lqxN` changes only `EXTRAVERSION`.
- The packaged patch applied to `vX.Y` gives the tree of the zen tag:
  ```bash
  export GIT_INDEX_FILE=$(mktemp -u); git -C $ZEN read-tree vX.Y
  git -C $ZEN apply --cached --whitespace=nowarn $PKG/linux-liquorix/debian/patches/zen/vX.Y.Z-lqxN.patch
  git -C $ZEN write-tree; git -C $ZEN rev-parse 'vX.Y.Z-lqxN^{tree}'; rm -f $GIT_INDEX_FILE; unset GIT_INDEX_FILE
  ```

Show Steven the two tags with their commit hashes, the changelog entry, what was compiled, and what he decided in step 1.  Then ask one question that names the three pushes of step 6.  His request for the release is not that go.

## 6. Push on his go

If `origin/X.Y/main` moved since the cut, tell him first.  Then, chained with `&&` in this order:

```bash
git -C $ZEN push origin refs/tags/vX.Y.Z-lqxN
cd $ZEN && ZK_ASSET_DIR=<scratch dir> ZK_GPG_KEY=$(git config user.signingkey) $PKG/scripts/zk-update-assets.sh vX.Y.Z-lqxN
git -C $PKG push --atomic origin X.Y/master X.Y-R
```

## 7. Follow it to the users

Start `$SKILL/scripts/verify-release.sh X.Y-R` in the background; it waits for the three builds (about 20 minutes when spot nodes are free) and then reads the public repositories.  Write the ledger entry now (path in `AGENTS.md`, section liquorix-package), with the builds as owed.

The release is done when the script prints `VERIFIED` and the ledger says so.  On `NOT VERIFIED`, report which builds and which repositories; starting or stopping a Jenkins build needs his go.

## Recut before the push

For a change that must still go into this release, when `git ls-remote --tags origin` shows neither tag in its repository:

1. Confirm that `$PKG` is on `X.Y/master` and that only the three release commits are ahead of origin.
2. Delete both local tags, and `git -C $PKG reset --hard origin/X.Y/master`.  The zen tag has to go first of all: `zk-cut-release.sh` counts local tags and would cut the next `lqxN`.
3. Start again at step 1.  Step 2 can be left out when main has not moved since it passed.
