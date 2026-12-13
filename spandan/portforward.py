"""Loopback port gateway for Docker (Phase 1, O5).

    python -m spandan.portforward            # listens on 0.0.0.0:8765, forwards to spandan:8765

Docker publishes a port only from a container on a network with a route out, so the app itself cannot both have no
route out and be reachable from the host. The compose file therefore keeps the app on internal networks only and
runs this forwarder, from the same image, as the one container on the published network. It reads no case data
and opens one kind of connection: to the app's port, by its fixed service name. Everything else is refused.

Settings: SPANDAN_FORWARD_LISTEN (default 0.0.0.0:8765), SPANDAN_FORWARD_TARGET (default spandan:8765).
"""

import asyncio
import os


def _split(value):
    host, _, port = value.rpartition(':')
    return host, int(port)


LISTEN = _split(os.environ.get('SPANDAN_FORWARD_LISTEN', '0.0.0.0:8765'))
TARGET = _split(os.environ.get('SPANDAN_FORWARD_TARGET', 'spandan:8765'))


async def _pipe(reader, writer):
    """Copy one direction; on end of stream pass the half-close on, so the other direction can still finish."""
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
        if writer.can_write_eof():
            writer.write_eof()
    except (ConnectionError, asyncio.CancelledError):
        pass


async def _handle(client_reader, client_writer):
    try:
        app_reader, app_writer = await asyncio.wait_for(asyncio.open_connection(*TARGET), timeout=10)
    except (OSError, asyncio.TimeoutError):
        client_writer.close()
        return
    try:
        await asyncio.gather(_pipe(client_reader, app_writer), _pipe(app_reader, client_writer))
    finally:
        for writer in (app_writer, client_writer):
            try:
                writer.close()
            except Exception:
                pass


async def main():
    server = await asyncio.start_server(_handle, *LISTEN)
    print(f'  Port gateway: {LISTEN[0]}:{LISTEN[1]} -> {TARGET[0]}:{TARGET[1]}', flush=True)
    async with server:
        await server.serve_forever()


if __name__ == '__main__':
    asyncio.run(main())
