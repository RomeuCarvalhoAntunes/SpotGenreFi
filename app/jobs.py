"""Sinais de parada cooperativa e controle de frequência por fonte."""

import threading
import time


class OperationStopped(Exception):
    pass


class SourceStopped(Exception):
    pass


def check_stop(event):
    if event.is_set():
        raise OperationStopped()


class RequestGate:
    def __init__(self, interval):
        self.interval = interval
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
