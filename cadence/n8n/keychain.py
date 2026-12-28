"""Mac login Keychain storage for unattended Cadence worker credentials."""
from ctypes import CDLL, byref, c_uint32, c_void_p, string_at
import json


def credentials(project, save=None):
    # Use the native Security API to keep secrets out of argv and environment.
    security = CDLL("/System/Library/Frameworks/Security.framework/Security")
    service = b"cadence.daily-brief"
    account = project.encode("ascii")
    fields = (None, len(service), service, len(account), account)
    size, data, item = c_uint32(), c_void_p(), c_void_p()
    status = security.SecKeychainFindGenericPassword(
        *fields, byref(size), byref(data), byref(item))
    if status not in (0, -25300):
        raise RuntimeError(f"Keychain lookup failed ({status})")
    try:
        if save is None:
            if status:
                raise RuntimeError("Run the Keychain setup in Terminal first")
            return json.loads(string_at(data, size.value))
        payload = json.dumps(save).encode()
        if status == -25300:
            result = security.SecKeychainAddGenericPassword(*fields, len(payload), payload, None)
        else:
            result = security.SecKeychainItemModifyAttributesAndData(item, None, len(payload), payload)
        if result:
            raise RuntimeError(f"Keychain save failed ({result})")
    finally:
        if data:
            security.SecKeychainItemFreeContent(None, data)
        if item:
            CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation").CFRelease(item)
