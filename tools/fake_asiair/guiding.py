"""The guiding event stream an ASIAIR serves on port 4400 (PHD2's event protocol), pretend.

What it sends follows /run/asiair-state, which `asiair` (asiair.py) sets:
  guiding   StartGuiding, then a GuideStep every 2 s (the plan is running)
  finished  GuidingStopped and LoopingExposuresStopped once (the plan has ended), then quiet
  idle      nothing but the connection (no plan)
Like an ASIAIR, it never needs anything from the client, and drops clients that go away.
"""
import json
import socket
import threading
import time

STATE = "/run/asiair-state"


def state() -> str:
    try:
        return open(STATE).read().strip()
    except OSError:
        return "idle"


def send(c, event, **kw):
    msg = {"Event": event, "Timestamp": time.time(), "Host": "ASIAIR", "Inst": 1, **kw}
    c.sendall((json.dumps(msg) + "\r\n").encode())


def client(c):
    try:
        send(c, "Version", PHDVersion="ASI AIR guider", MsgVersion=1)
        last = None
        frame = 0
        while True:
            now = state()
            if now != last:
                if now == "guiding":
                    send(c, "LoopingExposures", Frame=0)
                    send(c, "StartGuiding")
                elif now == "finished" and last == "guiding":
                    send(c, "GuidingStopped")
                    send(c, "LoopingExposuresStopped")
                last = now
            if now == "guiding":
                frame += 1
                send(c, "GuideStep", Frame=frame, RADistanceRaw=0.3, DECDistanceRaw=-0.2,
                     IsDither=False, IsSettle=False)
            time.sleep(2)
    except OSError:
        pass
    finally:
        c.close()


def main():
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("0.0.0.0", 4400))
    s.listen()
    while True:
        c, _ = s.accept()
        threading.Thread(target=client, args=(c,), daemon=True).start()


if __name__ == "__main__":
    main()
