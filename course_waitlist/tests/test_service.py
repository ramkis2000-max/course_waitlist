import threading
import time
import unittest

from course_waitlist import CourseOffering, Status

PREREQ = "intro-programming"


def make(capacity=5, learners=0, eligible=True):
    """Offering with `learners` known learners named L1..Ln."""
    c = CourseOffering("PY101", capacity=capacity, prerequisites=[PREREQ])
    for i in range(1, learners + 1):
        c.upsert_learner(f"L{i}", [PREREQ] if eligible else [])
    return c


class TestCapacity(unittest.TestCase):
    def test_enroll_when_capacity_remains_and_eligible(self):
        c = make(learners=1)
        r = c.enroll("L1")
        self.assertEqual(r.status, Status.ENROLLED)
        self.assertEqual(c.snapshot().enrolled, ("L1",))
        c.check_invariants()

    def test_no_prerequisites_means_everyone_is_eligible(self):
        c = CourseOffering("OPEN", capacity=1)
        c.upsert_learner("A")
        self.assertEqual(c.enroll("A").status, Status.ENROLLED)

    def test_full_course_waitlists_in_order(self):
        c = make(capacity=5, learners=8)
        results = [c.enroll(f"L{i}") for i in range(1, 9)]
        self.assertEqual([r.status for r in results[:5]], [Status.ENROLLED] * 5)
        self.assertEqual([r.status for r in results[5:]], [Status.WAITLISTED] * 3)
        s = c.snapshot()
        self.assertEqual(s.enrolled, ("L1", "L2", "L3", "L4", "L5"))
        self.assertEqual(s.waitlist, ("L6", "L7", "L8"))
        self.assertIn("position 3", results[7].message)
        c.check_invariants()


class TestDuplicates(unittest.TestCase):
    def test_duplicate_enroll_creates_no_second_record(self):
        c = make(learners=1)
        c.enroll("L1")
        r = c.enroll("L1")
        self.assertEqual(r.status, Status.ALREADY_ENROLLED)
        self.assertFalse(r.ok)
        self.assertEqual(c.snapshot().enrolled, ("L1",))

    def test_duplicate_waitlist_request_creates_no_second_record(self):
        c = make(capacity=1, learners=2)
        c.enroll("L1")
        c.enroll("L2")
        r = c.enroll("L2")
        self.assertEqual(r.status, Status.ALREADY_WAITLISTED)
        self.assertEqual(c.snapshot().waitlist, ("L2",))

    def test_id_whitespace_is_normalised(self):
        c = make(learners=1)
        c.enroll("L1")
        self.assertEqual(c.enroll("  L1 ").status, Status.ALREADY_ENROLLED)


class TestPrerequisites(unittest.TestCase):
    def test_ineligible_learner_rejected_with_capacity(self):
        c = make(learners=1, eligible=False)
        r = c.enroll("L1")
        self.assertEqual(r.status, Status.REJECTED_INELIGIBLE)
        self.assertIn(PREREQ, r.message)
        self.assertEqual(c.snapshot().enrolled, ())

    def test_ineligible_learner_not_waitlisted_when_full(self):
        c = make(capacity=1, learners=1)
        c.enroll("L1")
        c.upsert_learner("X", [])
        r = c.enroll("X")
        self.assertEqual(r.status, Status.REJECTED_INELIGIBLE)
        self.assertEqual(c.snapshot().waitlist, ())

    def test_prerequisite_match_is_case_insensitive(self):
        c = CourseOffering("PY101", capacity=1, prerequisites=["Intro-Programming"])
        c.upsert_learner("A", ["INTRO-programming"])
        self.assertEqual(c.enroll("A").status, Status.ENROLLED)

    def test_all_prerequisites_required(self):
        c = CourseOffering("ADV", capacity=2, prerequisites=["a", "b"])
        c.upsert_learner("A", ["a"])
        self.assertEqual(c.enroll("A").status, Status.REJECTED_INELIGIBLE)
        c.upsert_learner("A", ["a", "b"])
        self.assertEqual(c.enroll("A").status, Status.ENROLLED)


class TestPromotion(unittest.TestCase):
    def test_drop_promotes_earliest_waitlisted_fifo(self):
        c = make(capacity=2, learners=5)
        for i in range(1, 6):
            c.enroll(f"L{i}")                 # L1,L2 enrolled; L3,L4,L5 waiting
        r = c.drop("L1")
        self.assertEqual(r.status, Status.DROPPED)
        self.assertEqual(r.promoted, ("L3",))
        s = c.snapshot()
        self.assertEqual(s.enrolled, ("L2", "L3"))
        self.assertEqual(s.waitlist, ("L4", "L5"))
        r = c.drop("L2")
        self.assertEqual(r.promoted, ("L4",))
        c.check_invariants()

    def test_drop_with_empty_waitlist_leaves_seat_open(self):
        c = make(capacity=2, learners=1)
        c.enroll("L1")
        r = c.drop("L1")
        self.assertEqual((r.status, r.promoted), (Status.DROPPED, ()))
        self.assertEqual(c.snapshot().open_seats, 2)

    def test_ineligible_front_of_queue_is_skipped_and_retained(self):
        c = make(capacity=1, learners=3)
        for i in (1, 2, 3):
            c.enroll(f"L{i}")                 # L1 enrolled; L2, L3 waiting
        c.upsert_learner("L2", [])            # L2 loses eligibility while waiting
        r = c.drop("L1")
        self.assertEqual(r.promoted, ("L3",))  # skipped L2, promoted L3
        s = c.snapshot()
        self.assertEqual(s.enrolled, ("L3",))
        self.assertEqual(s.waitlist, ("L2",))  # L2 keeps its place
        c.check_invariants()

    def test_seat_stays_open_when_nobody_waiting_is_eligible(self):
        c = make(capacity=1, learners=2)
        c.enroll("L1")
        c.enroll("L2")
        c.upsert_learner("L2", [])
        r = c.drop("L1")
        self.assertEqual(r.promoted, ())
        s = c.snapshot()
        self.assertEqual((s.enrolled, s.waitlist), ((), ("L2",)))
        c.check_invariants()

    def test_retained_learner_is_promoted_when_eligibility_is_restored(self):
        c = make(capacity=1, learners=2)
        c.enroll("L1")
        c.enroll("L2")
        c.upsert_learner("L2", [])
        c.drop("L1")                          # seat open, L2 ineligible
        r = c.upsert_learner("L2", [PREREQ])  # becomes eligible again
        self.assertEqual(r.promoted, ("L2",))
        self.assertEqual(c.snapshot().enrolled, ("L2",))

    def test_retained_learner_keeps_priority_over_later_joiners(self):
        c = make(capacity=1, learners=4)
        for i in (1, 2, 3):
            c.enroll(f"L{i}")                 # L1 in; L2, L3 waiting
        c.upsert_learner("L2", [])
        c.upsert_learner("L2", [PREREQ])      # eligible again, still waiting
        c.enroll("L4")                        # joins behind L2, L3
        r = c.drop("L1")
        self.assertEqual(r.promoted, ("L2",))

    def test_dropping_waitlisted_learner_removes_without_promotion(self):
        c = make(capacity=1, learners=3)
        for i in (1, 2, 3):
            c.enroll(f"L{i}")
        r = c.drop("L2")
        self.assertEqual((r.status, r.promoted), (Status.REMOVED_FROM_WAITLIST, ()))
        s = c.snapshot()
        self.assertEqual((s.enrolled, s.waitlist), (("L1",), ("L3",)))

    def test_learner_who_dropped_can_rejoin_at_back(self):
        c = make(capacity=1, learners=3)
        for i in (1, 2, 3):
            c.enroll(f"L{i}")
        c.drop("L1")                          # L2 promoted
        self.assertEqual(c.enroll("L1").status, Status.WAITLISTED)
        self.assertEqual(c.snapshot().waitlist, ("L3", "L1"))


class TestInvalidRequests(unittest.TestCase):
    def setUp(self):
        self.c = make(capacity=1, learners=2)
        self.c.enroll("L1")
        self.c.enroll("L2")
        self.before = self.c.snapshot()

    def assertUnchanged(self):
        self.assertEqual(self.c.snapshot(), self.before)
        self.c.check_invariants()

    def test_invalid_ids(self):
        for bad in (None, "", "   ", 42, ["L1"]):
            self.assertEqual(self.c.enroll(bad).status, Status.INVALID_REQUEST)
            self.assertEqual(self.c.drop(bad).status, Status.INVALID_REQUEST)
            self.assertEqual(self.c.upsert_learner(bad).status, Status.INVALID_REQUEST)
        self.assertUnchanged()

    def test_unknown_learner(self):
        self.assertEqual(self.c.enroll("ghost").status, Status.UNKNOWN_LEARNER)
        self.assertEqual(self.c.drop("ghost").status, Status.UNKNOWN_LEARNER)
        self.assertUnchanged()

    def test_drop_of_known_but_unregistered_learner(self):
        self.c.upsert_learner("L9", [PREREQ])
        before = self.c.snapshot()
        self.assertEqual(self.c.drop("L9").status, Status.NOT_REGISTERED)
        self.assertEqual(self.c.snapshot(), before)

    def test_repeated_drop_does_not_promote_twice(self):
        c = make(capacity=1, learners=3)
        for i in (1, 2, 3):
            c.enroll(f"L{i}")
        self.assertEqual(c.drop("L1").status, Status.DROPPED)        # L2 promoted
        r = c.drop("L1")
        self.assertEqual((r.status, r.promoted), (Status.NOT_REGISTERED, ()))
        s = c.snapshot()
        self.assertEqual((s.enrolled, s.waitlist), (("L2",), ("L3",)))
        c.check_invariants()

    def test_constructor_validation(self):
        for cap in (0, -1, 2.5, "5", True, None):
            with self.assertRaises(ValueError):
                CourseOffering("X", capacity=cap)
        with self.assertRaises(ValueError):
            CourseOffering("  ")


class _SlowList(list):
    """List whose mutations yield the GIL, widening any unprotected check-then-act window.

    On CPython a short critical section is almost never interrupted, so without this a
    test cannot tell whether the lock is really doing its job (verified by removing it).
    """

    def append(self, x):
        time.sleep(0.0005)
        super().append(x)

    def remove(self, x):
        time.sleep(0.0005)
        super().remove(x)

    def pop(self, *a):
        time.sleep(0.0005)
        return super().pop(*a)


def make_slow(capacity=5, learners=0):
    c = make(capacity, learners)
    c._enrolled = _SlowList(c._enrolled)    # white-box: test-only seam
    c._waitlist = _SlowList(c._waitlist)
    return c


class TestConcurrency(unittest.TestCase):
    def _run(self, fns):
        barrier = threading.Barrier(len(fns))
        out = [None] * len(fns)

        def worker(i, fn):
            barrier.wait()
            out[i] = fn()

        threads = [threading.Thread(target=worker, args=(i, f)) for i, f in enumerate(fns)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return out

    def test_concurrent_enrollment_never_exceeds_capacity(self):
        c = make_slow(capacity=5, learners=60)
        res = self._run([lambda i=i: c.enroll(f"L{i}") for i in range(1, 61)])
        s = c.snapshot()
        self.assertEqual(len(s.enrolled), 5)
        self.assertEqual(len(s.waitlist), 55)
        self.assertEqual(sum(r.status == Status.ENROLLED for r in res), 5)
        self.assertEqual(sum(r.status == Status.WAITLISTED for r in res), 55)
        c.check_invariants()

    def test_concurrent_duplicate_enrollment_creates_one_record(self):
        c = make_slow(capacity=5, learners=1)
        res = self._run([lambda: c.enroll("L1") for _ in range(40)])
        self.assertEqual(sum(r.status == Status.ENROLLED for r in res), 1)
        self.assertEqual(sum(r.status == Status.ALREADY_ENROLLED for r in res), 39)
        self.assertEqual(c.snapshot().enrolled, ("L1",))

    def test_concurrent_duplicate_drop_promotes_exactly_once(self):
        c = make_slow(capacity=1, learners=4)
        for i in range(1, 5):
            c.enroll(f"L{i}")
        res = self._run([lambda: c.drop("L1") for _ in range(30)])
        self.assertEqual(sum(r.status == Status.DROPPED for r in res), 1)
        self.assertEqual(sum(len(r.promoted) for r in res), 1)
        s = c.snapshot()
        self.assertEqual((s.enrolled, s.waitlist), (("L2",), ("L3", "L4")))
        c.check_invariants()

    def test_mixed_enroll_and_drop_keep_invariants(self):
        c = make_slow(capacity=3, learners=30)
        for i in range(1, 11):
            c.enroll(f"L{i}")
        fns = [lambda i=i: c.drop(f"L{i}") for i in range(1, 6)]
        fns += [lambda i=i: c.enroll(f"L{i}") for i in range(11, 31)]
        self._run(fns)
        c.check_invariants()
        s = c.snapshot()
        self.assertLessEqual(len(s.enrolled), 3)
        self.assertEqual(len(set(s.enrolled) | set(s.waitlist)), len(s.enrolled) + len(s.waitlist))


if __name__ == "__main__":
    unittest.main()
