"""jobs.py - small things to try again later, in background threads (stdlib only).

later(key, fn, delays) runs fn() after the first delay; while it answers False (or raises)
it is tried again after each following delay, then dropped. A key that is already waiting
is not added twice. Everything here is lost on a restart, so it is only for work that has a
second way to happen (the buyer's own visit, Square's repeated webhooks, the sweep).

Jobs run in lanes, one thread each, so a mail server or a storage that hangs can't hold up money:
use lane="mail" for anything that talks to the mail server, lane="store" for the storage.
"""
import heapq
import itertools
import sys
import threading
import time

MAX_JOBS = 500                 # per lane
_n = itertools.count()


class _Lane:
    def __init__(self, name):
        self.name = name
        self.cv = threading.Condition()
        self.heap = []                     # (due, n, key, fn, delays left)
        self.keys = set()
        self.thread = None

    def later(self, key, fn, delays):
        delays = list(delays)
        if not delays:
            return False
        with self.cv:
            if key in self.keys:
                return True
            if len(self.keys) >= MAX_JOBS:
                sys.stderr.write("jobs: list full, one dropped\n")
                return False
            self._push(key, fn, delays)
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._work, daemon=True, name="apex-jobs-" + self.name)
                try:
                    self.thread.start()
                except RuntimeError:       # no more threads just now: the next job tries again
                    self.thread = None
            self.cv.notify()
        return True

    def _push(self, key, fn, delays):
        self.keys.add(key)
        heapq.heappush(self.heap, (time.monotonic() + delays[0], next(_n), key, fn, delays[1:]))

    def _work(self):
        while True:
            with self.cv:
                while not self.heap or self.heap[0][0] > time.monotonic():
                    self.cv.wait(None if not self.heap else max(0.01, self.heap[0][0] - time.monotonic()))
                _, _, key, fn, left = heapq.heappop(self.heap)
            try:
                done = fn() is not False
            except Exception as e:
                sys.stderr.write(f"jobs: {type(e).__name__}\n")
                done = False
            with self.cv:
                if key in self.keys:       # not cleared meanwhile
                    self.keys.discard(key)
                    if not done and left:
                        self._push(key, fn, left)


_lanes = {name: _Lane(name) for name in ("money", "mail", "store")}


def later(key, fn, delays, lane="money"):
    """True when the job is waiting (now or already), False when the list is full."""
    return _lanes[lane].later(key, fn, delays)


def waiting(key):
    return any(key in x.keys for x in _lanes.values())


def clear():
    """Tests only."""
    for x in _lanes.values():
        with x.cv:
            x.heap.clear()
            x.keys.clear()
