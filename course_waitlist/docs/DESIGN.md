# Design Specification: Course Waitlist Slice

## 1. Scope and service boundary

One course offering. Three commands (`enroll`, `drop`, plus `upsert_learner` to set the
data eligibility depends on) and read-only queries (`snapshot`, `is_eligible`).
No starter project was supplied, so this uses the assessment's fallback: a small in-process
service (`CourseOffering`) with an in-memory store and a tiny CLI (`course_waitlist/cli.py`).
No frontend, catalog, payments, identity, or database.

```
CLI / caller ──► CourseOffering ──► in-memory state (guarded by one RLock)
                  enroll / drop / upsert_learner      _completed, _enrolled, _waitlist
                  snapshot / is_eligible
```

## 2. Data model

| Field | Type | Meaning |
|---|---|---|
| `capacity` | int >= 1 | Seat limit (default 5) |
| `prerequisites` | frozenset[str] | Course ids a learner must have completed (normalised to lower case) |
| `_completed` | dict[learner_id, frozenset[str]] | The learners the service knows, with completed courses |
| `_enrolled` | list[learner_id] | Seat holders, in enrollment order |
| `_waitlist` | list[learner_id] | Queue, oldest first |

API results are a `Result(status, message, promoted)`; `status` is an enum, so callers never
parse messages. `ok` is true only when state changed as requested.

## 3. Assumptions

**Prerequisite rule.** A learner is eligible iff `prerequisites ⊆ completed courses`.
An offering with no prerequisites accepts everyone. Matching is case-insensitive on course
ids; learner ids are trimmed but case-sensitive.

**Waitlist policy for ineligible learners (the assessment asks for this explicitly):**

1. *At request time* an ineligible learner is **rejected** (`REJECTED_INELIGIBLE`), whether or not
   the course is full. They are never enrolled or waitlisted.
2. *At promotion time* eligibility is **re-checked**. An ineligible learner at the front of the
   queue is **skipped but retained**: they keep their position, and the earliest *eligible*
   learner behind them is promoted.
3. If nobody waiting is eligible, the seat stays open. When a retained learner's data later
   changes so they become eligible (`upsert_learner`), they are promoted automatically, still
   ahead of later joiners.

*Why retain rather than remove:* eligibility is data that can change (a prerequisite is recorded
late or corrected). Removing someone for a transient condition silently costs them their place;
retaining costs only a stale queue entry, which the learner or an admin can remove with `drop`.

**Other rules.** Dropping a waitlisted learner just removes them from the queue (no seat opens).
A learner who dropped can re-join, at the back. Already-enrolled learners are not evicted if their
eligibility later changes.

## 4. Invariants (enforced after every command; asserted by `check_invariants`)

1. `len(enrolled) <= capacity`.
2. No learner appears twice, and none is both enrolled and waitlisted.
3. Either all seats are taken, or no waitlisted learner is eligible
   (seats never sit idle while an eligible learner waits).
4. Promotion order is queue order among eligible learners (FIFO).
5. Rejected, invalid and repeated requests leave state unchanged.

## 5. Command behaviour

| Command | Outcome |
|---|---|
| `enroll` | invalid id → `INVALID_REQUEST`; unknown → `UNKNOWN_LEARNER`; already in → `ALREADY_ENROLLED` / `ALREADY_WAITLISTED`; ineligible → `REJECTED_INELIGIBLE` (lists missing prerequisites); seat free → `ENROLLED`; else `WAITLISTED` (with position) |
| `drop` | enrolled → `DROPPED`, then fill open seats from the queue (`promoted` lists them); waitlisted → `REMOVED_FROM_WAITLIST`; neither → `NOT_REGISTERED`; invalid/unknown as above |
| `upsert_learner` | create/replace completed courses, then fill any open seats |

A repeated drop returns `NOT_REGISTERED` and promotes nobody, so a double-click or retry cannot
promote two learners for one seat.

## 6. Concurrency and persistence

One `threading.RLock` guards every command and query. Each command is a single critical section
that does its check, the state change and the promotion together, so two callers cannot both
see "one seat left", and a duplicate drop cannot promote twice. This is the simplest correct
choice for a single offering: contention is not a concern at this scale.

State is in memory only, so it is lost on restart and the lock is per process. A durable
version would keep the same rules in one database transaction (`SELECT ... FOR UPDATE` on the
offering row, plus unique constraints on `(offering, learner)`).

## 7. Key tradeoffs

- **List instead of `deque` for the waitlist:** promotion must skip and retain entries in the
  middle, and `drop` must remove from the middle. O(n) operations are fine for a bounded queue.
- **Eligibility re-checked at promotion** costs one set comparison per skipped learner, in
  exchange for never promoting a learner who no longer qualifies.
- **No policy engine:** one hard-coded prerequisite rule and one retain policy, as the scope requires.
