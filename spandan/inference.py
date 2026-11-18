"""Share one local inference slot between the case worker and interactive requests."""

from functools import wraps
from threading import Lock


_inference_slot = Lock()


def serialized_inference(func):
    @wraps(func)
    def run(*args, **kwargs):
        with _inference_slot:
            return func(*args, **kwargs)
    return run
