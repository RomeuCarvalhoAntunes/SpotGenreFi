"""Sinais de parada cooperativa e controle de frequência por fonte."""

import threading
import time


class OperationStopped(Exception):
    pass


class SourceStopped(Exception):
    pass


class SourceStopGroup:
    """Une paradas de etapas da mesma fonte, sem pausar serviços independentes."""

    def __init__(self, *events):
        self.events = [event for event in events if event is not None]

    def is_set(self):
        return any(event.is_set() for event in self.events)


def check_stop(event):
    if event.is_set():
        raise OperationStopped()


class RequestGate:
    def __init__(self, interval):
        self.base_interval = interval
        self.interval = interval
        self.successes = 0
        self.next_request = 0.0
        self.lock = threading.Lock()

    def wait(self, event, source_event=None, report=None):
        with self.lock:
            notified = False
            while True:
                check_stop(event)
                if source_event and source_event.is_set():
                    raise SourceStopped()
                delay = self.next_request - time.monotonic()
                if delay <= 0:
                    self.next_request = time.monotonic() + self.interval
                    return
                if report and not notified:
                    report("waiting", f"Aguardando intervalo da fonte ({delay:.1f}s).")
                    notified = True
                event.wait(min(delay, 0.1))

    def defer(self, seconds):
        with self.lock:
            self.next_request = max(self.next_request, time.monotonic() + seconds)

    def penalize(self):
        with self.lock:
            self.successes = 0
            self.interval = min(10, self.interval * 2)
            self.next_request = max(self.next_request, time.monotonic() + self.interval)

    def recovered(self):
        with self.lock:
            self.successes += 1
            if self.successes >= 5:
                self.interval = max(self.base_interval, self.interval * 0.8)
                self.successes = 0
