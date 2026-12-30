"""Temporary Mac idle sleep protection for one brief worker."""
from contextlib import contextmanager
import os
import subprocess
import sys


@contextmanager
def keep_awake():
    """Allow display sleep and release on worker death or after one hour."""
    if sys.platform != "darwin":
        yield
        return
    try:
        assertion = subprocess.Popen(
            ["/usr/bin/caffeinate", "-i", "-t", "3600", "-w", str(os.getpid())],
        )
    except OSError:
        print("Could not prevent idle sleep. Continuing the brief.")
        assertion = None
    try:
        yield
    finally:
        if assertion is not None:
            _release(assertion)


def _release(assertion):
    try:
        assertion.terminate()
        try:
            assertion.wait(timeout=2)
        except subprocess.TimeoutExpired:
            assertion.kill()
            assertion.wait(timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        print("Could not confirm release of the idle sleep assertion.")
