"""Small, per-process safety limits for the read-only QA service."""
from collections import Counter
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Event, Lock, Thread
from time import monotonic


@dataclass(frozen=True)
class Limits:
    capacity: int = 2
    turn: float = 35.0
    local: float = 12.0
    search: float = 9.0
    tool: float = 6.0
    embedding: float = 5.0
    planner: float = 8.0
    selection_reserve: float = 6.0
    finish_reserve: float = 0.6
    failures: int = 3
    cooldown: float = 30.0


class Busy(Exception):
    pass


class Expired(TimeoutError):
    def __init__(self, tool=None):
        self.tool = tool


class Circuit:
    """One probe after cooldown. A late success cannot close a newer outage."""
    def __init__(self, limits, clock):
        self.limits, self.clock = limits, clock
        self.lock = Lock()
        self.failures = self.generation = 0
        self.until = None
        self.probing = False

    def enter(self):
        with self.lock:
            if self.until is not None:
                if self.clock() < self.until or self.probing:
                    return None
                self.probing = True
            return self.generation

    def leave(self, generation, *, failed):
        with self.lock:
            if generation != self.generation:
                return
            if failed:
                self.failures += 1
                if self.probing or self.failures >= self.limits.failures:
                    self.generation += 1
                    self.until = self.clock() + self.limits.cooldown
            else:
                self.failures = 0
                self.until = None
            self.probing = False

    def snapshot(self):
        with self.lock:
            left = 0 if self.until is None else max(0, self.until-self.clock())
            return dict(state="closed" if self.until is None else "open" if left else "half_open",
                        consecutive_failures=self.failures, retry_in_ms=int(left*1000))


class Budget:
    """Shared by the model, tools and outer request. Only the caller may commit a turn."""
    def __init__(self, runtime, seconds):
        self.runtime, self.limits = runtime, runtime.limits
        self.started = runtime.clock()
        self.deadline = self.started + seconds
        self.cancelled = Event()
        self.changed = Event()
        self.running_tool = self.expired_tool = None
        self.future = None
        self.retried = False

    def remaining(self):
        span = self.running_tool
        end = min(self.deadline,span[1]) if span else self.deadline
        return 0.0 if self.cancelled.is_set() else max(0, end-self.runtime.clock())

    def elapsed_ms(self):
        return round(1000*(self.runtime.clock()-self.started),2)

    @contextmanager
    def tool(self, name):
        self.check()
        seconds = self.limits.search if name=="search_clauses" else self.limits.tool
        stop = self.runtime.clock()+seconds
        self.running_tool = (name,stop)
        self.changed.set()
        try:
            yield
        finally:
            if stop < self.deadline and self.runtime.clock()>=stop:
                self.expired_tool = name
                self.cancelled.set()
            self.running_tool = None
            self.changed.set()

    def check(self):
        if not self.remaining():
            raise Expired(self.expired_tool)

    def allowance(self, stage, default):
        limit = {"embedding":self.limits.embedding, "agent":self.limits.planner}.get(stage, default)
        reserve = self.limits.finish_reserve
        if stage == "agent":
            reserve += self.limits.selection_reserve
        return max(0, min(default, limit, self.remaining()-reserve))

    def execute(self, work):
        # Native database calls cannot always be interrupted. Bound the caller's
        # wait, keep the worker counted, and never give it access to store.advance.
        if self.future is not None:
            raise RuntimeError("Only one worker per ticket")
        self.check()
        result = Future()

        def run():
            try:
                result.set_result(work())
            except BaseException as exc:
                result.set_exception(exc)
            finally:
                self.changed.set()

        Thread(target=run, daemon=True, name="qa-read").start()
        self.future = result
        # A single waiting caller also enforces the shorter deadline of the
        # current tool. No nested executor or unbounded pool on repeated stalls.
        while True:
            self.changed.clear()
            span = self.running_tool
            end = min(self.deadline,span[1]) if span else self.deadline
            left = end-self.runtime.clock()
            if left <= 0 or self.cancelled.is_set():
                self.cancelled.set()
                self.runtime.count("deadline")
                tool = span[0] if span and span[1]<self.deadline else self.expired_tool
                raise Expired(tool)
            if result.done():
                break
            self.changed.wait(left)
        return result.result()


class Runtime:
    def __init__(self, limits=Limits(), *, clock=monotonic):
        self.limits, self.clock = limits, clock
        self.circuits = {name:Circuit(limits,clock) for name in ("chat","embedding","graph")}
        self.lock = Lock()
        self.sessions = set()
        self.active = self.detached = 0
        self.counts = Counter()

    def count(self, name):
        with self.lock:
            self.counts[name] += 1

    def _retire(self, _):
        with self.lock:
            self.active -= 1
            self.detached -= 1

    @contextmanager
    def admit(self, key=None, *, online=True):
        with self.lock:
            if key in self.sessions or self.active >= self.limits.capacity:
                self.counts["busy"] += 1
                raise Busy
            self.counts["admitted"] += 1
            self.active += 1
            if key is not None:
                self.sessions.add(key)
        ticket = Budget(self, self.limits.turn if online else self.limits.local)
        try:
            yield ticket
        finally:
            ticket.cancelled.set()
            with self.lock:
                self.sessions.discard(key)
                pending = ticket.future is not None and not ticket.future.done()
                if pending:
                    self.detached += 1
                else:
                    self.active -= 1
            if pending:
                # add_done_callback also runs if the worker finished in this gap.
                ticket.future.add_done_callback(self._retire)

    def snapshot(self):
        # No requests, tokens, exception text, IDs or conversation data.
        with self.lock:
            data = dict(active=self.active, capacity=self.limits.capacity, detached=self.detached,
                        accepting=self.active < self.limits.capacity,
                        turn_ms=int(self.limits.turn*1000), counts=dict(self.counts))
        data["circuits"] = {k:c.snapshot() for k,c in self.circuits.items()}
        return data
