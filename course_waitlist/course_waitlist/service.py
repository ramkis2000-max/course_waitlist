"""Enrollment, drop and FIFO waitlist promotion for ONE course offering.

In-memory store, guarded by a single lock. See docs/DESIGN.md for the rules.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from enum import Enum
from typing import Iterable, Optional


class Status(str, Enum):
    ENROLLED = "ENROLLED"
    WAITLISTED = "WAITLISTED"
    DROPPED = "DROPPED"
    REMOVED_FROM_WAITLIST = "REMOVED_FROM_WAITLIST"
    LEARNER_SAVED = "LEARNER_SAVED"
    REJECTED_INELIGIBLE = "REJECTED_INELIGIBLE"
    ALREADY_ENROLLED = "ALREADY_ENROLLED"
    ALREADY_WAITLISTED = "ALREADY_WAITLISTED"
    NOT_REGISTERED = "NOT_REGISTERED"
    UNKNOWN_LEARNER = "UNKNOWN_LEARNER"
    INVALID_REQUEST = "INVALID_REQUEST"


_SUCCESS = {
    Status.ENROLLED,
    Status.WAITLISTED,
    Status.DROPPED,
    Status.REMOVED_FROM_WAITLIST,
    Status.LEARNER_SAVED,
}


@dataclass(frozen=True)
class Result:
    status: Status
    message: str
    promoted: tuple = ()  # learner ids moved from waitlist to enrolled by this call

    @property
    def ok(self) -> bool:
        return self.status in _SUCCESS


@dataclass(frozen=True)
class Snapshot:
    capacity: int
    enrolled: tuple
    waitlist: tuple

    @property
    def open_seats(self) -> int:
        return self.capacity - len(self.enrolled)


def _norm_id(value) -> Optional[str]:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def _norm_courses(values: Iterable[str]) -> frozenset:
    return frozenset(v.strip().lower() for v in values if isinstance(v, str) and v.strip())


class CourseOffering:
    """One course offering with a seat limit, prerequisites and a FIFO waitlist."""

    def __init__(self, course_id: str, capacity: int = 5, prerequisites: Iterable[str] = ()):
        if _norm_id(course_id) is None:
            raise ValueError("course_id must be a non-empty string")
        if not isinstance(capacity, int) or isinstance(capacity, bool) or capacity < 1:
            raise ValueError("capacity must be an integer >= 1")
        self.course_id = course_id.strip()
        self.capacity = capacity
        self.prerequisites = _norm_courses(prerequisites)
        self._completed: dict = {}   # learner_id -> frozenset of completed course ids
        self._enrolled: list = []    # learner ids
        self._waitlist: list = []    # learner ids, oldest first
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ learners
    def upsert_learner(self, learner_id: str, completed: Iterable[str] = ()) -> Result:
        """Create a learner or replace their completed-course list.

        A change can make a waitlisted learner eligible, so seats are refilled.
        """
        lid = _norm_id(learner_id)
        if lid is None:
            return Result(Status.INVALID_REQUEST, "learner_id must be a non-empty string")
        with self._lock:
            self._completed[lid] = _norm_courses(completed)
            promoted = self._fill_seats()
            return Result(Status.LEARNER_SAVED, f"{lid} saved.", promoted)

    def is_eligible(self, learner_id: str) -> bool:
        with self._lock:
            return self._eligible(_norm_id(learner_id))

    # ------------------------------------------------------------------ commands
    def enroll(self, learner_id: str) -> Result:
        lid = _norm_id(learner_id)
        if lid is None:
            return Result(Status.INVALID_REQUEST, "learner_id must be a non-empty string")
        with self._lock:
            if lid not in self._completed:
                return Result(Status.UNKNOWN_LEARNER, f"{lid} is not a known learner.")
            if lid in self._enrolled:
                return Result(Status.ALREADY_ENROLLED, f"{lid} is already enrolled.")
            if lid in self._waitlist:
                pos = self._waitlist.index(lid) + 1
                return Result(Status.ALREADY_WAITLISTED,
                              f"{lid} is already on the waitlist (position {pos}).")
            if not self._eligible(lid):
                missing = sorted(self.prerequisites - self._completed[lid])
                return Result(Status.REJECTED_INELIGIBLE,
                              f"{lid} is missing prerequisites: {', '.join(missing)}.")
            if len(self._enrolled) < self.capacity:
                self._enrolled.append(lid)
                return Result(Status.ENROLLED, f"{lid} enrolled.")
            self._waitlist.append(lid)
            return Result(Status.WAITLISTED,
                          f"Course full. {lid} added to waitlist (position {len(self._waitlist)}).")

    def drop(self, learner_id: str) -> Result:
        lid = _norm_id(learner_id)
        if lid is None:
            return Result(Status.INVALID_REQUEST, "learner_id must be a non-empty string")
        with self._lock:
            if lid not in self._completed:
                return Result(Status.UNKNOWN_LEARNER, f"{lid} is not a known learner.")
            if lid in self._enrolled:
                self._enrolled.remove(lid)
                promoted = self._fill_seats()
                msg = f"{lid} dropped."
                if promoted:
                    msg += f" Promoted from waitlist: {', '.join(promoted)}."
                return Result(Status.DROPPED, msg, promoted)
            if lid in self._waitlist:
                self._waitlist.remove(lid)
                return Result(Status.REMOVED_FROM_WAITLIST, f"{lid} removed from waitlist.")
            return Result(Status.NOT_REGISTERED, f"{lid} is not enrolled or waitlisted.")

    # ------------------------------------------------------------------ queries
    def snapshot(self) -> Snapshot:
        with self._lock:
            return Snapshot(self.capacity, tuple(self._enrolled), tuple(self._waitlist))

    def check_invariants(self) -> None:
        """Raise AssertionError if internal state is inconsistent (used by tests)."""
        with self._lock:
            assert len(self._enrolled) <= self.capacity, "over capacity"
            assert len(set(self._enrolled)) == len(self._enrolled), "duplicate enrolled"
            assert len(set(self._waitlist)) == len(self._waitlist), "duplicate waitlisted"
            assert not set(self._enrolled) & set(self._waitlist), "learner both enrolled and waitlisted"
            if len(self._enrolled) < self.capacity:
                assert not any(self._eligible(l) for l in self._waitlist), \
                    "open seat while an eligible learner is waiting"

    # ------------------------------------------------------------------ internals
    def _eligible(self, lid: Optional[str]) -> bool:
        return lid in self._completed and self.prerequisites <= self._completed[lid]

    def _fill_seats(self) -> tuple:
        """Promote the earliest ELIGIBLE waitlisted learners into open seats.

        Ineligible learners are skipped but keep their place in the queue.
        Caller must hold the lock.
        """
        promoted = []
        while len(self._enrolled) < self.capacity:
            idx = next((i for i, lid in enumerate(self._waitlist) if self._eligible(lid)), None)
            if idx is None:
                break
            lid = self._waitlist.pop(idx)
            self._enrolled.append(lid)
            promoted.append(lid)
        return tuple(promoted)
