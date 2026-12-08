"""Tiny interactive prototype:  python -m course_waitlist.cli"""
from __future__ import annotations

import cmd
import shlex

from .service import CourseOffering


class Shell(cmd.Cmd):
    intro = ("Course waitlist prototype. Commands: learner <id> [completed...], "
             "enroll <id>, drop <id>, status, quit")
    prompt = "> "

    def __init__(self, offering: CourseOffering):
        super().__init__()
        self.offering = offering

    def _show(self, result):
        print(f"[{result.status.value}] {result.message}")

    def do_learner(self, line):
        """learner <id> [completed course ...]"""
        parts = shlex.split(line)
        if not parts:
            print("usage: learner <id> [completed course ...]")
            return
        self._show(self.offering.upsert_learner(parts[0], parts[1:]))

    def do_enroll(self, line):
        """enroll <id>"""
        self._show(self.offering.enroll(line))

    def do_drop(self, line):
        """drop <id>"""
        self._show(self.offering.drop(line))

    def do_status(self, _):
        """Show enrolled learners and the waitlist."""
        s = self.offering.snapshot()
        print(f"Enrolled ({len(s.enrolled)}/{s.capacity}): {list(s.enrolled)}")
        print(f"Waitlist: {list(s.waitlist)}")

    def do_quit(self, _):
        """Exit."""
        return True

    do_EOF = do_quit


if __name__ == "__main__":
    Shell(CourseOffering("PY101", capacity=5, prerequisites=["intro-programming"])).cmdloop()
