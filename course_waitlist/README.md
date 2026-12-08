# Course Waitlist (one offering)

Enrollment, drop and FIFO waitlist promotion for a single course offering. Python 3.9+,
standard library only, in-memory store.

## Layout

```
course_waitlist/service.py   CourseOffering: rules, results, locking
course_waitlist/cli.py       tiny interactive prototype
tests/test_service.py        27 tests (capacity, duplicates, FIFO, prerequisites, invalid input, concurrency)
docs/DESIGN.md               design specification, assumptions, invariants
docs/AI_USE_RECORD.md        prompts, accept/edit/reject decisions, verification evidence
```

## Run the tests

```bash
cd course_waitlist
python -m unittest discover -s tests -t . -v
```

## Try it

```bash
python -m course_waitlist.cli
> learner alice intro-programming
> learner bob
> enroll alice
> enroll bob          # rejected: missing prerequisite
> status
```

The CLI offering has capacity 5 and prerequisite `intro-programming`.

Library use:

```python
from course_waitlist import CourseOffering

c = CourseOffering("PY101", capacity=5, prerequisites=["intro-programming"])
c.upsert_learner("alice", ["intro-programming"])
print(c.enroll("alice"))     # Result(status=<Status.ENROLLED...>)
print(c.drop("alice").promoted)
```

## Key assumptions (details in `docs/DESIGN.md`)

- Eligible = has completed **all** prerequisites (none required → everyone eligible).
- Ineligible at request time → rejected, never waitlisted.
- At promotion time, ineligible learners at the front are **skipped but keep their place**;
  the earliest eligible learner is promoted. A seat stays open if no one waiting is eligible,
  and is filled automatically if a waiting learner later becomes eligible.

## Limitations and follow-up risks

- **In-memory, single process.** State is lost on restart and the lock does not span processes;
  a real deployment needs a transaction/row lock and unique constraints.
- **Enrolled learners are not re-checked** if prerequisites change after they enrolled.
- **Retained ineligible learners can sit in the queue indefinitely**; there is no expiry,
  notification or admin view.
- **No notification of promotion**: callers must read `Result.promoted`.
- **Capacity is fixed** at construction; raising it later would need a call to the internal fill step.
- **O(n) waitlist operations** (list scan/remove): fine for a bounded course, not for huge queues.
- **Concurrency tests use a white-box seam** (`_SlowList`) to widen race windows, because
  CPython's GIL otherwise hides a missing lock; they are strong against lock removal but are
  not a proof of correctness for other designs.
- **Learner identity** is just a trimmed, case-sensitive string; there is no real identity or
  authorization model.
