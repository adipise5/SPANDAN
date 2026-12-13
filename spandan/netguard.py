"""Runtime network policy (O5, Phase 1): the running app talks only to loopback and to an allow-listed local model host.

Two layers:

1. `check_model_url(url)` refuses a model-server URL whose host is not loopback and not named in
   SPANDAN_ALLOWED_MODEL_HOSTS (comma separated; Docker sets it to the `ollama` service on an internal network).
   LocalModels calls it at start-up, so a mistyped or hostile SPANDAN_OLLAMA_URL stops the app instead of sending
   case text off the machine.
2. `install()` wraps socket connect so that every outbound TCP/UDP connection from this process must go to loopback
   or to an address that an allow-listed host resolved to when the guard was installed. Anything else raises
   EgressBlocked. `python -m spandan` installs it by default (SPANDAN_EGRESS_GUARD=0 turns it off for debugging only).

The one-off model download (spandan.setup_models) is a separate process and does not install the guard.
"""

import ipaddress
import os
import socket
import threading
from urllib.parse import urlparse

LOOPBACK_NAMES = {'localhost', 'localhost.localdomain', 'ip6-localhost'}
_lock = threading.Lock()
_original = {}
_allowed_ips = set()
blocked = []  # (host, port) attempts refused since install(), for tests and the status page


class EgressBlocked(ConnectionRefusedError):
    """An outbound connection that the runtime network policy does not allow."""


def allowed_hosts():
    raw = os.environ.get('SPANDAN_ALLOWED_MODEL_HOSTS', '')
    return {host.strip().lower() for host in raw.split(',') if host.strip()}


def is_loopback(host):
    host = (host or '').strip('[]').lower()
    if host in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_model_url(url):
    """Return the URL if its host is loopback or allow-listed; raise ValueError otherwise."""
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise ValueError(f'The model server URL must be http(s)://host:port, got {url!r}.')
    if parsed.username or parsed.password:
        raise ValueError('The model server URL must not carry credentials.')
    host = parsed.hostname.lower()
    if is_loopback(host) or host in allowed_hosts():
        return url
    raise ValueError(f'Refusing model server host {host!r}: only loopback or SPANDAN_ALLOWED_MODEL_HOSTS '
                     f'({", ".join(sorted(allowed_hosts())) or "none set"}) may be used at runtime.')


def _resolve(host):
    try:
        return {info[4][0] for info in socket.getaddrinfo(host, None)}
    except OSError:
        return set()


def _address_allowed(address):
    if not isinstance(address, tuple) or not address:
        return True  # AF_UNIX paths and other non-IP families never leave the machine
    host = str(address[0])
    if is_loopback(host) or host in _allowed_ips:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False  # an unresolved name: refuse rather than resolve it here


def _guarded(name):
    original = _original[name]

    def connect(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _address_allowed(address):
            blocked.append(address[:2])
            raise EgressBlocked(f'SPANDAN runtime network policy blocked a connection to {address[0]}:{address[1]}.')
        return original(self, address)
    connect.__name__ = name
    return connect


def install(extra_hosts=()):
    """Install the guard (idempotent). Allow-listed host names are resolved once, now."""
    with _lock:
        _allowed_ips.clear()
        for host in {*allowed_hosts(), *extra_hosts}:
            _allowed_ips.update(_resolve(host))
        if not _original:
            for name in ('connect', 'connect_ex'):
                _original[name] = getattr(socket.socket, name)
                setattr(socket.socket, name, _guarded(name))
        blocked.clear()


def uninstall():
    with _lock:
        for name, original in _original.items():
            setattr(socket.socket, name, original)
        _original.clear()
        _allowed_ips.clear()


def installed():
    return bool(_original)
