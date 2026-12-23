#!/usr/bin/env python3
"""Guard for the port matching and the copy check. Run: python3 test_prjc_sync.py"""

import importlib.util
import pathlib

spec = importlib.util.spec_from_file_location(
    "prjc_sync_status", pathlib.Path(__file__).with_name("prjc-sync-status.py")
)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

UP, STABLE, OTHER = "a" * 40, "b" * 40, "c" * 40


def test_ports():
    """Hash in subject or body, stable hash mapping and the subject fallback."""
    by_hash = m.parse_sync("s1", f"sched/alt: [Sync] {UP[:12]} sched: renamed")
    by_body = m.parse_sync("s2", f'sched/alt: [Sync] Updates\n\nCommit {UP[:12]} ("x")')
    fixes = m.parse_sync("s3", f'sched/alt: [Sync] Other\n\nFixes: {UP[:12]} ("x")')
    old = m.parse_sync("s4", "sched/alt: [Sync] sched/core: fix foo bar")

    message = "sched/core: fix foo bar\n\nbody"
    assert m.find_port(UP, message, [by_hash]) == "s1"
    assert m.find_port(UP, message, [by_body]) == "s2"
    assert m.find_port(UP, "other subject", [fixes]) is None

    # A stable commit is ported under its mainline hash or its own
    for quote in (f"commit {UP} upstream.", f"[ Upstream commit {UP} ]"):
        stable = f"sched: x\n\n{quote}\n"
        assert m.mainline_hash(STABLE, stable) == UP
        assert m.find_port(STABLE, stable, [by_hash]) == "s1"
    assert m.mainline_hash(STABLE, message) == STABLE

    # A [Sync] commit that names the stable hash ports the mainline commit
    by_stable = m.parse_sync("s5", f"sched/alt: [Sync] {STABLE[:12]} sched: x")
    m.git = lambda *args: f"\x01{STABLE}\x02commit {UP} upstream.\n"
    m.add_mainline_hashes([by_stable])
    assert m.find_port(UP, message, [by_stable]) == "s5"

    # The fallback wants the same subject, and a [Sync] without a hash
    assert m.find_port(OTHER, message, [old]) == "s4"
    assert m.find_port(OTHER, "sched: fix foo bar baz", [old]) is None
    assert m.find_port(OTHER, "sched: renamed", [by_hash]) is None


ALT = """\
struct rq {
    int x;
};
/* static void commented(void) { */
extern int prototype(struct rq *rq);
static int wrapped_prototype(struct rq *rq,
                             int cpu);
#define hot(x) (x)
static inline void
wrapped(struct rq *rq)
{
}
const int weights[40] = {
};
"""

PATCH = """\
diff --git a/kernel/sched/sched.h b/kernel/sched/sched.h
--- a/kernel/sched/sched.h
+++ b/kernel/sched/sched.h
@@ -1,3 +1,4 @@ struct rq {
 \tint x;
+\tint y;
 };
@@ -20,5 +21,5 @@ static void stale(void)
 }
 static void fresh(void)
 {
-\told();
+\tnew();
 }
+
+SYSCALL_DEFINE1(nice, int, increment)
"""


def test_copy_check():
    """Definitions of a file and the definitions that a patch changes."""
    assert m.definitions("f.h", ALT) == {
        "struct rq": "f.h:1",
        "hot": "f.h:8",
        "wrapped": "f.h:10",
        "weights": "f.h:13",
    }
    assert m.changed_symbols(PATCH) == {"struct rq", "fresh", "SYSCALL_DEFINE1(nice)"}


if __name__ == "__main__":
    test_ports()
    test_copy_check()
    print("ok")
