"""Linux netdev generic netlink subset for reading/restoring per-NAPI settings."""

import os
import socket
import struct

# include/uapi/linux/netdev.h (v6.13), linux/genetlink.h and linux/netlink.h
NAPI_GET, NAPI_SET = 11, 14
IFINDEX, ID, DEFER, GRO, SUSPEND = 1, 2, 5, 6, 7
FULLBUSY = (100, 5_000_000, 0)


def attr(key, value):
    if isinstance(value, int):
        value = struct.pack("=I" if value <= 0xffffffff else "=Q", value)
    return struct.pack("=HH", 4 + len(value), key) + value + bytes(-len(value) % 4)


def attributes(data):
    result = {}
    while data:
        if len(data) < 4:
            raise ValueError("short netlink attribute")
        size, key = struct.unpack_from("=HH", data)
        if size < 4 or size > len(data):
            raise ValueError("bad netlink attribute length")
        result[key] = int.from_bytes(data[4:size], "little")
        data = data[(size + 3) & ~3:]
    return result


def request(family, cmd, payload, flags=0):
    # New socket per transaction. Only accept kernel replies to our sequence.
    with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 16) as sock:
        sock.settimeout(3)
        header = struct.pack("=IHHIIBBH", 20 + len(payload), family,
                             1 | flags, 1, 0, cmd, 1, 0)
        sock.sendto(header + payload, (0, 0))
        rows = []
        while True:
            data, _, status, origin = sock.recvmsg(65536)
            if origin[0] or status & socket.MSG_TRUNC:
                raise ValueError("unexpected or truncated netlink response")
            while data:
                if len(data) < 16:
                    raise ValueError("short netlink response")
                size, kind, opts, seq, _ = struct.unpack_from("=IHHII", data)
                if seq != 1 or size < 16 or size > len(data) or opts & 16:
                    raise ValueError("invalid or interrupted NAPI dump")
                body, data = data[16:size], data[(size + 3) & ~3:]
                if kind in (2, 3):  # NLMSG_ERROR (including ACK), NLMSG_DONE
                    if len(body) < 4:
                        raise ValueError("missing netlink status")
                    code = -struct.unpack_from("=i", body)[0]
                    if code:
                        raise OSError(code, os.strerror(code))
                    return rows
                if kind != family or len(body) < 4:
                    raise ValueError("unexpected generic netlink reply")
                rows.append(attributes(body[4:]))
                if not opts & 2:  # NLM_F_MULTI
                    return rows


def family_id():
    rows = request(16, 3, attr(2, b"netdev\0"))
    if not rows or not rows[0].get(1):
        raise ValueError("netdev family unavailable")
    return rows[0][1]


def read(device):
    index = socket.if_nametoindex(device)
    rows = request(family_id(), NAPI_GET, attr(IFINDEX, index), 0x300)
    if len(rows) != 1:
        raise ValueError(f"{device}: require exactly one NAPI instance, found {len(rows)}")
    row = rows[0]
    if row.get(IFINDEX) != index or not row.get(ID):
        raise ValueError("missing NAPI identity")
    try:
        return row[ID], (row[DEFER], row[GRO], row[SUSPEND])
    except KeyError as exc:
        raise ValueError("kernel lacks per-NAPI IRQ controls") from exc


def apply(device, napi_id, values):
    if read(device)[0] != napi_id:
        raise ValueError("NAPI identity changed")
    payload = attr(ID, napi_id) + attr(DEFER, values[0]) + attr(GRO, values[1]) + attr(SUSPEND, values[2])
    request(family_id(), NAPI_SET, payload, 4)  # NLM_F_ACK
    if read(device) != (napi_id, tuple(values)):
        raise ValueError("NAPI settings failed readback")
