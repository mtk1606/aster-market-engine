"""Preferred epoll NAPI busy polling. See docs/fullbusy_understanding.md."""

import fcntl
import platform
import select
import socket
import struct

import napi

# Linux x86-64 _IOW/_IOR(0x8a, 1/2, struct epoll_params).
SET_PARAMS, GET_PARAMS = 0x40088A01, 0x80088A02
PARAMS = struct.pack("=IHBB", 1000, 64, 1, 0)
INCOMING_ID = getattr(socket, "SO_INCOMING_NAPI_ID", 56)


def configure(ep):
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise ValueError("fullbusy requires Linux x86-64")
    try:
        fcntl.ioctl(ep.fileno(), SET_PARAMS, PARAMS)
        actual = fcntl.ioctl(ep.fileno(), GET_PARAMS, bytes(8))
    except OSError as exc:
        raise ValueError(f"fullbusy epoll parameter ioctl failed: {exc}") from exc
    if actual != PARAMS:
        raise ValueError("fullbusy epoll parameter readback mismatch")


class FullBusy:
    def __init__(self, device, sockets):
        self.device = device
        self.sockets = {s.fileno(): s for s in sockets}
        self.roles = dict(zip(sockets, ("data", "repair")))
        self.observed = {}
        self.settings = None
        self.epoll_verified = False
        self.exit_verified = False
        self.ep = None
        self.napi_id = None

    def __enter__(self):
        self.ep = select.epoll()
        try:
            configure(self.ep)
            self.epoll_verified = True
            self.napi_id, self.settings = napi.read(self.device)
            if self.settings != napi.FULLBUSY:
                raise ValueError(f"expected NAPI settings {napi.FULLBUSY}, got {self.settings}")
            for sock in self.sockets.values():
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE,
                                self.device.encode() + b"\0")
                sock.setblocking(False)
                self.ep.register(sock, select.EPOLLIN)
        except (ValueError, OSError) as exc:
            self.ep.close()
            raise ValueError(f"fullbusy setup failed: {exc}") from exc
        return self

    def wait(self):
        return [self.sockets[fd] for fd, _ in self.ep.poll(0.001)]

    def check_id(self, sock):
        actual = sock.getsockopt(socket.SOL_SOCKET, INCOMING_ID)
        self.observed[sock] = actual
        if actual != self.napi_id:
            raise ValueError(f"fullbusy {self.roles[sock]} expected NAPI ID "
                             f"{self.napi_id}, got {actual}")

    def observe(self, sock):
        if sock not in self.observed:
            self.check_id(sock)

    def evidence(self):
        return dict(device=self.device, epoll_verified=self.epoll_verified,
                    napi_settings=self.settings, exit_verified=self.exit_verified,
                    socket_napi_ids={role: self.observed.get(sock)
                                     for sock, role in self.roles.items()})

    def __exit__(self, kind, exc, traceback):
        self.ep.close()
        if kind is None:
            for sock in tuple(self.observed):
                self.check_id(sock)
            if napi.read(self.device) != (self.napi_id, napi.FULLBUSY):
                raise ValueError("fullbusy NAPI configuration changed during replay")
            self.exit_verified = True
