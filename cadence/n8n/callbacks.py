"""Notify a waiting local n8n action after its result has been saved."""
import http.client
import json
import re
import time


def _post(port, path, payload):
    # Direct connection avoids ambient proxies and automatic redirect handling.
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=45)
    try:
        client.request("POST", path, json.dumps(payload), {"Content-Type": "application/json"})
        return client.getresponse().status
    finally:
        client.close()


def _callback(base, url):
    local = re.fullmatch(r"http://127\.0\.0\.1:([0-9]{1,5})", base)
    path = url.removeprefix(base)
    match = re.fullmatch(
        r"/webhook-waiting/([0-9]+)(?:/[A-Za-z0-9_-]+)?(?:\?signature=[0-9a-f]{64})?", path)
    if not local or not url.startswith(base) or not match:
        raise ValueError("Invalid local callback")
    return int(local[1]), path, match[1]


def callback_execution_id(base, url):
    return _callback(base, url)[2]


def notify(base, url, payload, *, send=_post, sleep=time.sleep):
    port, path, _ = _callback(base, url)
    # Allow the n8n Wait node to register its webhook before the first POST.
    for delay in (0.2, 0.25, 0.5, 1):
        sleep(delay)
        try:
            if 200 <= send(port, path, payload) < 300:
                return True
        except (OSError, http.client.HTTPException):
            continue
    return False
