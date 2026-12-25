"""Save and restore one dedicated device's per-NAPI values across shell sessions."""

import argparse
import json
import os
import select
import socket
from pathlib import Path

import fullbusy
import napi


def change(action, device, directory=Path("/run")):
    # Restoring host settings must work even when epoll configuration fails.
    if action != "restore":
        with select.epoll() as ep:
            fullbusy.configure(ep)
    index = socket.if_nametoindex(device)
    path = directory / f"aster-napi-{index}.json"
    identity, current = napi.read(device)
    if action == "show":
        print(json.dumps(dict(device=device, napi_id=identity, settings=current)))
        return
    if action == "setup":
        with path.open("x") as out:
            json.dump(dict(device=device, napi_id=identity, settings=current), out)
            out.flush()
            os.fsync(out.fileno())
        try:
            napi.apply(device, identity, napi.FULLBUSY)
        except (OSError, ValueError):
            # Retain the snapshot if the rollback itself fails.
            napi.apply(device, identity, current)
            path.unlink()
            raise
    else:
        saved = json.loads(path.read_text())
        if saved["device"] != device or saved["napi_id"] != identity:
            raise ValueError("device or NAPI changed, refusing stale restore")
        if current not in (napi.FULLBUSY, tuple(saved["settings"])):
            raise ValueError("settings changed independently, refusing overwrite")
        if current != tuple(saved["settings"]):
            napi.apply(device, identity, saved["settings"])
        path.unlink()
    print(f"{device} NAPI {identity}: {action} verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("show", "setup", "restore"))
    parser.add_argument("device")
    args = parser.parse_args()
    try:
        change(args.action, args.device)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{args.action} failed: {exc}\n")
