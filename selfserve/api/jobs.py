"""jobs.py - small things to try again later, in one background thread (stdlib only).

later(key, fn, delays) runs fn() after the first delay; while it answers False (or raises)
it is tried again after each following delay, then dropped. A key that is already waiting
is not added twice. Everything here is lost on a restart, so it is only for work that has a
second way to happen (the buyer's own visit, Square's repeated webhooks, the daily sweep).
"""
import heapq
import itertools
import sys
import threading
import time

MAX_JOBS = 500
_cv = threading.Condition()
_heap = []                     # (due, n, key, fn, delays left)
_keys = set()
_n = itertools.count()
_thread = None


def later(key, fn, delays):
    """True when the job is waiting (now or already), False when the list is full."""
    delays = list(delays)
    if not delays:
        return False
    with _cv:
        if key in _keys:
            return True
        if len(_keys) >= MAX_JOBS:
            sys.stderr.write("jobs: list full, one dropped\n")
            return False
        _push(key, fn, delays)
        _start()
        _cv.notify()
    return True


def waiting(key):
    with _cv:
        return key in _keys


def clear():
    """Tests only."""
    with _cv:
        _heap.clear()
        _keys.clear()


def _push(key, fn, delays):
    _keys.add(key)
    heapq.heappush(_heap, (time.monotonic() + delays[0], next(_n), key, fn, delays[1:]))


def _start():
    global _thread
    if _thread is None or not _thread.is_alive():
        _thread = threading.Thread(target=_work, daemon=True, name="apex-jobs")
        _thread.start()


def _work():
    while True:
        with _cv:
            while not _heap or _heap[0][0] > time.monotonic():
                _cv.wait(None if not _heap else max(0.01, _heap[0][0] - time.monotonic()))
            _, _, key, fn, left = heapq.heappop(_heap)
        try:
            done = fn() is not False
        except Exception as e:
            sys.stderr.write(f"jobs: {type(e).__name__}\n")
            done = False
        with _cv:
            if key in _keys:           # not cleared meanwhile
                _keys.discard(key)
                if not done and left:
                    _push(key, fn, left)
