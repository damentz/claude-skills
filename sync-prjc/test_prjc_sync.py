#!/usr/bin/env python3
"""Guard for the [Sync]->upstream matcher. Run: python3 test_prjc_sync.py"""

import importlib.util
import pathlib

spec = importlib.util.spec_from_file_location(
    "prjc_sync_status", pathlib.Path(__file__).with_name("prjc-sync-status.py")
)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def C(h, subj):
    return m.Commit(hash=h, hash_short=h[:12], subject=subj)


def S(h, up_subj):
    return m.SyncCommit(
        hash=h,
        hash_short=h[:12],
        subject=f"sched/alt: [Sync] {up_subj}",
        upstream_subject=up_subj,
    )


def test():
    up = [
        C("a" * 40, "sched/core: fix foo bar"),
        C("b" * 40, "sched/mmcid: avoid full tasklist walks"),
        C("c" * 40, "sched/fair: unrelated thing"),
    ]
    r = m.match_commits(up, [S("1" * 40, "sched/mmcid: avoid full tasklist walks")])
    assert len(r.synced) == 1 and r.synced[0][0].hash == "b" * 40, r.synced
    assert {c.hash for c in r.missing} == {"a" * 40, "c" * 40}, r.missing
    assert m._subject_similarity("sched: do x", "sched: do x") == 1.0
    print("ok")


if __name__ == "__main__":
    test()
