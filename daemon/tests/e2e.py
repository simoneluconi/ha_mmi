#!/usr/bin/env python3
"""End-to-end tests for hamib (host build). Standard library only.

    python3 tests/e2e.py build/host/hamib        (run from the repo root)

Fakes: a Home Assistant "ha_mmi" endpoint (HTTPS push + WebSocket tunnel) using the
throw-away PKI in tests/certs, a DSITracer telnet stream, and a TCP echo server
standing in for the unit's sshd.
"""
import base64
import hashlib
import json
import os
import queue
import re
import shutil
import signal
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CERTS = os.path.join(ROOT, "tests", "certs")
FIX = os.path.join(ROOT, "tests", "fixtures")
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
TOKEN = "test-token-123"

FAILS = []
CHECKS = 0

# HAMIB_E2E_TIME_SCALE (default 1): scales the daemon timers that the config exposes in
# milliseconds (coalesce_ms, min_gap_ms, ignition_grace_ms) and the test waits tied to them,
# e.g. 0.25 for quick iteration. Timers that are fixed in the daemon or configured in whole
# seconds (DNS 2 s per try, final-push retry 5 s, settings poll 1 s, status write 2 s,
# keepalive_idle_s, first_push_delay_s ...) are not scaled: the daemon is not changed for tests.
SCALE = float(os.environ.get("HAMIB_E2E_TIME_SCALE", "1"))


def ms(v):
    """Scaled daemon timer in ms (config value)."""
    return max(50, int(v * SCALE))


def sc(v, floor=0.0):
    """Scaled test wait in seconds, never below floor."""
    return max(floor, v * SCALE)


def check(cond, what):
    global CHECKS
    CHECKS += 1
    if cond:
        print(f"  ok   {what}")
    else:
        print(f"  FAIL {what}")
        FAILS.append(what)
    return cond


def wait_for(pred, timeout, step=0.05):
    end = time.time() + timeout
    while time.time() < end:
        v = pred()
        if v:
            return v
        time.sleep(step)
    return pred()


# --------------------------------------------------------------------------- fake HA

class FakeHA:
    def __init__(self, chain, key, min_tls=None, max_tls=None):
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(os.path.join(CERTS, chain), os.path.join(CERTS, key))
        if min_tls:
            self.ctx.minimum_version = min_tls
        if max_tls:
            self.ctx.maximum_version = max_tls
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        self.pushes = []           # list of (headers, json, connection id)
        self.push_times = []       # time.time() of each entry in pushes
        self.attempts = 0          # push requests seen (any status)
        self.commands = []         # delivered with the next 2xx response
        self.mode = "ok"           # "ok" | "401" | "500"
        self.mode_after_cmds = None  # switch to this mode once commands were delivered
        self.conns = 0             # TLS connections accepted
        self.closed = {}           # connection id -> time the client side ended
        self.force_close = False   # answer with Connection: close
        self.drop_idle = False     # close kept connections silently 0.3 s after answering
        self.delay = 0.0           # seconds to wait before answering a push (push "in flight")
        self.tunnel_switch = False # like the HA switch: a fresh tunnel_open in every response
        self.tun_n = 0
        self.refuse = False        # drop every connection at accept (network not up yet)
        self.refused = 0
        self.handshake_errors = 0
        self.ws = None
        self.ws_headers = None
        self.ws_rx = queue.Queue()
        self.ws_closed = threading.Event()
        self.ws_close = None       # (code, reason) of the car's close frame
        self.ws_pause = False      # stop reading the WebSocket (HA side congested)
        self.ws_pongs = queue.Queue()
        self.ws_out = queue.Queue()
        # control socket (/api/ha_mmi/control): accepted like a current integration unless
        # control_mode is "404" (an integration without it)
        self.control_mode = "ok"
        self.ctl_attempts = 0      # upgrade requests on the control path (any answer)
        self.ctl_headers = None
        self.ctl_n = 0             # control connections accepted (101)
        self.ctl_up = None         # number of the connection that is up, None = none
        self.ctl_open_times = []   # time.time() of each accepted connection
        self.ctl_closed_times = []  # time.time() each connection ended
        self.ctl_close = None      # (code, reason) of the car's last close frame
        self.ctl_pings = 0         # pings from the car (answered with a pong)
        self.ctl_blackhole = None  # this connection stops reading/answering (still open)
        self.ctl_out = queue.Queue()
        self.delivered_at = {}     # command id -> time.time() of the response that carried it
        self.lock = threading.Lock()
        self.stop = False
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self):
        self.stop = True
        try:
            self.sock.close()
        except OSError:
            pass

    def _accept(self):
        while not self.stop:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            if self.refuse:  # "network down": drop the connection at once
                with self.lock:
                    self.refused += 1
                c.close()
                continue
            threading.Thread(target=self._conn, args=(c,), daemon=True).start()

    def _conn(self, raw):
        try:
            s = self.ctx.wrap_socket(raw, server_side=True)
        except (ssl.SSLError, OSError):
            with self.lock:
                self.handshake_errors += 1
            raw.close()
            return
        with self.lock:
            self.conns += 1
            cid = self.conns
        try:
            buf = b""
            while True:  # HTTP/1.1 keep-alive: several requests per connection
                while b"\r\n\r\n" not in buf:
                    d = s.recv(4096)
                    if not d:
                        return
                    buf += d
                head, buf = buf.split(b"\r\n\r\n", 1)
                lines = head.decode().split("\r\n")
                method, path, _ = lines[0].split(" ", 2)
                hdr = {}
                for l in lines[1:]:
                    k, v = l.split(":", 1)
                    hdr[k.strip().lower()] = v.strip()
                if method == "GET" and hdr.get("upgrade", "").lower() == "websocket":
                    return self._websocket(s, path, hdr, buf)
                n = int(hdr.get("content-length", "0"))
                while len(buf) < n:
                    d = s.recv(65536)
                    if not d:
                        return
                    buf += d
                body, buf = buf[:n], buf[n:]
                keep = hdr.get("connection", "").lower() == "keep-alive" and not self.force_close
                self._push(s, path, hdr, body, keep, cid)
                if not keep:
                    return
                if self.drop_idle:
                    time.sleep(0.3)
                    return
        except (OSError, ValueError, ssl.SSLError):
            pass
        finally:
            with self.lock:
                self.closed[cid] = time.time()
            try:
                s.close()
            except OSError:
                pass

    def _reply(self, s, status, obj, keep=False):
        body = json.dumps(obj).encode()
        reason = {200: "OK", 401: "Unauthorized", 404: "Not Found", 500: "Internal Server Error"}.get(status, "X")
        s.sendall(f"HTTP/1.1 {status} {reason}\r\nContent-Type: application/json\r\n"
                  f"Content-Length: {len(body)}\r\nConnection: {'keep-alive' if keep else 'close'}\r\n\r\n".encode()
                  + body)

    def _push(self, s, path, hdr, body, keep=False, cid=0):
        with self.lock:
            self.attempts += 1
        if path != "/api/ha_mmi/push":
            return self._reply(s, 404, {"ok": False, "error": "not found"}, keep)
        if self.mode == "401" or hdr.get("authorization") != "Bearer " + TOKEN:
            return self._reply(s, 401, {"ok": False, "error": "bad token"}, keep)
        if self.mode == "500":
            return self._reply(s, 500, {"ok": False, "error": "server error"}, keep)
        j = json.loads(body)
        with self.lock:
            self.pushes.append((hdr, j, cid))
            self.push_times.append(time.time())
            cmds, self.commands = self.commands, []
            for c in cmds:
                self.delivered_at.setdefault(c["id"], time.time())
            if cmds and self.mode_after_cmds:
                self.mode, self.mode_after_cmds = self.mode_after_cmds, None
            if self.tunnel_switch:
                self.tun_n += 1
                cmds = cmds + [{"id": f"tun{self.tun_n}", "type": "tunnel_open", "ttl_s": 120}]
        if self.delay:
            time.sleep(self.delay)
        self._reply(s, 200, {"ok": True, "commands": cmds}, keep)

    # ---- WebSocket (server side: unmasked frames out, masked frames in)
    def _websocket(self, s, path, hdr, rest):
        if path == "/api/ha_mmi/control":
            return self._control(s, hdr, rest)
        self.ws_headers = hdr
        if path != "/api/ha_mmi/tunnel" or hdr.get("authorization") != "Bearer " + TOKEN:
            s.sendall(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\n\r\n")
            return
        acc = base64.b64encode(hashlib.sha1((hdr["sec-websocket-key"] + GUID).encode()).digest()).decode()
        s.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   f"Sec-WebSocket-Accept: {acc}\r\n\r\n").encode())
        self.ws_closed.clear()
        self.ws_close = None
        self.ws_out = queue.Queue()
        self.ws = s
        buf = bytearray(rest)
        # One thread owns the SSL socket (OpenSSL objects are not safe for concurrent
        # read+write), and it never blocks in a send: like the real integration it keeps
        # reading while the car does not take data (else a bulk transfer deadlocks on
        # TCP backpressure in both directions). A send that times out is retried with
        # the very same buffer, as OpenSSL requires.
        pending = None
        try:
            done = False
            while not done:
                if pending is None and not self.ws_out.empty():
                    pending = self.ws_out.get()
                if pending is not None:
                    s.settimeout(0.02)
                    try:
                        n = s.send(pending)
                        pending = pending[n:] or None
                    except (socket.timeout, ssl.SSLWantWriteError, ssl.SSLWantReadError):
                        pass
                if self.ws_pause:  # "HA does not read": let the car's send side fill up
                    if pending is None:
                        time.sleep(0.02)
                    continue
                s.settimeout(0.001 if pending is not None else 0.02)
                try:
                    d = s.recv(65536)
                    if not d:
                        break
                    buf += d
                except (socket.timeout, ssl.SSLWantReadError):
                    pass
                while True:
                    fr = self._parse(buf)
                    if fr is None:
                        break
                    fin, op, masked, payload, used = fr
                    del buf[:used]
                    if not masked:
                        self.ws_rx.put(("error", "unmasked client frame"))
                    if op == 0x8:  # close: remember (code, reason), answer like aiohttp
                        code = struct.unpack(">H", payload[:2])[0] if len(payload) >= 2 else None
                        self.ws_close = (code, payload[2:].decode("utf-8", "replace"))
                        try:
                            s.settimeout(1)
                            s.sendall(bytes([0x88, len(payload[:2])]) + payload[:2])
                        except (OSError, ssl.SSLError):
                            pass
                        done = True
                        break
                    if op == 0xA:
                        self.ws_pongs.put(payload)
                    elif op == 0x2:
                        self.ws_rx.put((payload[0], struct.unpack(">H", payload[1:3])[0], payload[3:]))
        except (OSError, ssl.SSLError):
            pass
        self.ws = None
        self.ws_closed.set()

    # ---- control socket: HA sends pokes (text) and answers pings; one thread per connection
    def _control(self, s, hdr, rest):
        with self.lock:
            self.ctl_attempts += 1
            self.ctl_headers = hdr
        if hdr.get("authorization") != "Bearer " + TOKEN:
            s.sendall(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\n\r\n")
            return
        if self.control_mode == "404":  # like Home Assistant without the view
            s.sendall(b"HTTP/1.1 404 Not Found\r\nContent-Type: text/plain\r\nContent-Length: 14\r\n\r\n"
                      b"404: Not Found")
            return
        acc = base64.b64encode(hashlib.sha1((hdr["sec-websocket-key"] + GUID).encode()).digest()).decode()
        s.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   f"Sec-WebSocket-Accept: {acc}\r\n\r\n").encode())
        out = queue.Queue()
        with self.lock:
            self.ctl_n += 1
            me = self.ctl_n
            self.ctl_open_times.append(time.time())
            self.ctl_out = out
            self.ctl_up = me
        buf = bytearray(rest)
        try:
            done = False
            while not done and not self.stop:
                if self.ctl_blackhole == me:  # "dead": neither read nor answer, keep it open
                    time.sleep(0.05)
                    continue
                try:
                    item = out.get_nowait()
                except queue.Empty:
                    item = None
                if isinstance(item, tuple):  # ("close", reason): HA ends the connection
                    pl = struct.pack(">H", 1000) + item[1].encode()
                    s.settimeout(1)
                    s.sendall(bytes([0x88, len(pl)]) + pl)
                    end = time.time() + 1
                    while time.time() < end:  # the car's reply
                        try:
                            if not s.recv(4096):
                                break
                        except (socket.timeout, ssl.SSLWantReadError):
                            pass
                    break
                if item:
                    s.settimeout(1)
                    s.sendall(item)
                s.settimeout(0.02)
                try:
                    d = s.recv(4096)
                    if not d:
                        break
                    buf += d
                except (socket.timeout, ssl.SSLWantReadError):
                    pass
                while True:
                    fr = self._parse(buf)
                    if fr is None:
                        break
                    fin, op, masked, payload, used = fr
                    del buf[:used]
                    if op == 0x8:
                        code = struct.unpack(">H", payload[:2])[0] if len(payload) >= 2 else None
                        with self.lock:
                            self.ctl_close = (code, payload[2:].decode("utf-8", "replace"))
                        try:
                            s.settimeout(1)
                            s.sendall(bytes([0x88, len(payload[:2])]) + payload[:2])
                        except (OSError, ssl.SSLError):
                            pass
                        done = True
                        break
                    if op == 0x9:
                        with self.lock:
                            self.ctl_pings += 1
                        s.settimeout(1)
                        s.sendall(bytes([0x8A, len(payload)]) + payload)
        except (OSError, ssl.SSLError):
            pass
        finally:
            with self.lock:
                if self.ctl_up == me:
                    self.ctl_up = None
                self.ctl_closed_times.append(time.time())
            if self.ctl_blackhole != me:
                try:
                    s.close()
                except OSError:
                    pass

    def poke(self, n=1):
        """Queue n pokes as one write (they reach the car in one read)."""
        frame = b'{"t":"poke"}'
        self.ctl_out.put((bytes([0x81, len(frame)]) + frame) * n)

    def ctl_kick(self, reason="test"):
        """HA closes the control connection (close frame 1000 + reason)."""
        self.ctl_out.put(("close", reason))

    def delivered(self, cid):
        with self.lock:
            return self.delivered_at.get(cid)

    @staticmethod
    def _parse(buf):
        if len(buf) < 2:
            return None
        fin, op = buf[0] >> 7, buf[0] & 15
        masked, n = buf[1] >> 7, buf[1] & 127
        h = 2
        if n == 126:
            if len(buf) < 4:
                return None
            n, h = struct.unpack(">H", bytes(buf[2:4]))[0], 4
        elif n == 127:
            if len(buf) < 10:
                return None
            n, h = struct.unpack(">Q", bytes(buf[2:10]))[0], 10
        mk = b""
        if masked:
            if len(buf) < h + 4:
                return None
            mk, h = bytes(buf[h:h + 4]), h + 4
        if len(buf) < h + n:
            return None
        p = bytes(buf[h:h + n])
        if masked and n:  # unmask with one big-integer XOR (MBs go through here)
            m = (mk * (n // 4 + 1))[:n]
            p = (int.from_bytes(p, "big") ^ int.from_bytes(m, "big")).to_bytes(n, "big")
        return fin, op, masked, p, h + n

    def ws_send(self, op, payload=b""):
        n = len(payload)
        if n < 126:
            h = bytes([0x80 | op, n])
        elif n < 65536:
            h = bytes([0x80 | op, 126]) + struct.pack(">H", n)
        else:
            h = bytes([0x80 | op, 127]) + struct.pack(">Q", n)
        self.ws_out.put(h + payload)

    def mux(self, op, ch, data=b""):
        self.ws_send(0x2, bytes([op]) + struct.pack(">H", ch) + data)

    def ws_get(self, timeout=5):
        try:
            return self.ws_rx.get(timeout=timeout)
        except queue.Empty:
            return None

    def find_push(self, pred, start=0):
        with self.lock:
            for i, (h, j, c) in enumerate(self.pushes[start:], start):
                if pred(j):
                    return i, j
        return None


class FakeDNS:
    """UDP DNS server answering every A query with a CNAME + A 127.0.0.1 (compressed names)."""

    def __init__(self, mode="ok"):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.mode = mode           # ok | drop_first | nxdomain | silent
        self.queries = 0
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            try:
                q, addr = self.sock.recvfrom(1500)
            except OSError:
                return
            self.queries += 1
            if self.mode == "silent" or (self.mode == "drop_first" and self.queries == 1):
                continue
            qid, qd = q[:2], q[12:]
            qend = qd.index(b"\x00") + 5          # name + type + class
            question = qd[:qend]
            if self.mode == "nxdomain":
                self.sock.sendto(qid + b"\x81\x83\x00\x01\x00\x00\x00\x00\x00\x00" + question, addr)
                continue
            cname = b"\x03www\xc0\x0c"            # www.<qname>
            ans1 = b"\xc0\x0c\x00\x05\x00\x01\x00\x00\x00\x3c" + struct.pack(">H", len(cname)) + cname
            ptr = 12 + len(question) + 12         # offset of the CNAME rdata
            ans2 = struct.pack(">H", 0xC000 | ptr) + b"\x00\x01\x00\x01\x00\x00\x01\x2c\x00\x04" + bytes([127, 0, 0, 1])
            self.sock.sendto(qid + b"\x81\x80\x00\x01\x00\x02\x00\x00\x00\x00" + question + ans1 + ans2, addr)

    def close(self):
        self.sock.close()


# --------------------------------------------------------------------------- fake DSI + echo

class FakeDSI:
    def __init__(self):
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        self.client = None
        self.connects = 0
        self.disconnected = threading.Event()
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            c.sendall(b"TelnetAppender v1.0 (1 active connections)\r\n")
            self.client = c
            self.connects += 1
            self.disconnected.clear()
            threading.Thread(target=self._watch, args=(c,), daemon=True).start()

    def _watch(self, c):
        try:
            while c.recv(1024):
                pass
        except OSError:
            pass
        if self.client is c:
            self.client = None
        self.disconnected.set()

    def send(self, lines):
        if isinstance(lines, str):
            lines = [lines]
        data = "".join(l.rstrip("\r\n") + "\r\n" for l in lines).encode("utf-8", "surrogateescape")
        self.client.sendall(data)


class Echo:
    def __init__(self):
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        # what the next accepted connection does first (then it echoes):
        #   ("blast", data)  send data in one sendall (a bulk download through the tunnel)
        #   ("flood", None)  send random data until it blocks for flood_stall s (the car stopped
        #                    reading), wait for flood_rst, then reset the connection (RST)
        self.next = None
        self.flood_stall = 1.0
        self.flood_stalled = threading.Event()
        self.flood_rst = threading.Event()
        self.flood_sent = 0
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            c, _ = self.sock.accept()
            mode, self.next = self.next, None
            threading.Thread(target=self._echo_mode, args=(c, mode), daemon=True).start()

    def _echo_mode(self, c, mode):
        if mode and mode[0] == "blast":
            try:
                c.sendall(mode[1])
            except OSError:
                pass
        elif mode and mode[0] == "flood":
            chunk = os.urandom(65536)
            c.settimeout(0.05)
            last = time.time()
            while not self.flood_stalled.is_set():
                try:
                    self.flood_sent += c.send(chunk)
                    last = time.time()
                except (socket.timeout, BlockingIOError):
                    if time.time() - last >= self.flood_stall:
                        self.flood_stalled.set()
                except OSError:
                    break
            self.flood_rst.wait(30)
            c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            c.close()  # RST: the car's end of the channel sees POLLHUP|POLLERR
            return
        self._echo(c)

    @staticmethod
    def _echo(c):
        try:
            while True:
                d = c.recv(65536)
                if not d:
                    break
                c.sendall(d)
        except OSError:
            pass
        c.close()


# --------------------------------------------------------------------------- helpers

def read_lines(name):
    with open(os.path.join(FIX, name), encoding="utf-8", errors="surrogateescape", newline="") as f:
        return [l.rstrip("\r\n") for l in f]


# settings.conf line of the scenarios that check the behaviour of 0.3.8 (see base_conf)
AWAKE_OFF = "awake_reporting=0\n"


def write_conf(path, **kv):
    with open(path, "w") as f:
        for k, v in kv.items():
            f.write(f"{k}={v}\n")


def status(path):
    try:
        with open(path) as f:
            return dict(l.rstrip("\n").split("=", 1) for l in f if "=" in l)
    except OSError:
        return {}


def base_conf(tmp, ha, dsi_port, echo_port, awake=False, **extra):
    """hamib.conf keys for a test. Every scenario written before awake reporting runs with
    awake_reporting=0 in settings.conf (written here unless the test already wrote one): they
    all check that awake_reporting=0 is the behaviour of 0.3.8 (silence while parked). The
    `awake` scenario passes awake=True (no settings file: the default, awake_reporting=1)."""
    os.makedirs(tmp, exist_ok=True)
    if not awake and not os.path.exists(f"{tmp}/settings.conf"):
        with open(f"{tmp}/settings.conf", "w") as f:
            f.write(AWAKE_OFF)
    c = dict(
        push_url=f"https://localhost:{ha.port}/api/ha_mmi/push",
        car_token=TOKEN, car_id="testcar",
        ca_file=os.path.join(CERTS, "ca.pem"),
        dsi_host="127.0.0.1", dsi_port=dsi_port,
        map=os.path.join(ROOT, "conf", "ha_sensors.map"),
        # interval 30 s: everything below must arrive event-driven (coalesce 1.5 s, gap 2 s)
        interval_s=30, heartbeat_s=0, first_push_delay_s=1, final_timeout_s=5, net_timeout_s=5,
        coalesce_ms=ms(1500), min_gap_ms=ms(2000), ignition_grace_ms=ms(3000),
        state_path=f"{tmp}/state.dat", settings_path=f"{tmp}/settings.conf",
        status_path=f"{tmp}/status", messages_path=f"{tmp}/messages.log",
        location_path=f"{tmp}/hamib_location",
        extra_path=f"{tmp}/hamib_extra",
        log_path=f"{tmp}/hamib.log", log_level=3,
        tunnel_target_port=echo_port, tunnel_idle_s=600,
        rec_pidfile=f"{tmp}/rec.pid",
    )
    c.update(extra)
    return c


# --------------------------------------------------------------------------- tests

def test_fixtures_have_no_vin():
    print("fixtures: VIN masked")
    vin = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")
    bad = 0
    for name in os.listdir(FIX):
        if not name.endswith(".txt"):
            continue
        for b64 in re.findall(r"java\.lang\.String:([A-Za-z0-9+/=]+)", open(os.path.join(FIX, name), errors="replace").read()):
            try:
                s = base64.b64decode(b64).decode("ascii", "replace")
            except ValueError:
                continue
            if vin.match(s) or s.startswith("WAU"):
                bad += 1
    check(bad == 0, "no java.lang.String in the fixtures decodes to a VIN")


def test_tls(hamib, tmp):
    print("TLS: certificate checks via `hamib check`")
    pins = dict(l.strip().split("=", 1) for l in open(os.path.join(CERTS, "pins.txt")))
    cases = [
        ("expired ECDSA leaf (dates ignored)", "leaf_ec_chain.pem", "leaf_ec.key", {}, {}, 0),
        ("not-yet-valid RSA leaf (dates ignored), TLS 1.3 RSA-PSS", "leaf_rsa_chain.pem", "leaf_rsa.key",
         {"min_tls": ssl.TLSVersion.TLSv1_3}, {}, 0),
        ("RSA leaf, TLS 1.2 ECDHE-RSA", "leaf_rsa_chain.pem", "leaf_rsa.key", {"max_tls": ssl.TLSVersion.TLSv1_2}, {}, 0),
        ("TLS 1.2 only", "leaf_ec_chain.pem", "leaf_ec.key", {"max_tls": ssl.TLSVersion.TLSv1_2}, {}, 0),
        ("TLS 1.3 only", "leaf_ec_chain.pem", "leaf_ec.key", {"min_tls": ssl.TLSVersion.TLSv1_3}, {}, 0),
        ("wrong hostname rejected", "leaf_wrong_chain.pem", "leaf_wrong.key", {}, {}, 2),
        ("unknown CA rejected", "other_leaf_chain.pem", "other_leaf.key", {}, {}, 2),
        ("built-in ISRG bundle rejects the test CA", "leaf_ec_chain.pem", "leaf_ec.key", {}, {"ca_file": ""}, 2),
        ("SPKI pin of the intermediate accepted", "leaf_ec_chain.pem", "leaf_ec.key", {}, {"pin_sha256": pins["int"]}, 0),
        ("SPKI pin of the leaf accepted", "leaf_ec_chain.pem", "leaf_ec.key", {}, {"pin_sha256": pins["leaf_ec"]}, 0),
        ("SPKI pin mismatch rejected", "leaf_ec_chain.pem", "leaf_ec.key", {}, {"pin_sha256": pins["other"]}, 2),
        ("401 reported", "leaf_ec_chain.pem", "leaf_ec.key", {}, {"car_token": "wrong"}, 3),
    ]
    for name, chain, key, srv, conf, want in cases:
        ha = FakeHA(chain, key, **srv)
        c = base_conf(tmp, ha, 1, 1, **conf)
        if c.get("ca_file") == "":
            del c["ca_file"]
        write_conf(f"{tmp}/check.conf", **c)
        p = subprocess.run([hamib, "-c", f"{tmp}/check.conf", "check"], capture_output=True, text=True, timeout=30)
        ok = p.returncode == want
        if want == 0:
            ok = ok and len(ha.pushes) == 1 and ha.pushes[0][1]["car_id"] == "testcar"
        if want == 2:
            ok = ok and ha.attempts == 0  # nothing sent over a rejected connection
        if not check(ok, f"{name} (exit {p.returncode})"):
            print("    ", p.stdout.strip(), p.stderr.strip())
        ha.close()


def test_daemon(hamib, tmp):
    print("daemon: push protocol, commands, tunnel, ignition, settings, 401")
    ha = FakeHA("leaf_ec_chain.pem", "leaf_ec.key")
    dsi = FakeDSI()
    echo = Echo()
    conf = f"{tmp}/hamib.conf"
    write_conf(conf, **base_conf(tmp, ha, dsi.port, echo.port))
    st = f"{tmp}/status"
    proc = subprocess.Popen([hamib, "-c", conf])
    try:
        check(wait_for(lambda: dsi.client, 5), "connects to the DSI stream")
        cap1 = read_lines("capture1.txt")
        ha.commands = [{"id": "c1", "type": "message", "text": "Cancello aperto", "ttl_s": 600},
                       {"id": "c2", "type": "noop"},
                       {"id": "c3", "type": "reboot"}]
        dsi.send([CLAMP_ON] + cap1)
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup"), 8)
        if check(r, "startup push"):
            hdr, j, _ = ha.pushes[r[0]]
            check(hdr.get("authorization") == "Bearer " + TOKEN, "Bearer car_token sent")
            check(hdr.get("content-type") == "application/json", "JSON content type")
            check(j["v"] == 1 and j["car_id"] == "testcar" and j["seq"] == 1, "v/car_id/seq")
            check(j["ignition"] is True, "ignition true")
            check(j["sensors"].get("odometer") == 170295 and j["sensors"].get("fuel_level") == 60,
                  "odometer 170295, fuel 60")
            check(any(s["id"] == "odometer" and s.get("state_class") == "total_increasing" for s in j["schema"]),
                  "schema with odometer total_increasing")
            check(not any(s["id"].startswith("_") for s in j["schema"]), "no internal ids in schema")
            check("location" not in j, "no location without GPS sensors")
            boot1 = j["boot"]
        n0 = len(ha.pushes)
        dsi.send("27#org.dsi.ifc.carkombi.DSICarKombiListener#updateBCTankLevel1#99999|"
                 "{org.dsi.ifc.carkombi.BCTankLevel:1:55}|int:1")
        r = wait_for(lambda: ha.find_push(lambda j: j["sensors"].get("fuel_level") == 55, n0), 5)
        if check(r, "changed value pushed"):
            check(r[1]["event"] == "update" and list(r[1]["sensors"]) == ["fuel_level"], "only the change is sent")
        r = wait_for(lambda: ha.find_push(lambda j: "c1" in j.get("ack", [])), 5)
        if check(r, "commands acked"):
            j = r[1]
            check(j["ack"] == ["c1", "c2", "c3"], "ack list")
            check(j["results"]["c3"] == {"ok": False, "msg": "unsupported"} and j["results"]["c1"]["ok"],
                  "results: message ok, unknown type unsupported")
        msgs = open(f"{tmp}/messages.log").read() if os.path.exists(f"{tmp}/messages.log") else ""
        check(re.match(r"^\d+ c1 Cancello aperto\n$", msgs), "message written to messages.log")
        check(wait_for(lambda: status(st).get("state") == "ok", 4), "status state=ok")
        s = status(st)
        check(s.get("ignition") == "1" and s.get("tunnel") == "off" and s.get("version"), "status fields")

        # ---- tunnel
        ha.commands = [{"id": "t1", "type": "tunnel_open", "ttl_s": 120}]
        n0 = len(ha.pushes)
        dsi.send("27#org.dsi.ifc.carkombi.DSICarKombiListener#updateBCTankLevel1#99999|"
                 "{org.dsi.ifc.carkombi.BCTankLevel:1:54}|int:1")
        check(wait_for(lambda: ha.ws is not None, 8), "tunnel WebSocket opened")
        check((ha.ws_headers or {}).get("authorization") == "Bearer " + TOKEN, "tunnel uses the car_token")
        check(wait_for(lambda: status(st).get("tunnel") == "up", 4), "status tunnel=up")
        ha.mux(0x01, 1)
        check(ha.ws_get() == (0x04, 1, b""), "OPEN -> OPEN_OK")
        ha.mux(0x02, 1, b"hello-tunnel")
        check(ha.ws_get() == (0x02, 1, b"hello-tunnel"), "DATA relayed to sshd and back")
        big = os.urandom(200000)
        for i in range(0, len(big), 16000):
            ha.mux(0x02, 1, big[i:i + 16000])
        got = b""
        while len(got) < len(big):
            m = ha.ws_get()
            if m is None or m[0] != 0x02:
                break
            check(len(m[2]) <= 16384, "frame data <= 16384 bytes") if len(got) == 0 else None
            got += m[2]
        check(got == big, "200 KB round trip intact")
        for ch in (2, 3, 4):
            ha.mux(0x01, ch)
            check(ha.ws_get() == (0x04, ch, b""), f"channel {ch} opened")
        ha.mux(0x01, 5)
        m = ha.ws_get()
        check(m is not None and m[0] == 0x05 and m[1] == 5, "5th channel refused (max 4)")
        ha.mux(0x03, 2)
        ha.ws_send(0x9, b"pp")
        try:
            check(ha.ws_pongs.get(timeout=3) == b"pp", "ping answered with pong")
        except queue.Empty:
            check(False, "ping answered with pong")
        r = wait_for(lambda: ha.find_push(lambda j: "t1" in j.get("ack", [])), 5)
        check(r and r[1]["results"]["t1"]["ok"] is True, "tunnel_open acked ok")
        check(ha.ctl_up is not None and ha.ctl_n == 1, "control socket up alongside the tunnel (one connection)")
        cids = [c for (h, j, c) in ha.pushes]
        check(len(cids) >= 4 and len(set(cids)) == 1,
              f"{len(cids)} pushes over one kept-alive HTTPS connection")

        # ---- ignition off
        cap_long = read_lines("capture_long.txt")
        n0 = len(ha.pushes)
        t0 = time.time()
        dsi.send(cap_long[:-1] + [CLAMP_OFF] + cap_long[-1:])  # off amid the KL15 avalanche
        check(wait_for(lambda: ha.ws_closed.is_set(), 5), "tunnel closed on ignition off")
        check(ha.ws_close == (1000, "ignition_off"), f"close frame 1000 'ignition_off' ({ha.ws_close})")
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_off", n0), 6)
        if check(r, "ignition_off push"):
            check(time.time() - t0 < 5.5, f"within the final window ({time.time() - t0:.1f} s)")
            check(r[1]["ignition"] is False and "odometer" in r[1]["sensors"], "full sensor set, ignition false")
            hdr, _, cid = ha.pushes[r[0]]
            check(hdr.get("connection") == "close", "ignition_off push asks Connection: close")
            check(wait_for(lambda: cid in ha.closed, 3), "HTTPS connection closed after ignition off")
        check(wait_for(lambda: status(st).get("parked") == "1", 4), "status parked=1")
        check(status(st).get("tunnel") == "off", "status tunnel=off")
        n1, a1 = len(ha.pushes), ha.attempts
        dsi.send("27#org.dsi.ifc.carkombi.DSICarKombiListener#updateBCTankLevel1#99999|"
                 "{org.dsi.ifc.carkombi.BCTankLevel:1:50}|int:1")
        time.sleep(sc(4, 1.0))  # > coalesce + min_gap: a push would have happened
        check(ha.attempts == a1 and len(ha.pushes) == n1, "no network activity while parked")
        check(ha.ws is None, "tunnel not reopened while parked")

        # ---- ignition on
        dsi.send(CLAMP_ON)
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_on", n1), 6)
        if check(r, "ignition_on push"):
            check(r[1]["sensors"].get("fuel_level") == 50, "change made while parked is delivered")

        # ---- settings: disable / enable
        with open(f"{tmp}/settings.conf", "w") as f:
            f.write("enabled=0\nsend_location=1\n" + AWAKE_OFF)
        # settings poll 1 s + status write limit 2 s = 3 s worst case; 8 s leaves room for a loaded host
        check(wait_for(lambda: status(st).get("state") == "disabled", 8), "settings enabled=0 -> state=disabled")
        check(wait_for(lambda: dsi.disconnected.is_set(), 4), "DSI stream released while disabled")
        a2 = ha.attempts
        p = subprocess.run([hamib, "-c", conf, "enable"], capture_output=True, text=True, timeout=10)
        check(p.returncode == 0 and "enabled=1" in open(f"{tmp}/settings.conf").read()
              and "send_location=1" in open(f"{tmp}/settings.conf").read(), "`hamib enable` edits settings.conf")
        check(wait_for(lambda: dsi.client is not None, 6), "DSI reconnects after enable")
        check(wait_for(lambda: status(st).get("state") not in (None, "disabled"), 8), "state leaves disabled")
        p = subprocess.run([hamib, "-c", conf, "status"], capture_output=True, text=True, timeout=10)
        check(p.returncode == 0 and "state=" in p.stdout and "tunnel=" in p.stdout, "`hamib status` prints the status file")
        check(a2 == ha.attempts, "nothing sent while disabled")

        # ---- 401: back off 10 minutes
        ha.mode = "401"
        a3 = ha.attempts
        dsi.send("27#org.dsi.ifc.carkombi.DSICarKombiListener#updateBCTankLevel1#99999|"
                 "{org.dsi.ifc.carkombi.BCTankLevel:1:49}|int:1")
        check(wait_for(lambda: ha.attempts > a3, 6), "push attempted")
        check(wait_for(lambda: status(st).get("state") == "auth_error", 4), "status state=auth_error")
        a4 = ha.attempts
        dsi.send("27#org.dsi.ifc.carkombi.DSICarKombiListener#updateBCTankLevel1#99999|"
                 "{org.dsi.ifc.carkombi.BCTankLevel:1:48}|int:1")
        time.sleep(sc(4, 1.0))
        check(ha.attempts == a4, "no retry after 401 (10 min pause)")
    finally:
        proc.send_signal(signal.SIGTERM)
        try:
            rc = proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            rc = None
    check(rc == 0, "SIGTERM: clean exit")
    state = open(f"{tmp}/state.dat").read() if os.path.exists(f"{tmp}/state.dat") else ""
    check(state.startswith("hamib-state 1\nboot "), "state file written")

    # ---- restart: boot counter increments, unsent values survive
    ha.mode = "ok"
    n0 = len(ha.pushes)
    proc = subprocess.Popen([hamib, "-c", conf])
    try:
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup", n0), 8)
        if check(r, "startup push after restart"):
            check(r[1]["boot"] == boot1 + 1 and r[1]["seq"] == 1, "boot counter persisted (+1), seq restarts")
            check(r[1]["sensors"].get("fuel_level") == 48, "last value restored from the state file")
    finally:
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=5)
    ha.close()
    log = open(f"{tmp}/hamib.log", errors="replace").read()
    check(TOKEN not in log, "car_token never written to the log")


CLAMP_ON = ("5#org.dsi.ifc.powermanagement.DSIPowerManagementListener#updateClampSignal#1|"
            "{org.dsi.ifc.powermanagement.ClampSignal:1:1:0:0}|int:1")
CLAMP_OFF = ("5#org.dsi.ifc.powermanagement.DSIPowerManagementListener#updateClampSignal#2|"
             "{org.dsi.ifc.powermanagement.ClampSignal:0:0:0:0}|int:1")


def fuel(v):
    return ("27#org.dsi.ifc.carkombi.DSICarKombiListener#updateBCTankLevel1#99999|"
            f"{{org.dsi.ifc.carkombi.BCTankLevel:1:{v}}}|int:1")


def test_dns(hamib, tmp):
    print("DNS: own UDP client (QNX libsocket resolver does not see the unit's nameserver)")
    for mode, want, name in [("ok", 0, "CNAME + A answer, compressed names"),
                             ("drop_first", 0, "first query lost: retried after 2 s"),
                             ("nxdomain", 2, "NXDOMAIN reported"),
                             ("silent", 2, "no answer: bounded by net_timeout_s")]:
        dns = FakeDNS(mode)
        ha = FakeHA("leaf_ec_chain.pem", "leaf_ec.key")
        c = base_conf(tmp, ha, 1, 1, push_url=f"https://ha.test:{ha.port}/api/ha_mmi/push",
                      dns_server=f"127.0.0.1:{dns.port}")
        write_conf(f"{tmp}/dns.conf", **c)
        t0 = time.time()
        p = subprocess.run([hamib, "-c", f"{tmp}/dns.conf", "check"], capture_output=True, text=True, timeout=30)
        dt = time.time() - t0
        ok = p.returncode == want
        if mode == "ok":
            ok = ok and len(ha.pushes) == 1 and dns.queries == 1
        if mode == "drop_first":
            ok = ok and dns.queries == 2 and dt >= 1.9
        if mode == "nxdomain":
            ok = ok and "no such host" in p.stdout and dt < 2
        if mode == "silent":  # net_timeout_s=5; measured 5.0 s, margin for a loaded Docker host
            ok = ok and dt < 8.5 and dns.queries >= 3
        if not check(ok, f"{name} (exit {p.returncode}, {dt:.1f} s, {dns.queries} queries)"):
            print("    ", p.stdout.strip(), p.stderr.strip()[-300:])
        ha.close()
        dns.close()


def test_events(hamib, tmp):
    print("event-driven pushes, @slow, keep-alive, ignition null")
    ha = FakeHA("leaf_ec_chain.pem", "leaf_ec.key")
    dsi = FakeDSI()
    conf = f"{tmp}/ev.conf"
    t = f"{tmp}/ev"
    os.makedirs(t, exist_ok=True)
    write_conf(conf, **base_conf(t, ha, dsi.port, 1, keepalive_idle_s=2))
    coal, gap = ms(1500) / 1000, ms(2000) / 1000
    proc = subprocess.Popen([hamib, "-c", conf])
    try:
        check(wait_for(lambda: dsi.client, 5), "connects")
        dsi.send(fuel(60))
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup"), 6)
        if check(r, "startup push"):
            check(r[1]["ignition"] is None, "ignition is null (not false) before the ignition sensor is seen")
        time.sleep(gap + 0.2)  # past min_gap
        n0 = len(ha.pushes)
        t0 = time.time()
        dsi.send([fuel(v) for v in range(1, 51)])  # burst of 50 changes
        r = wait_for(lambda: ha.find_push(lambda j: j["sensors"].get("fuel_level") == 50, n0), 8)
        dt = time.time() - t0
        time.sleep(coal + gap)
        burst = len(ha.pushes) - n0
        check(r and burst <= 2, f"burst of 50 changes -> {burst} push(es)")
        # expected ~coalesce; the upper bound has 2.5 s of slack for a loaded host (seen: 3.9 s)
        check(r and coal * 0.8 <= dt <= coal + 2.5,
              f"push after the {coal:.2f} s coalescing window ({dt:.1f} s), not the 30 s interval")
        # @slow: an odometer change alone waits for the interval
        n1 = len(ha.pushes)
        dsi.send("27#org.dsi.ifc.carkombi.DSICarKombiListener#updateBCTotalDistance#1|"
                 "{org.dsi.ifc.global.CarBCDistance:1:4685091304483323904:0}|int:1")
        time.sleep(coal + gap)  # a fast change would have been pushed by now
        check(len(ha.pushes) == n1, "@slow change (odometer) does not trigger a push")
        dsi.send(fuel(42))
        r = wait_for(lambda: ha.find_push(lambda j: j["sensors"].get("fuel_level") == 42, n1), 5)
        check(r and r[1]["sensors"].get("odometer") == 170295, "pending slow value rides along with the next push")
        # idle close of the kept connection (keepalive_idle_s=2)
        if r:
            cid = ha.pushes[r[0]][2]
            check(cid not in ha.closed, "connection kept after the push")
            # keepalive_idle_s=2 (+ up to 1 s loop wake-up); 6 s leaves room for a loaded host
            check(wait_for(lambda: cid in ha.closed, 6), "idle connection closed by hamib after keepalive_idle_s")
        # server closes kept connections behind our back: no push may be lost
        ha.drop_idle = True
        n2 = len(ha.pushes)
        dsi.send(fuel(41))
        check(wait_for(lambda: ha.find_push(lambda j: j["sensors"].get("fuel_level") == 41, n2), 5), "push ok")
        time.sleep(max(0.8, gap + 0.5))  # the server drops the connection 0.3 s after answering
        dsi.send(fuel(40))
        r = wait_for(lambda: ha.find_push(lambda j: j["sensors"].get("fuel_level") == 40, n2), 6)
        check(r and ha.pushes[r[0]][2] != ha.pushes[n2][2], "server-closed connection detected, new one used")
        check(status(f"{t}/status").get("state") == "ok", "no error after the server-side close")
    finally:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        ha.close()


def test_flap(hamib, tmp):
    print("ignition flaps (regression: 0.3.0 stayed parked with the ignition on)")
    for case in ("startup_flap", "startup_off_persists", "on_during_final_push"):
        ha = FakeHA("leaf_ec_chain.pem", "leaf_ec.key")
        dsi = FakeDSI()
        t = f"{tmp}/{case}"
        os.makedirs(t, exist_ok=True)
        conf = f"{t}/c.conf"
        # the grace must outlast the 1 s first-push delay, else "never on, nothing pushed" applies
        grace = max(ms(3000), 2000) / 1000
        write_conf(conf, **base_conf(t, ha, dsi.port, 1, ignition_grace_ms=int(grace * 1000)))
        st = f"{t}/status"
        proc = subprocess.Popen([hamib, "-c", conf])
        try:
            check(wait_for(lambda: dsi.client, 5), f"{case}: connects")
            if case == "startup_flap":
                # what the car did: off at start, on 0.4 s later
                dsi.send([CLAMP_OFF, fuel(60)])
                time.sleep(min(0.4, grace / 3))
                dsi.send(CLAMP_ON)
                r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup"), 6)
                check(r and r[1]["ignition"] is True, f"{case}: startup push with ignition true")
                time.sleep(grace)
                check(not ha.find_push(lambda j: j["event"] == "ignition_off"), f"{case}: no ignition_off push")
                s = status(st)
                check(s.get("parked") == "0" and s.get("ignition") == "1", f"{case}: not parked, ignition=1")
            elif case == "startup_off_persists":
                t0 = time.time()
                dsi.send([CLAMP_OFF, fuel(60)])
                r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_off"), grace + 6)
                dt = time.time() - t0
                check(r and grace - 0.2 <= dt <= grace + 3,
                      f"{case}: a persistent off counts after the {grace:.1f} s grace ({dt:.1f} s)")
                check(wait_for(lambda: status(st).get("parked") == "1", 3), f"{case}: parked")
            else:
                dsi.send([CLAMP_ON, fuel(60)])
                check(wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup"), 6), f"{case}: startup push")
                time.sleep(grace + 0.2)  # beyond the post-connect grace: this off counts at once
                ha.delay = 1.5   # keep the final push in flight
                n0 = len(ha.pushes)
                dsi.send(CLAMP_OFF)
                check(wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_off", n0), 4),
                      f"{case}: ignition_off push sent")
                dsi.send(CLAMP_ON)  # arrives while the final push waits for its response
                ha.delay = 0
                r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_on", n0), 8)
                check(r and r[1]["ignition"] is True, f"{case}: ignition_on push follows")
                check(wait_for(lambda: status(st).get("parked") == "0" and status(st).get("ignition") == "1", 3),
                      f"{case}: status parked=0 ignition=1")
                n1 = len(ha.pushes)
                dsi.send(fuel(33))
                check(wait_for(lambda: ha.find_push(lambda j: j["sensors"].get("fuel_level") == 33, n1), 5),
                      f"{case}: still pushing afterwards")
        finally:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            ha.close()


def test_final_retry(hamib, tmp):
    print("final push when the network is not up yet (autostart ~6 s after boot)")
    for case in ("retry_until_network_up", "never_on_never_pushed"):
        ha = FakeHA("leaf_ec_chain.pem", "leaf_ec.key")
        ha.refuse = True
        dsi = FakeDSI()
        t = f"{tmp}/{case}"
        os.makedirs(t, exist_ok=True)
        conf = f"{t}/c.conf"
        write_conf(conf, **base_conf(t, ha, dsi.port, 1))
        st = f"{t}/status"
        proc = subprocess.Popen([hamib, "-c", conf])
        try:
            check(wait_for(lambda: dsi.client, 5), f"{case}: connects")
            if case == "retry_until_network_up":
                dsi.send([CLAMP_ON, fuel(60)])
                check(wait_for(lambda: ha.refused >= 1, 5), f"{case}: startup push fails (no network)")
                time.sleep(ms(3000) / 1000 + 0.2)  # beyond the post-connect grace
                r0 = ha.refused
                t0 = time.time()
                dsi.send(CLAMP_OFF)
                check(wait_for(lambda: ha.refused > r0, 4), f"{case}: final push attempted")
                time.sleep(6)  # first attempt + one retry (fixed 5 s in the daemon) fail
                check(ha.refused >= r0 + 2 and status(st).get("parked") == "0", f"{case}: retried, not parked yet")
                ha.refuse = False  # LTE comes up
                r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_off"), 10)
                check(r and "fuel_level" in r[1]["sensors"], f"{case}: ignition_off push delivered "
                      f"{time.time() - t0:.0f} s after the switch-off")
                check(wait_for(lambda: status(st).get("parked") == "1", 4), f"{case}: then parked")
            else:
                # MMI powered on with the ignition off and no network: nothing to report
                dsi.send([CLAMP_OFF, fuel(60)])
                check(wait_for(lambda: status(st).get("parked") == "1", 8), f"{case}: parked after the grace")
                n = ha.refused
                time.sleep(sc(4, 2.0))
                check(ha.refused == n, f"{case}: no final push attempts ({n} startup attempts only)")
                check(not ha.pushes, f"{case}: nothing pushed")
        finally:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            ha.close()


def test_tunnel_unknown_and_loop(hamib, tmp):
    print("tunnel with the ignition unknown; no push loop on refused tunnel_open (regression)")
    ha = FakeHA("leaf_ec_chain.pem", "leaf_ec.key")
    dsi = FakeDSI()
    echo = Echo()
    t = f"{tmp}/tun"
    os.makedirs(t, exist_ok=True)
    conf = f"{t}/c.conf"
    write_conf(conf, **base_conf(t, ha, dsi.port, echo.port))
    proc = subprocess.Popen([hamib, "-c", conf])
    try:
        # daemon restarted mid-session: no ClampSignal arrives (only sent on change)
        check(wait_for(lambda: dsi.client, 5), "connects")
        dsi.send(fuel(60))
        check(wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup"), 6), "startup push")
        ha.commands = [{"id": "u1", "type": "tunnel_open"}]
        dsi.send(fuel(59))
        check(wait_for(lambda: ha.ws is not None, 8), "tunnel opens with the ignition unknown and the stream alive")
        r = wait_for(lambda: ha.find_push(lambda j: "u1" in j.get("ack", [])), 6)
        check(r and r[1]["results"]["u1"]["ok"] is True, "tunnel_open acked ok (prompt push on a real change)")
        dsi.send(CLAMP_OFF)
        check(wait_for(lambda: ha.ws_closed.is_set(), 5), "a definite clamp15=0 closes it")
        check(ha.ws_close == (1000, "ignition_off"), f"close reason 'ignition_off' ({ha.ws_close})")
        dsi.send(CLAMP_ON)
        time.sleep(sc(3, 1.5))  # let the ignition_on push (after the 1 s first-push delay) go
        # refused tunnel_open + a switch that re-issues it in every response: no push loop
        with open(f"{t}/settings.conf", "w") as f:
            f.write("tunnel_allowed=0\n" + AWAKE_OFF)
        time.sleep(1.5)  # settings are polled every second
        ha.tunnel_switch = True
        n0 = len(ha.pushes)
        dsi.send(fuel(58))
        check(wait_for(lambda: ha.find_push(lambda j: j["sensors"].get("fuel_level") == 58, n0), 5), "push with a change")
        window = max(3.0, 5 * ms(2000) / 1000)  # the 0.3.0 loop pushed every min_gap
        time.sleep(window)
        loop = len(ha.pushes) - n0
        check(loop <= 2, f"refused tunnel_open does not cause a push loop ({loop} pushes in {window:.0f} s)")
        n1 = len(ha.pushes)
        dsi.send(fuel(57))
        r = wait_for(lambda: ha.find_push(lambda j: j["sensors"].get("fuel_level") == 57, n1), 5)
        if check(r, "next push carries the refusal acks"):
            res = r[1].get("results", {})
            check(res and all(v["ok"] is False and "tunnel_allowed" in v["msg"] for v in res.values()),
                  f"refusals acked with the reason ({sorted(res)})")
        check(ha.ws is None, "no tunnel while tunnel_allowed=0")
    finally:
        ha.tunnel_switch = False
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        ha.close()


def cpu_ticks(pid):
    """utime + stime of a process in clock ticks (Linux /proc), None elsewhere."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            fields = f.read().rsplit(")", 1)[1].split()
        return int(fields[11]) + int(fields[12])
    except (OSError, IndexError, ValueError):
        return None


def tcp_established_to(port):
    """Established IPv4 TCP connections towards 127.0.0.1:port (Linux /proc), None elsewhere."""
    try:
        with open("/proc/net/tcp") as f:
            rows = [l.split() for l in f.readlines()[1:]]
    except OSError:
        return None
    return sum(1 for r in rows if r[2] == f"0100007F:{port:04X}" and r[3] == "01")


def tunnel_up(ha, dsi, cid, v):
    """Offer tunnel_open (rides on the push of a fuel change) and wait for the WebSocket."""
    ha.ws_closed.clear()
    ha.commands = [{"id": cid, "type": "tunnel_open", "ttl_s": 120}]
    dsi.send(fuel(v))
    return wait_for(lambda: ha.ws is not None, 8)


def recv_data(ha, ch, total, timeout=20):
    """Collect DATA of channel ch until total bytes: (data, frame sizes, other frames)."""
    got, sizes, other = bytearray(), [], []
    end = time.time() + timeout
    while len(got) < total and time.time() < end:
        m = ha.ws_get(timeout=max(0.1, end - time.time()))
        if m is None:
            break
        if m[0] == 0x02 and m[1] == ch:
            got += m[2]
            sizes.append(len(m[2]))
        else:
            other.append(m)
    return bytes(got), sizes, other


def test_tunnel_bulk(hamib, tmp):
    print("tunnel: full-size frames, >1 MB bursts both ways, POLLHUP while congested, close reasons")
    ha = FakeHA("leaf_ec_chain.pem", "leaf_ec.key")
    dsi = FakeDSI()
    echo = Echo()
    t = f"{tmp}/bulk"
    os.makedirs(t, exist_ok=True)
    conf = f"{t}/c.conf"
    write_conf(conf, **base_conf(t, ha, dsi.port, echo.port))
    proc = subprocess.Popen([hamib, "-c", conf])
    try:
        check(wait_for(lambda: dsi.client, 5), "connects")
        dsi.send([CLAMP_ON, fuel(60)])
        check(wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup"), 6), "startup push")
        check(tunnel_up(ha, dsi, "b1", 59), "tunnel up")
        ha.mux(0x01, 1)
        check(ha.ws_get() == (0x04, 1, b""), "OPEN -> OPEN_OK")

        # HA -> car: 1.25 MB queued at once in frames of 3 + 16384 bytes (what scp/sftp
        # uploads produce); 0.3.2 refused anything above 16384 bytes per frame and the
        # tunnel died with "WebSocket protocol error". The echo sends it all back (car -> HA).
        up = os.urandom(1250000)
        for i in range(0, len(up), 16384):
            ha.mux(0x02, 1, up[i:i + 16384])
        got, sizes, other = recv_data(ha, 1, len(up))
        check(got == up, f"1.25 MB HA -> car -> HA in one burst intact ({len(got)} bytes back)")
        check(sizes and max(sizes) == 16384, f"car sends full frames: data <= 16384 bytes "
              f"(max {max(sizes) if sizes else None})")
        check(not other and ha.ws is not None, f"no CLOSE/error, tunnel still up ({other[:2]})")

        # car -> HA: the target sends 1.5 MB at once on a new channel
        down = os.urandom(1500000)
        echo.next = ("blast", down)
        ha.mux(0x01, 2)
        check(ha.ws_get() == (0x04, 2, b""), "channel 2 OPEN_OK")
        got, sizes, other = recv_data(ha, 2, len(down))
        check(got == down, f"1.5 MB car -> HA in one burst intact ({len(got)} bytes)")
        check(sizes and max(sizes) <= 16384, "frames of at most 16384 data bytes")
        ha.mux(0x03, 2)

        # POLLHUP/POLLERR on a channel while the WebSocket send buffer is above high water:
        # 0.3.2 gated the read (and so the close) on the buffer level and poll() returned
        # at once, forever: 100 % CPU until HA read again.
        echo.next = ("flood", None)
        ha.ws_pause = True
        ha.mux(0x01, 3)
        stalled = echo.flood_stalled.wait(30)
        check(stalled, f"car stopped reading the channel while HA does not read "
              f"({echo.flood_sent // 1024} KB sent)")
        n_conn = tcp_established_to(echo.port)  # car side: channels 1 and 3
        echo.flood_rst.set()  # target resets the connection: POLLHUP|POLLERR on the car side
        if n_conn is not None:
            # the reset may need a challenge-ACK round (RFC 5961): wait until the kernel took it
            check(wait_for(lambda: tcp_established_to(echo.port) == n_conn - 1, 10),
                  "the car's end of channel 3 was reset")
        time.sleep(0.3)
        c0 = cpu_ticks(proc.pid)
        time.sleep(2.0)
        c1 = cpu_ticks(proc.pid)
        if c0 is not None and c1 is not None:
            check(c1 - c0 < 30, f"no busy loop on POLLHUP while congested ({c1 - c0} ticks in 2 s)")
        else:
            print("  skip CPU check (no /proc)")
        ha.ws_pause = False
        closed = None
        end = time.time() + 30
        while time.time() < end:
            m = ha.ws_get(timeout=1)
            if m and m[0] == 0x03 and m[1] == 3:
                closed = m
                break
        check(closed, "the reset channel is closed once HA reads again")
        ha.mux(0x02, 1, b"still-alive")
        m = None
        end = time.time() + 5
        while time.time() < end:
            m = ha.ws_get(timeout=1)
            if m and m[1] == 1:
                break
        check(m == (0x02, 1, b"still-alive"), "tunnel and the other channel still work")

        # close reasons: tunnel_close command, then tunnel_allowed=0
        ha.commands = [{"id": "b2", "type": "tunnel_close"}]
        dsi.send(fuel(58))
        check(wait_for(lambda: ha.ws_closed.is_set(), 8), "tunnel_close closes the tunnel")
        check(ha.ws_close == (1000, "tunnel_close"), f"close frame 1000 'tunnel_close' ({ha.ws_close})")
        check(tunnel_up(ha, dsi, "b3", 57), "tunnel up again")
        with open(f"{t}/settings.conf", "w") as f:
            f.write("tunnel_allowed=0\n" + AWAKE_OFF)
        check(wait_for(lambda: ha.ws_closed.is_set(), 5), "tunnel_allowed=0 closes the tunnel")
        check(ha.ws_close == (1000, "disabled"), f"close frame 1000 'disabled' ({ha.ws_close})")
    finally:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        ha.close()
    log = open(f"{t}/hamib.log", errors="replace").read()
    check("protocol error" not in log and "larger than" not in log, "no WebSocket protocol error in the log")


def test_tunnel_idle_messages(hamib, tmp):
    print("tunnel idle close reason; long UTF-8 messages and a full command queue")
    ha = FakeHA("leaf_ec_chain.pem", "leaf_ec.key")
    dsi = FakeDSI()
    echo = Echo()
    t = f"{tmp}/idle"
    os.makedirs(t, exist_ok=True)
    conf = f"{t}/c.conf"
    write_conf(conf, **base_conf(t, ha, dsi.port, echo.port, tunnel_idle_s=10))
    proc = subprocess.Popen([hamib, "-c", conf])
    try:
        check(wait_for(lambda: dsi.client, 5), "connects")
        dsi.send([CLAMP_ON, fuel(60)])
        check(wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup"), 6), "startup push")
        t0 = time.time()
        check(tunnel_up(ha, dsi, "i1", 59), "tunnel up")
        ha.mux(0x01, 1)
        check(ha.ws_get() == (0x04, 1, b""), "OPEN -> OPEN_OK")
        t0 = time.time()

        # meanwhile: messages (HA allows 500 characters = up to 2000 UTF-8 bytes); Python's
        # json escapes them as \uXXXX (emoji as surrogate pairs), the worst case on the wire
        accents = "àèéìòù" * 50                      # 300 characters, 600 bytes
        emoji = "\U0001F600" * 500                   # 500 characters, 2000 bytes
        mixed = "a" * 498 + "é\U0001F697"            # 500 characters, 503 bytes
        msgs = {"m_acc": accents, "m_emo": emoji, "m_mix": mixed}
        # plus a full HA queue: 20 messages of 500 emoji (~120 KB response with \u escapes)
        for k in range(17):
            msgs[f"q{k:02d}"] = "\U0001F697" * 500
        n0 = len(ha.pushes)
        ha.commands = [{"id": k, "type": "message", "text": v, "ttl_s": 600} for k, v in msgs.items()]
        body = json.dumps({"ok": True, "commands": ha.commands})
        check(len(body) > 100000, f"response with the full queue is {len(body) // 1024} KB")
        dsi.send(fuel(58))
        check(wait_for(lambda: os.path.exists(f"{t}/messages.log") and
                       open(f"{t}/messages.log", "rb").read().count(b"\n") == 20, 8),
              "response > 32 KB accepted, 20 messages written")
        dsi.send(fuel(57))  # acks ride on the next push
        r = wait_for(lambda: ha.find_push(lambda j: set(msgs) <= set(j.get("ack", [])), n0), 8)
        check(r, "all 20 messages acked in one push")
        lines = {}
        if os.path.exists(f"{t}/messages.log"):
            with open(f"{t}/messages.log", encoding="utf-8") as f:  # strict: no split sequence
                for line in f.read().splitlines():
                    _, mid, text = line.split(" ", 2)
                    lines[mid] = text
        check(lines.get("m_acc") == accents, "300 accented characters stored whole")
        check(lines.get("m_emo") == emoji, "500 four-byte emoji (2000 bytes) stored whole")
        check(lines.get("m_mix") == mixed, "mixed text at the 500-character limit stored whole")
        check(len(lines) == 20 and all(lines[k] == v for k, v in msgs.items()),
              f"messages.log keeps every message ({len(lines)} lines, valid UTF-8)")

        # idle: no channel traffic for tunnel_idle_s (10 s, the minimum) -> close reason "idle"
        check(wait_for(lambda: ha.ws_closed.is_set(), 20), "tunnel closed after tunnel_idle_s")
        dt = time.time() - t0
        check(9 <= dt <= 15, f"after ~10 s idle ({dt:.1f} s)")
        check(ha.ws_close == (1000, "idle"), f"close frame 1000 'idle' ({ha.ws_close})")
        # SIGTERM: "shutdown" (not a reason that turns the HA switch off)
        check(tunnel_up(ha, dsi, "i2", 56), "tunnel up again")
        ha.mux(0x01, 2)  # the daemon has finished the upgrade once it answers
        check(ha.ws_get() == (0x04, 2, b""), "OPEN -> OPEN_OK")
        proc.send_signal(signal.SIGTERM)
        check(wait_for(lambda: ha.ws_closed.is_set(), 5), "tunnel closed on SIGTERM")
        check(ha.ws_close == (1000, "shutdown"), f"close frame 1000 'shutdown' ({ha.ws_close})")
    finally:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        ha.close()


def test_recorder(hamib, tmp):
    print("recorder: hamib record")
    dsi = FakeDSI()
    rec = f"{tmp}/rec"
    conf = f"{tmp}/rec.conf"
    write_conf(conf, dsi_host="127.0.0.1", dsi_port=dsi.port, rec_pidfile=f"{tmp}/rec.pid",
               rec_max_mb=200, rec_file_mb=5, rec_min_free_mb=0)
    proc = subprocess.Popen([hamib, "-c", conf, "record", rec], stdout=subprocess.PIPE, text=True)
    try:
        check(wait_for(lambda: dsi.client, 5), "recorder connects")
        lines = read_lines("capture2_engine.txt")
        dsi.send(lines)
        time.sleep(3)
        files = sorted(f for f in os.listdir(rec) if re.match(r"^T\d{7}\.TXT$", f))
        check(len(files) == 1, f"8.3 trace file created ({files})")
        data = open(os.path.join(rec, files[0]), errors="replace").read().splitlines() if files else []
        check(len(data) == len(lines) + 1 and all(re.match(r"^\d+ ", l) for l in data),
              "every line recorded with an uptime prefix (flushed within 2 s)")
        stat = status(os.path.join(rec, "RECSTAT.TXT"))
        check(stat.get("lines") == str(len(lines) + 1) and stat.get("state") == "recording", "RECSTAT.TXT")
        p = subprocess.run([hamib, "-c", conf, "record", "--stop"], capture_output=True, text=True, timeout=10)
        check(p.returncode == 0, "record --stop")
        check(proc.wait(timeout=5) == 0 and not os.path.exists(f"{tmp}/rec.pid"), "recorder exits, pid file removed")
    finally:
        if proc.poll() is None:
            proc.kill()


FAKE_ON = """#!{python}
# stands in for QNX /bin/on: records how it was started, never reboots anything
import json, os, sys, time
with open({calls!r}, "a") as f:
    f.write(json.dumps({{"t": time.time(), "argv": sys.argv[1:], "ppid": os.getppid(),
                        "sid": os.getsid(0), "stdin": os.readlink("/proc/self/fd/0")}}) + "\\n")
"""


def test_reboot(hamib, tmp):
    print("reboot_mmi: guards, fixed argv, result delivered before the reboot, rate limit")
    ha = FakeHA("leaf_ec_chain.pem", "leaf_ec.key")
    dsi = FakeDSI()
    echo = Echo()
    t = f"{tmp}/reboot"
    root = f"{t}/root"  # HAMIB_REBOOT_ROOT: host builds only; the QNX build always uses ""
    on, tool, shm = f"{root}/bin/on", f"{root}/net/rcc/usr/apps/mib2_ioc_flash", f"{root}/net/rcc/dev/shmem"
    for d in (os.path.dirname(on), os.path.dirname(tool), shm):
        os.makedirs(d, exist_ok=True)
    calls = f"{t}/on_calls.jsonl"
    with open(on, "w") as f:
        f.write(FAKE_ON.format(python=sys.executable, calls=calls))
    os.chmod(on, 0o755)
    with open(tool, "wb") as f:
        f.write(b"\0" * 43489)
    conf = f"{t}/c.conf"
    write_conf(conf, **base_conf(t, ha, dsi.port, echo.port, reboot_path=f"{t}/reboot.dat"))
    env = dict(os.environ, HAMIB_REBOOT_ROOT=root)

    def on_calls():
        try:
            with open(calls) as f:
                return [json.loads(l) for l in f if l.strip()]
        except OSError:
            return []

    def log():
        try:
            return open(f"{t}/hamib.log", errors="replace").read()
        except OSError:
            return ""

    fuel_v = [60]

    def result_of(cmd, timeout=10):
        """Deliver cmd with the next push (a fuel change), return its result from a later push."""
        n0 = len(ha.pushes)
        ha.commands = [cmd]
        fuel_v[0] -= 1
        dsi.send(fuel(fuel_v[0]))
        r = wait_for(lambda: ha.find_push(lambda j: cmd["id"] in j.get("results", {}), n0), timeout)
        return (r[0], r[1]["results"][cmd["id"]]) if r else (None, None)

    def start():
        p = subprocess.Popen([hamib, "-c", conf], env=env)
        check(wait_for(lambda: dsi.client, 5), "connects")
        n0 = len(ha.pushes)
        dsi.send([CLAMP_ON, fuel(fuel_v[0])])
        check(wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup", n0), 6), "startup push")
        return p

    def stop(p):
        p.send_signal(signal.SIGTERM)
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()

    proc = start()
    try:
        # guards: each one is the command's result (ok=false), delivered promptly
        _, res = result_of({"id": "r_noage", "type": "reboot_mmi", "ttl_s": 60})
        check(res == {"ok": False, "msg": "stale: no age_s in the command"}, f"no age_s refused ({res})")
        _, res = result_of({"id": "r_old", "type": "reboot_mmi", "ttl_s": 600, "age_s": 61})
        check(res == {"ok": False, "msg": "stale: queued 61 s ago (max 60 s)"}, f"61 s old refused ({res})")
        with open(f"{shm}/backup.mib", "w"):
            pass
        _, res = result_of({"id": "r_mark", "type": "reboot_mmi", "ttl_s": 60, "age_s": 0})
        check(res == {"ok": False, "msg": "flash or backup in progress (backup.mib)"},
              f"backup.mib marker refused ({res})")
        os.unlink(f"{shm}/backup.mib")
        os.rename(tool, tool + ".away")
        _, res = result_of({"id": "r_tool", "type": "reboot_mmi", "ttl_s": 60, "age_s": 0})
        check(res == {"ok": False, "msg": "reboot tool missing: /net/rcc/usr/apps/mib2_ioc_flash"},
              f"missing mib2_ioc_flash refused ({res})")
        os.rename(tool + ".away", tool)
        check(not on_calls(), "nothing run for a refused command")

        # accepted, but HA fails after delivering it: no result delivered -> no reboot
        ha.mode_after_cmds = "500"
        n0 = len(ha.pushes)
        a0 = ha.attempts
        ha.commands = [{"id": "r_cancel", "type": "reboot_mmi", "ttl_s": 60, "age_s": 0}]
        fuel_v[0] -= 1
        dsi.send(fuel(fuel_v[0]))
        ok = wait_for(lambda: "reboot_mmi r_cancel cancelled" in log(), 35, step=0.02)
        ha.mode = "ok"
        check(ok, "accepted, then cancelled after the 20 s window without a delivered result")
        check(ha.attempts - a0 >= 4, f"delivery retried ({ha.attempts - a0} attempts)")
        r = wait_for(lambda: ha.find_push(lambda j: "r_cancel" in j.get("results", {}), n0), 10)
        check(r and r[1]["results"]["r_cancel"] == {"ok": False, "msg": "cancelled: result not delivered in time"},
              f"the cancellation is the result ({r and r[1]['results']['r_cancel']})")
        check(not on_calls() and not os.path.exists(f"{t}/reboot.dat"), "no reboot, no rate-limit record")

        # accepted with the tunnel up; extra fields (words that would flash the IOC) are ignored
        check(tunnel_up(ha, dsi, "tun1", 40), "tunnel up")
        ha.mux(0x01, 1)
        check(ha.ws_get() == (0x04, 1, b""), "OPEN -> OPEN_OK")
        cmd = {"id": "r_ok", "type": "reboot_mmi", "ttl_s": 58, "age_s": 2,
               "args": "updateAppNow", "argv": ["updateBolo"], "cmd": "fastReboot"}
        idx, res = result_of(cmd)
        check(res == {"ok": True, "msg": "rebooting"}, f"accepted: ok, 'rebooting' ({res})")
        check(wait_for(lambda: on_calls(), 10), "the reboot command ran")
        c = on_calls()
        if check(len(c) == 1, f"exactly one run ({len(c)})"):
            c = c[0]
            check(c["argv"] == ["-f", "rcc", "/usr/apps/mib2_ioc_flash", "reboot"],
                  f"argv is exactly on -f rcc /usr/apps/mib2_ioc_flash reboot ({c['argv']})")
            check(idx is not None and ha.push_times[idx] < c["t"],
                  "the result reached HA before the reboot command started")
            check(c["ppid"] != proc.pid and c["sid"] != os.getsid(proc.pid),
                  "detached: not a child of the daemon, own session")
            check(c["stdin"] == "/dev/null", "stdio on /dev/null")
        check(wait_for(lambda: ha.ws_closed.is_set(), 5) and ha.ws_close == (1000, "shutdown"),
              f"tunnel closed with 'shutdown' (HA keeps the switch on) ({ha.ws_close})")
        check("rebooting the MMI for Home Assistant (reboot_mmi r_ok): on -f rcc /usr/apps/mib2_ioc_flash reboot"
              in log(), "reason and command logged")
        mark = open(f"{t}/reboot.dat").read() if os.path.exists(f"{t}/reboot.dat") else ""
        check(mark.startswith("hamib-reboot 1\n") and "id r_ok" in mark, "rate-limit record written")

        # rate limit (the fake tool does not reboot, so the daemon is still here)
        _, res = result_of({"id": "r_again", "type": "reboot_mmi", "ttl_s": 60, "age_s": 0})
        m = re.match(r"^rate limited: one reboot per 10 min, retry in (\d+) s$", res["msg"]) if res else None
        check(res and res["ok"] is False and m and 570 <= int(m.group(1)) <= 600, f"second reboot refused ({res})")
        stop(proc)

        # the record survives a restart (the next daemon boot), as it would survive the reboot
        proc = start()
        check("the previous run ended with a reboot of the MMI for Home Assistant (reboot_mmi r_ok)" in log(),
              "restart logs the previous reboot")
        _, res = result_of({"id": "r_after", "type": "reboot_mmi", "ttl_s": 60, "age_s": 0})
        check(res and res["ok"] is False and res["msg"].startswith("rate limited"),
              f"still rate limited after a restart ({res})")

        # ignition off: refused (the command rides on the ignition_off push response)
        time.sleep(ms(3000) / 1000 + 0.2)  # beyond the post-connect grace
        n0 = len(ha.pushes)
        ha.commands = [{"id": "r_ign", "type": "reboot_mmi", "ttl_s": 60, "age_s": 0}]
        dsi.send(CLAMP_OFF)
        check(wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_off", n0), 6), "ignition_off push")
        dsi.send(CLAMP_ON)
        r = wait_for(lambda: ha.find_push(lambda j: "r_ign" in j.get("results", {}), n0), 8)
        check(r and r[1]["results"]["r_ign"] == {"ok": False, "msg": "ignition off"},
              f"refused with the ignition off ({r and r[1]['results']['r_ign']})")
        check(len(on_calls()) == 1, "still exactly one run of the reboot command")
    finally:
        stop(proc)
        ha.close()


def loc_line(lat, lon, ts, speed=12.5, heading=90, fix=1):
    """A line as the HMI module writes it (fake coordinates only)."""
    return (f"lat={lat} lon={lon} alt=120 speed={speed} heading={heading} state=3 ts={ts} fix={fix} "
            f"raw_lat=0 raw_lon=0 raw_speed=0 rel=1 hdop=1\n")


def write_loc(path, line):
    """Atomic, like the module where rename works: temp file + rename."""
    with open(path + ".tmp", "w") as f:
        f.write(line)
    os.replace(path + ".tmp", path)


def test_location(hamib, tmp):
    print("location file of the HMI module: pushed, changes after the minimum gap, send_location=0, stale")
    ha = FakeHA("leaf_ec_chain.pem", "leaf_ec.key")
    dsi = FakeDSI()
    t = f"{tmp}/loc"
    os.makedirs(t, exist_ok=True)
    lp, st, conf = f"{t}/hamib_location", f"{t}/status", f"{t}/c.conf"
    interval = 4  # seconds: location changes wait for the regular interval (like @slow values)
    gap = ms(2000) / 1000
    grace = ms(3000) / 1000
    write_conf(conf, **base_conf(t, ha, dsi.port, 1, interval_s=interval))

    def loc_push(pred, start):
        return ha.find_push(lambda j: "location" in j and pred(j["location"]), start)

    def stop(p):
        p.send_signal(signal.SIGTERM)
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()

    proc = subprocess.Popen([hamib, "-c", conf])
    try:
        check(wait_for(lambda: dsi.client, 5), "connects")
        t_conn = time.time()
        dsi.send([CLAMP_ON, fuel(60)])
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup"), 6)
        if check(r, "startup push"):
            check("location" not in r[1], "no location before the file exists")
        check(wait_for(lambda: status(st).get("location") == "none", 4), "status location=none")

        # ---- the file appears: the position is pushed (stat every 2 s, then the interval)
        n0 = len(ha.pushes)
        write_loc(lp, loc_line(45.0, 9.0, 1000))
        r = wait_for(lambda: loc_push(lambda l: True, n0), interval + 2 + 4)
        if check(r, "location pushed after the file appears"):
            check(r[1]["location"] == {"lat": 45, "lon": 9, "speed_kmh": 12.5, "heading": 90},
                  f"lat, lon, speed_kmh, heading; no acc_m ({r[1]['location']})")
            check(r[1]["event"] == "update" and r[1]["sensors"] == {}, "a location-only update push")
        check(wait_for(lambda: status(st).get("location") == "ok", 4), "status location=ok")

        # ---- a change: pushed once, at least min_gap after the previous push
        n1 = len(ha.pushes)
        write_loc(lp, loc_line(45.001, 9.0, 6000, speed=0, heading=65535))
        r = wait_for(lambda: loc_push(lambda l: l["lat"] == 45.001, n1), interval + 2 + 4)
        if check(r, "changed location pushed"):
            check(r[1]["location"] == {"lat": 45.001, "lon": 9, "speed_kmh": 0},
                  "heading 65535 (invalid) left out")
            with ha.lock:
                dt = ha.push_times[r[0]] - ha.push_times[r[0] - 1]
            check(dt >= gap - 0.05, f"{dt:.2f} s after the previous push (min_gap {gap:.2f} s)")
        n1b = len(ha.pushes)
        dsi.send(fuel(59))
        r = wait_for(lambda: ha.find_push(lambda j: j["sensors"].get("fuel_level") == 59, n1b), 6)
        check(r and "location" not in r[1], "a delivered position is not repeated in the next update")

        # ---- a burst of changes: no more pushes than the interval allows, the newest wins
        time.sleep(gap)
        n2 = len(ha.pushes)
        t0 = time.time()
        for k in range(5):
            write_loc(lp, loc_line(round(45.002 + k / 1000, 3), 9.0, 7000 + k * 100))
            time.sleep(0.5)
        r = wait_for(lambda: loc_push(lambda l: l["lat"] == 45.006, n2), 2 * interval + 4)
        elapsed = time.time() - t0
        with ha.lock:
            locs = [j for _, j, _ in ha.pushes[n2:] if "location" in j]
            times = ha.push_times[n2 - 1:]
        check(r, "the newest position of a burst is delivered")
        check(1 <= len(locs) <= elapsed / interval + 1,
              f"5 changes in 2.5 s -> {len(locs)} location push(es) in {elapsed:.1f} s (interval {interval} s)")
        gaps = [b - a for a, b in zip(times, times[1:])]
        check(all(g >= gap - 0.05 for g in gaps), f"min_gap kept between all pushes ({[round(g, 2) for g in gaps]})")

        # ---- a truncated line (no final newline) is ignored until it is complete
        n3 = len(ha.pushes)
        with open(lp, "w") as f:  # in place, like the module on /dev/shmem
            f.write("lat=45.01 lon=9.0 ts=9000 fix=1")
        time.sleep(interval + 2.5)
        check(not loc_push(lambda l: l["lat"] == 45.01, n3), "truncated line ignored")
        with open(lp, "a") as f:
            f.write("\n")
        check(wait_for(lambda: loc_push(lambda l: l["lat"] == 45.01, n3), interval + 2 + 4),
              "the completed line is pushed")

        # ---- ignition off: the full final push repeats the current position
        time.sleep(max(0.0, grace + 0.3 - (time.time() - t_conn)))
        n4 = len(ha.pushes)
        dsi.send(CLAMP_OFF)
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_off", n4), 6)
        check(r and r[1].get("location", {}).get("lat") == 45.01, "ignition_off push carries the last position")
        dsi.send(CLAMP_ON)
        check(wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_on", n4), 8), "ignition_on push")

        # ---- send_location=0: no location at all, even with a new position in the file
        with open(f"{t}/settings.conf", "w") as f:
            f.write("send_location=0\n" + AWAKE_OFF)
        check(wait_for(lambda: status(st).get("location") == "off", 6), "status location=off")
        n5 = len(ha.pushes)
        write_loc(lp, loc_line(45.02, 9.0, 12000))
        time.sleep(2.5)  # past a location check
        dsi.send(fuel(55))
        r = wait_for(lambda: ha.find_push(lambda j: j["sensors"].get("fuel_level") == 55, n5), 6)
        check(r and "location" not in r[1], "send_location=0: the next push has no location")
        time.sleep(interval + 1)
        dsi.send(CLAMP_OFF)
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_off", n5), 6)
        check(r and "location" not in r[1], "send_location=0: no location in the full ignition_off push")
        check(not ha.find_push(lambda j: "location" in j, n5), "send_location=0: no push carried a location")
    finally:
        stop(proc)
        ha.close()

    # ---- stale: a file present at start, then no new ts for location_stale_s with the ignition on
    ha = FakeHA("leaf_ec_chain.pem", "leaf_ec.key")
    dsi = FakeDSI()
    os.unlink(f"{t}/settings.conf")  # send_location=1 (default)
    write_loc(lp, loc_line(45.0, 9.0, 20000))
    write_conf(conf, **base_conf(t, ha, dsi.port, 1, interval_s=interval, location_stale_s=2))
    proc = subprocess.Popen([hamib, "-c", conf])
    try:
        check(wait_for(lambda: dsi.client, 5), "stale: connects")
        dsi.send([CLAMP_ON, fuel(60)])
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup"), 6)
        check(r and r[1].get("location") == {"lat": 45, "lon": 9, "speed_kmh": 12.5, "heading": 90},
              "a file present at start: the position is in the startup push")
        check(wait_for(lambda: status(st).get("location") == "stale", 8),
              "no new ts for location_stale_s with the ignition on: status location=stale")
        n0 = len(ha.pushes)
        dsi.send(CLAMP_OFF)
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_off", n0), grace + 6)
        check(r and "location" not in r[1], "a stale position is not repeated in the full ignition_off push")
        log = open(f"{t}/hamib.log", errors="replace").read()
        check("lat=" not in log and '"lat"' not in log and "45.01" not in log, "coordinates never written to the log")
    finally:
        stop(proc)
        ha.close()


# The extra file as the HMI module 0.8 wrote it in the car.
CAR_EXTRA = {
    "ts": "30767", "extra_state": "on", "svc_vehiclestates": "subscribed",
    "svc_vehiclestates_async": "0", "svc_eco": "subscribed", "svc_eco_async": "0",
    "svc_auxheater": "not_registered", "svc_auxheater_async": "0", "svc_kombi": "subscribed",
    "svc_kombi_async": "0", "vinfo_n": "1", "vinfo_valid": "1", "scr_view": "2",
    "scr_view_reason": "0", "drvschool_view": "0", "drvschool_view_reason": "0",
    "vinfo_all": "0/0,2/0", "scr_n": "1", "scr_valid": "1", "scr_range": "4000",
    "scr_range_unit": "0", "scr_level": "45", "scr_refill_min": "6.00", "scr_refill_max": "6.00",
    "scr_tank_volume": "12.00", "scr_volume_unit": "2", "scr_status": "0", "midview_n": "1",
    "midview_valid": "1", "view_batt_voltage": "0", "view_batt_voltage_reason": "0",
    "highview_n": "1", "highview_valid": "1", "view_engine_speed": "2", "view_vehicle_speed": "2",
    "bcmeview_n": "1", "bcmeview_valid": "2", "bcme_n": "1", "bcme_valid": "2", "ssview_n": "1",
    "ssview_valid": "2", "startstop_n": "1", "startstop_valid": "2", "startstop_state": "6",
    "bcview_n": "1", "bcview_valid": "1", "view_outside_temp": "0", "view_oil_temp": "0",
    "view_coolant_temp": "0",
}
ADBLUE = {"adblue_range": 4000, "adblue_level": 45, "adblue_refill": 6, "adblue_refill_max": 6,
          "adblue_tank_volume": 12, "adblue_status": "init"}


def write_extra(path, **changes):
    """The car's file with some keys changed (None = left out), atomic like the module."""
    kv = dict(CAR_EXTRA)
    kv.update(changes)
    write_loc(path, "".join(f"{k}={v}\n" for k, v in kv.items() if v is not None))


def test_extra(hamib, tmp):
    print("extra file of the HMI module: AdBlue sensors, @slow timing, gating, paused keeps values")
    ha = FakeHA("leaf_ec_chain.pem", "leaf_ec.key")
    dsi = FakeDSI()
    t = f"{tmp}/extra"
    os.makedirs(t, exist_ok=True)
    xp, st, conf = f"{t}/hamib_extra", f"{t}/status", f"{t}/c.conf"
    interval = 4  # seconds: AdBlue changes wait for the regular interval (@slow)
    gap = ms(2000) / 1000
    grace = ms(3000) / 1000
    write_conf(conf, **base_conf(t, ha, dsi.port, 1, interval_s=interval))

    def ab_push(pred, start):
        return ha.find_push(lambda j: any(k.startswith("adblue_") for k in j["sensors"]) and pred(j["sensors"]),
                            start)

    def stop(p):
        p.send_signal(signal.SIGTERM)
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()

    proc = subprocess.Popen([hamib, "-c", conf])
    try:
        check(wait_for(lambda: dsi.client, 5), "connects")
        t_conn = time.time()
        dsi.send([CLAMP_ON, fuel(60)])
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup"), 6)
        if check(r, "startup push"):
            schema = {s["id"]: s for s in r[1]["schema"]}
            want = {
                "adblue_range": {"unit": "km", "device_class": "distance", "state_class": "measurement",
                                 "icon": "mdi:water", "name": "AdBlue range"},
                "adblue_level": {"unit": "%", "state_class": "measurement", "icon": "mdi:water-percent"},
                "adblue_refill": {"unit": "L", "device_class": "volume_storage", "state_class": "measurement"},
                "adblue_refill_max": {"unit": "L", "device_class": "volume_storage", "state_class": "measurement"},
                "adblue_tank_volume": {"unit": "L", "device_class": "volume_storage",
                                       "state_class": "measurement", "entity_category": "diagnostic"},
                "adblue_status": {"device_class": "enum", "options": ["init", "normal", "warning_1", "warning_2",
                                                                      "system_error", "tilt", "frozen", "warning_3"]},
            }
            bad = [k for k, w in want.items() if k not in schema or any(schema[k].get(a) != b for a, b in w.items())]
            check(not bad, f"schema declares the AdBlue sensors with units and classes ({bad or 'all ok'})")
            check(sum(1 for s in schema.values() if "entity_category" in s) == 1,
                  "only the tank volume is diagnostic")
            check("unit" not in schema["adblue_status"] and "state_class" not in schema["adblue_status"],
                  "the status enum has no unit/state_class")
            # nothing from the invalid / not existing groups (start/stop, BCmE, temperatures, battery)
            extra_ids = {k for k in schema if k not in MAP_IDS}
            check(extra_ids == set(ADBLUE) | {"engine_running"},
                  f"no sensors besides adblue_* and engine_running from the file ({sorted(extra_ids)})")
            check(not any(k.startswith("adblue_") for k in r[1]["sensors"]), "no AdBlue values before the file")
        check(wait_for(lambda: status(st).get("extra") == "none", 4), "status extra=none")

        # ---- the file appears: values pushed like @slow values (interval), not at once
        n0 = len(ha.pushes)
        t_write = time.time()
        write_extra(xp)
        r = wait_for(lambda: ab_push(lambda s: True, n0), interval + 2 + 4)
        if check(r, "AdBlue values pushed after the file appears"):
            got = {k: v for k, v in r[1]["sensors"].items() if k.startswith("adblue_")}
            check(got == ADBLUE, f"values as in the car ({got})")
            check(r[1]["event"] == "update", "in an update push")
        check(wait_for(lambda: status(st).get("extra") == "ok", 4), "status extra=ok")
        check(len(ha.pushes) - n0 == 1, f"one push for the new values ({len(ha.pushes) - n0})")

        # ---- a change makes no push of its own: with a 30 s interval it waits, then rides along
        with open(f"{t}/settings.conf", "w") as f:
            f.write("interval_s=30\n" + AWAKE_OFF)
        time.sleep(max(gap, 1.5))  # settings re-read within ~1 s
        n1 = len(ha.pushes)
        dsi.send(fuel(58))  # a fast push: the next interval push is 30 s away
        check(wait_for(lambda: ha.find_push(lambda j: j["sensors"].get("fuel_level") == 58, n1), 6),
              "fuel change pushed (interval now 30 s)")
        n1 = len(ha.pushes)
        write_extra(xp, scr_level="44", scr_range="3950")
        time.sleep(4.5)  # two file checks: the change is read and pending
        check(len(ha.pushes) == n1, "an AdBlue change does not trigger a push")
        with open(f"{t}/settings.conf", "w") as f:
            f.write("enabled=1\n" + AWAKE_OFF)  # interval_s back to the config's
        time.sleep(1.5)
        dsi.send(fuel(59))
        r = wait_for(lambda: ha.find_push(lambda j: j["sensors"].get("fuel_level") == 59, n1), 6)
        if check(r, "fuel change pushed"):
            check(r[1]["sensors"].get("adblue_level") == 44 and r[1]["sensors"].get("adblue_range") == 3950
                  and "adblue_status" not in r[1]["sensors"],
                  f"the AdBlue change rides along, only what changed ({r[1]['sensors']})")

        # ---- a burst of rewrites: no more pushes than the interval allows (no fast push)
        time.sleep(gap)
        n2 = len(ha.pushes)
        t0 = time.time()
        for k in range(5):
            write_extra(xp, scr_level=str(40 - k), ts=str(40000 + k))
            time.sleep(0.6)
        r = wait_for(lambda: ab_push(lambda s: s.get("adblue_level") == 36, n2), 2 * interval + 4)
        elapsed = time.time() - t0
        check(r, "the newest level of a burst is delivered")
        check(1 <= len(ha.pushes) - n2 <= elapsed / interval + 1,
              f"5 rewrites in 3 s -> {len(ha.pushes) - n2} push(es) in {elapsed:.1f} s (interval {interval} s)")

        # ---- invalid group / view not accessible: values kept, nothing pushed
        n3 = len(ha.pushes)
        write_extra(xp, scr_level="20", scr_valid="2")
        time.sleep(2.3)
        write_extra(xp, scr_level="21", scr_view="1", scr_view_reason="5")
        time.sleep(2.3)
        write_extra(xp, scr_level="22", vinfo_valid="2")
        time.sleep(interval + 1)
        check(not ab_push(lambda s: True, n3), "scr_valid=2, scr_view=1, vinfo_valid=2: no AdBlue value pushed")
        check(status(st).get("extra") == "ok", "status extra=ok (the file is fine)")

        # ---- a truncated file (no final newline) is ignored until it is complete
        n4 = len(ha.pushes)
        body = "".join(f"{k}={v}\n" for k, v in dict(CAR_EXTRA, scr_level="30").items())
        with open(xp, "w") as f:  # in place, like the module on /dev/shmem
            f.write(body[:-1])
        time.sleep(interval + 2.5)
        check(not ab_push(lambda s: True, n4), "truncated file ignored")
        with open(xp, "a") as f:
            f.write("\n")
        check(wait_for(lambda: ab_push(lambda s: s.get("adblue_level") == 30, n4), interval + 2 + 4),
              "the completed file is pushed")

        # ---- paused (ignition off on the module side): new values ignored, last ones kept
        time.sleep(max(0.0, grace + 0.3 - (time.time() - t_conn)))
        n5 = len(ha.pushes)
        write_extra(xp, extra_state="paused", scr_level="10", svc_vehiclestates="released")
        check(wait_for(lambda: status(st).get("extra") == "paused", 6), "status extra=paused")
        dsi.send(CLAMP_OFF)
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_off", n5), 8)
        if check(r, "ignition_off push"):
            got = {k: v for k, v in r[1]["sensors"].items() if k.startswith("adblue_")}
            check(got == dict(ADBLUE, adblue_level=30), f"paused: the full push keeps the last values ({got})")
        check(not ab_push(lambda s: s.get("adblue_level") == 10, n5), "paused: its values never published")
        os.unlink(xp)
        check(wait_for(lambda: status(st).get("extra") == "none", 6), "file removed: status extra=none")
        n6 = len(ha.pushes)
        dsi.send(CLAMP_ON)
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_on", n6), 8)
        check(r and r[1]["sensors"].get("adblue_level", 30) == 30 and
              not any(v is None for k, v in r[1]["sensors"].items() if k.startswith("adblue_")),
              "no file: the values are not made unavailable")

        # ---- not existing on a car (scr_view=0): the values are cleared
        n7 = len(ha.pushes)
        write_extra(xp, scr_view="0", scr_n="0", scr_valid=None, scr_range=None, scr_range_unit=None,
                    scr_level=None, scr_refill_min=None, scr_refill_max=None, scr_tank_volume=None,
                    scr_volume_unit=None, scr_status=None)
        r = wait_for(lambda: ab_push(lambda s: True, n7), interval + 2 + 4)
        if check(r, "scr_view=0 pushed"):
            got = {k: v for k, v in r[1]["sensors"].items() if k.startswith("adblue_")}
            check(got == {k: None for k in ADBLUE}, f"scr_view=0: every AdBlue sensor null ({got})")
        write_extra(xp)
        check(wait_for(lambda: ab_push(lambda s: s.get("adblue_level") == 45, n7), interval + 2 + 4),
              "values back after scr_view=2")
        log = open(f"{t}/hamib.log", errors="replace").read()
        check("extra: AdBlue published" in log and "extra: AdBlue data not valid" in log
              and "scr_view=1" in log, "states logged")
        check("scr_level" not in log and "scr_range" not in log and '"adblue_' not in log,
              "AdBlue values never written to the log")
    finally:
        stop(proc)
        ha.close()

    # ---- restart without the file: the values come back from state.dat (not made unavailable)
    ha = FakeHA("leaf_ec_chain.pem", "leaf_ec.key")
    dsi = FakeDSI()
    os.unlink(xp)
    write_conf(conf, **base_conf(t, ha, dsi.port, 1, interval_s=interval))
    proc = subprocess.Popen([hamib, "-c", conf])
    try:
        check(wait_for(lambda: dsi.client, 5), "restart: connects")
        dsi.send([CLAMP_ON, fuel(60)])
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup"), 6)
        if check(r, "restart: startup push"):
            got = {k: v for k, v in r[1]["sensors"].items() if k.startswith("adblue_")}
            check(got == ADBLUE, f"no file at start: the last values from state.dat ({got})")
    finally:
        stop(proc)
        ha.close()

    # ---- extra_path empty: no AdBlue sensors at all
    ha = FakeHA("leaf_ec_chain.pem", "leaf_ec.key")
    dsi = FakeDSI()
    write_extra(xp)
    os.unlink(f"{t}/state.dat")
    write_conf(conf, **base_conf(t, ha, dsi.port, 1, interval_s=interval, extra_path=""))
    proc = subprocess.Popen([hamib, "-c", conf])
    try:
        check(wait_for(lambda: dsi.client, 5), "extra_path empty: connects")
        dsi.send([CLAMP_ON, fuel(60)])
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup"), 6)
        check(r and not any(s["id"].startswith("adblue_") or s["id"] == "engine_running" for s in r[1]["schema"]),
              "extra_path empty: no adblue_* or engine_running in the schema")
        check(wait_for(lambda: status(st).get("extra") == "off", 4), "status extra=off")
    finally:
        stop(proc)
        ha.close()


def test_engine(hamib, tmp):
    print("extra file: engine_running (binary_sensor running, pushed at once, only with the ignition on, "
          "off at ignition off)")
    ha = FakeHA("leaf_ec_chain.pem", "leaf_ec.key")
    dsi = FakeDSI()
    t = f"{tmp}/engine"
    os.makedirs(t, exist_ok=True)
    xp, st, conf = f"{t}/hamib_extra", f"{t}/status", f"{t}/c.conf"
    coal, gap = ms(1500) / 1000, ms(2000) / 1000
    grace = ms(3000) / 1000
    write_conf(conf, **base_conf(t, ha, dsi.port, 1))  # interval 30 s: a change must not wait for it
    seq = [40000]

    def engine_file(**kv):
        seq[0] += 1
        write_extra(xp, ts=str(seq[0]), **kv)

    def eng_push(value, start):
        return ha.find_push(lambda j: "engine_running" in j["sensors"] and j["sensors"]["engine_running"] is value,
                            start)

    def stop(p):
        p.send_signal(signal.SIGTERM)
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()

    proc = subprocess.Popen([hamib, "-c", conf])
    try:
        check(wait_for(lambda: dsi.client, 5), "connects")
        t_conn = time.time()
        dsi.send([CLAMP_ON, fuel(60)])
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup"), 6)
        if check(r, "startup push"):
            schema = {s["id"]: s for s in r[1]["schema"]}
            check(schema.get("engine_running") == {"id": "engine_running", "name": "Engine running",
                                                   "kind": "binary_sensor", "device_class": "running",
                                                   "icon": "mdi:engine"},
                  f"schema: engine_running is a binary_sensor 'running' ({schema.get('engine_running')})")
            check("engine_running" not in r[1]["sensors"], "no value before the file")

        # ---- jar 0.8's file (no engine_running): nothing
        time.sleep(gap + 0.2)
        n0 = len(ha.pushes)
        engine_file()
        time.sleep(2 * gap + coal + 0.5)
        check(not ha.find_push(lambda j: "engine_running" in j["sensors"], n0), "no engine_running key: nothing pushed")

        # ---- engine start: pushed at once (file check every 2 s + coalescing), not after the 30 s interval
        n1 = len(ha.pushes)
        t0 = time.time()
        engine_file(engine_running="1")
        r = wait_for(lambda: eng_push(True, n1), 8)
        dt = time.time() - t0
        if check(r, "engine start pushed as true"):
            check(dt <= 2.0 + coal + 2.5, f"within a file check and the coalescing window ({dt:.1f} s)")
            check(r[1]["event"] == "update", "in an update push")

        # ---- stall / engine off with the ignition on
        time.sleep(gap + 0.2)
        n2 = len(ha.pushes)
        engine_file(engine_running="0")
        check(wait_for(lambda: eng_push(False, n2), 8), "engine stop with the ignition on pushed as false")

        # ---- unknown -> null; then running again
        time.sleep(gap + 0.2)
        n3 = len(ha.pushes)
        engine_file(engine_running="-1")
        check(wait_for(lambda: eng_push(None, n3), 8), "engine_running=-1 pushed as null")
        time.sleep(gap + 0.2)
        n4 = len(ha.pushes)
        engine_file(engine_running="1")
        check(wait_for(lambda: eng_push(True, n4), 8), "running again")

        # ---- ignition off: false in the final push, whatever the file says
        time.sleep(max(0.0, grace + 0.3 - (time.time() - t_conn)))
        time.sleep(gap + 0.2)
        n5 = len(ha.pushes)
        dsi.send(CLAMP_OFF)
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_off", n5), 8)
        if check(r, "ignition_off push"):
            check(r[1]["sensors"].get("engine_running") is False, f"engine_running false in it ({r[1]['sensors']})")
        engine_file(extra_state="paused")  # the module: paused, the key left out
        time.sleep(gap + 0.5)
        # a stale "running" file while the ignition is off is not applied
        engine_file(engine_running="1")
        time.sleep(2 * gap + 0.5)
        engine_file()  # the module at a new cycle: on, no engine_running before its first window
        time.sleep(gap + 0.5)
        n6 = len(ha.pushes)
        dsi.send(CLAMP_ON)
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_on", n6), 8)
        if check(r, "ignition_on push"):
            check(r[1]["sensors"].get("engine_running", False) is False,
                  f"the stale file of the ignition-off time was not applied ({r[1]['sensors'].get('engine_running')})")
        check(not eng_push(True, n5), "no engine_running=true pushed between ignition off and on")

        # ---- the first window after ignition on
        time.sleep(gap + 0.2)
        n7 = len(ha.pushes)
        engine_file(engine_running="1")
        check(wait_for(lambda: eng_push(True, n7), 8), "engine start after ignition on pushed")

        # ---- a car without engine speed (view option 0): null
        time.sleep(gap + 0.2)
        n8 = len(ha.pushes)
        engine_file(engine_running="-1", view_engine_speed="0")
        check(wait_for(lambda: eng_push(None, n8), 8), "view_engine_speed=0: null")
        log = open(f"{t}/hamib.log", errors="replace").read()
        check("extra: engine running" in log and "extra: engine stopped (ignition off)" in log
              and "extra: engine not existing on this car" in log, "engine states logged")
    finally:
        stop(proc)
        ha.close()


# --------------------------------------------------------------------------- control socket

def stop_proc(p):
    p.send_signal(signal.SIGTERM)
    try:
        return p.wait(timeout=8)
    except subprocess.TimeoutExpired:
        p.kill()
        return None


def push_after(ha, t, start=0):
    """Index of the first push HA received at or after time t, else None."""
    with ha.lock:
        for i in range(start, len(ha.push_times)):
            if ha.push_times[i] >= t:
                return i
    return None


def test_control(hamib, tmp):
    print("control socket: opened with the ignition on, pokes, keep-alive, reconnect, close reasons")
    ha = FakeHA("leaf_ec_chain.pem", "leaf_ec.key")
    dsi = FakeDSI()
    echo = Echo()
    conf = f"{tmp}/ctl.conf"
    st = f"{tmp}/status"
    write_conf(conf, **base_conf(tmp, ha, dsi.port, echo.port, control_ping_s=2))
    coal, gap = ms(1500) / 1000, ms(2000) / 1000
    proc = subprocess.Popen([hamib, "-c", conf])
    try:
        check(wait_for(lambda: dsi.client, 5), "connects")
        dsi.send(fuel(60))
        check(wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup"), 6), "startup push, ignition unknown")
        time.sleep(2.5)
        check(ha.ctl_attempts == 0, "no control socket while the ignition is unknown")
        check(status(st).get("control") == "off", f"status control=off ({status(st).get('control')})")

        # ---- ignition on: opened after the ignition_on push
        dsi.send(CLAMP_ON)
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_on"), 6)
        check(r, "ignition_on push")
        check(wait_for(lambda: ha.ctl_up, 4), "control socket opened with the ignition on")
        check(r and ha.ctl_open_times and ha.ctl_open_times[0] >= ha.push_times[r[0]],
              "opened after the ignition_on push went through")
        check((ha.ctl_headers or {}).get("authorization") == "Bearer " + TOKEN, "control uses the car_token")
        check(wait_for(lambda: status(st).get("control") == "up", 4), "status control=up")

        # ---- keep-alive: a ping every control_ping_s (2 s here, 45 s by default)
        p0 = ha.ctl_pings
        time.sleep(4.6)
        check(ha.ctl_pings - p0 >= 2 and ha.ctl_n == 1,
              f"keep-alive: {ha.ctl_pings - p0} pings in 4.6 s, answered, same connection")

        # ---- a command queued in HA + poke: delivered at once
        time.sleep(gap + 0.2)
        n0 = len(ha.pushes)
        ha.commands = [{"id": "m1", "type": "message", "text": "poke test", "ttl_s": 600}]
        t0 = time.time()
        ha.poke()
        d = wait_for(lambda: ha.delivered("m1"), 3)
        check(d and d - t0 < 1.0, f"command delivered {d - t0 if d else -1:.2f} s after the poke (no wait "
                                  "for the 30 s interval)")
        r = wait_for(lambda: ha.find_push(lambda j: "m1" in j.get("ack", []), n0), 6)
        check(r and ha.push_times[r[0]] - t0 < max(coal, gap) + 1.5,
              f"its ack follows promptly ({ha.push_times[r[0]] - t0 if r else -1:.1f} s)")
        check(r and r[1]["results"]["m1"]["ok"], "message executed")
        time.sleep(coal + gap + 0.5)
        check(len(ha.pushes) - n0 == 2, f"poke push + ack push, nothing more ({len(ha.pushes) - n0})")

        # ---- a poke right after a push: CTL_POKE_GAP_MS (0.5 s), not min_gap_ms
        n1 = len(ha.pushes)
        dsi.send(fuel(55))
        r = wait_for(lambda: ha.find_push(lambda j: j["sensors"].get("fuel_level") == 55, n1), 5)
        ha.poke()
        check(r and wait_for(lambda: len(ha.pushes) > r[0] + 1, 4), "poke push after a push")
        if r and len(ha.pushes) > r[0] + 1:
            dt = ha.push_times[r[0] + 1] - ha.push_times[r[0]]
            # 0.5 s, not min_gap_ms (2 s; with HAMIB_E2E_TIME_SCALE=0.25 both are 0.5 s)
            check(0.4 <= dt < max(1.0, min(1.5, gap)), f"... {dt:.2f} s after it (gap 0.5 s)")

        # ---- several pokes within the gap: one push
        time.sleep(gap + 0.5)
        n2 = len(ha.pushes)
        dsi.send(fuel(54))
        r = wait_for(lambda: ha.find_push(lambda j: j["sensors"].get("fuel_level") == 54, n2), 5)
        ha.poke(5)  # five in one write
        time.sleep(0.12)
        ha.poke()
        time.sleep(0.12)
        ha.poke(2)
        time.sleep(2.5)
        check(r and len(ha.pushes) - r[0] - 1 == 1, f"8 pokes within 0.3 s -> {len(ha.pushes) - r[0] - 1 if r else -1} push")

        # ---- tunnel alongside: tunnel_open + poke opens it at once, both sockets up
        ha.ws_closed.clear()
        ha.commands = [{"id": "t1", "type": "tunnel_open", "ttl_s": 120}]
        t0 = time.time()
        ha.poke()
        check(wait_for(lambda: ha.ws is not None, 4), "tunnel_open with a poke: tunnel up")
        check(time.time() - t0 < 2.5, f"... {time.time() - t0:.1f} s after the poke")
        ha.mux(0x01, 1)
        check(ha.ws_get() == (0x04, 1, b""), "tunnel OPEN -> OPEN_OK with the control socket up")
        ha.mux(0x02, 1, b"both")
        check(ha.ws_get() == (0x02, 1, b"both"), "tunnel data relayed")
        check(ha.ctl_n == 1 and ha.ctl_up == 1, "control socket unaffected by the tunnel")
        ha.commands = [{"id": "t2", "type": "tunnel_close", "ttl_s": 120}]
        ha.poke()
        check(wait_for(lambda: ha.ws_closed.is_set(), 4) and ha.ws_close == (1000, "tunnel_close"),
              f"tunnel_close with a poke: tunnel closed ({ha.ws_close})")

        # ---- HA drops the connection: reconnect with backoff 2 s, then 5 s (+ 0..25 % jitter)
        time.sleep(0.5)
        c0 = ha.ctl_n
        tk = time.time()
        ha.ctl_kick("test")
        check(wait_for(lambda: ha.ctl_n > c0, 6), "reconnected after HA closed the control socket")
        dt = ha.ctl_open_times[-1] - tk
        check(1.9 <= dt <= 2.5 + 1.0, f"... after {dt:.1f} s (first step 2 s)")
        check(wait_for(lambda: status(st).get("control") == "up", 4), "status control=up again")
        tk = time.time()
        ha.ctl_kick("test")
        check(wait_for(lambda: ha.ctl_n > c0 + 1, 10), "reconnected again")
        dt = ha.ctl_open_times[-1] - tk
        check(4.9 <= dt <= 6.25 + 1.0, f"... after {dt:.1f} s (a short-lived connection: next step 5 s)")
        check(ha.attempts == len(ha.pushes), "pushes unaffected")

        # ---- ignition off: closed with "ignition_off" before the final push, nothing while parked
        time.sleep(0.5)
        n3 = len(ha.pushes)
        dsi.send(CLAMP_OFF)
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_off", n3), 6)
        check(r, "ignition_off push")
        check(wait_for(lambda: ha.ctl_close == (1000, "ignition_off"), 3),
              f"control closed with 1000 'ignition_off' ({ha.ctl_close})")
        check(r and ha.ctl_closed_times and ha.ctl_closed_times[-1] <= ha.push_times[r[0]] + 0.05,
              "... before the ignition_off push")
        check(wait_for(lambda: status(st).get("parked") == "1" and status(st).get("control") == "off", 4),
              "parked, status control=off")
        a1, c1, n4 = ha.ctl_attempts, ha.ctl_n, len(ha.pushes)
        time.sleep(4.5)
        check(ha.ctl_attempts == a1 and len(ha.pushes) == n4, "parked: no control socket, no push")

        # ---- ignition on again: a new control connection after the ignition_on push
        dsi.send(CLAMP_ON)
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_on", n4), 6)
        check(r and wait_for(lambda: ha.ctl_n > c1, 4), "ignition on: control socket opened again")

        # ---- disabled: closed with "disabled"; enabled: opened again
        with open(f"{tmp}/settings.conf", "w") as f:
            f.write("enabled=0\n" + AWAKE_OFF)
        check(wait_for(lambda: ha.ctl_close == (1000, "disabled"), 4),
              f"enabled=0: control closed with 1000 'disabled' ({ha.ctl_close})")
        check(wait_for(lambda: status(st).get("control") == "off", 5), "status control=off while disabled")
        c2 = ha.ctl_n
        time.sleep(2)
        check(ha.ctl_n == c2, "not reopened while disabled")
        with open(f"{tmp}/settings.conf", "w") as f:
            f.write("enabled=1\n" + AWAKE_OFF)
        check(wait_for(lambda: ha.ctl_n > c2, 8), "enabled=1: control socket opened again")
        check(wait_for(lambda: status(st).get("control") == "up", 5), "status control=up")
    finally:
        rc = stop_proc(proc)
    check(rc == 0, "SIGTERM: clean exit")
    check(wait_for(lambda: ha.ctl_close == (1000, "shutdown"), 2), f"SIGTERM: closed with 'shutdown' ({ha.ctl_close})")
    log = open(f"{tmp}/hamib.log", errors="replace").read()
    check(TOKEN not in log, "car_token never written to the log")
    check("control: poke from Home Assistant" in log and "control: up" in log, "pokes and connections logged")
    ha.close()


def test_control_dead(hamib, tmp):
    print("control socket: black-holed (no pong) -> commands still arrive with the regular push; 404")
    ha = FakeHA("leaf_ec_chain.pem", "leaf_ec.key")
    dsi = FakeDSI()
    conf = f"{tmp}/dead.conf"
    st = f"{tmp}/status"
    # the regular cadence: heartbeat_s (60 s by default) and interval_s, here 4 s each
    write_conf(conf, **base_conf(tmp, ha, dsi.port, 1, control_ping_s=2, heartbeat_s=4, interval_s=4))
    proc = subprocess.Popen([hamib, "-c", conf])
    try:
        check(wait_for(lambda: dsi.client, 5), "connects")
        dsi.send([CLAMP_ON, fuel(60)])
        check(wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup"), 6), "startup push")
        check(wait_for(lambda: ha.ctl_up == 1, 4), "control socket up")
        time.sleep(3)
        p0 = ha.ctl_pings

        # ---- black hole: HA stops reading and answering, the connection stays open
        tb = time.time()
        ha.ctl_blackhole = 1
        ha.commands = [{"id": "m2", "type": "message", "text": "via the heartbeat", "ttl_s": 600}]
        ha.poke()  # never sent: HA's side is dead
        d = wait_for(lambda: ha.delivered("m2"), 7)
        check(d and d - tb <= 4 + 1.5, f"command still delivered by the regular push ({d - tb if d else -1:.1f} s)")
        s = status(st)
        check(s.get("control") == "up", f"... while the dead socket is not detected yet (control={s.get('control')})")
        check(wait_for(lambda: status(st).get("control") == "down", 20), "no pong: status control=down")
        dt = time.time() - tb
        check(10 <= dt <= 19, f"... {dt:.1f} s after the black hole (2 pings + 10 s = 14 s after the last pong)")
        log = open(f"{tmp}/hamib.log", errors="replace").read()
        check("no pong" in log and "control: closed (no pong" in log, "dead control socket logged")
        nb = push_after(ha, tb)
        pushes = len(ha.pushes) - nb if nb is not None else 0
        check(pushes >= int(dt / 4) - 1, f"regular pushes went on meanwhile ({pushes} in {dt:.0f} s, every 4 s)")
        check(wait_for(lambda: ha.ctl_n == 2, 5), "reconnected after the backoff")
        check(wait_for(lambda: status(st).get("control") == "up", 4), "status control=up again")
        ha.commands = [{"id": "m3", "type": "message", "text": "poke again", "ttl_s": 600}]
        t0 = time.time()
        ha.poke()
        d = wait_for(lambda: ha.delivered("m3"), 3)
        check(d and d - t0 < 1.0, f"pokes work again ({d - t0 if d else -1:.2f} s)")
    finally:
        rc = stop_proc(proc)
    check(rc == 0, "SIGTERM: clean exit")

    # ---- a new daemon with an old integration: 404 -> today's behaviour, retried rarely
    ha.control_mode = "404"
    a0, n0, k0 = ha.ctl_attempts, len(ha.pushes), dsi.connects
    proc = subprocess.Popen([hamib, "-c", conf])
    try:
        check(wait_for(lambda: dsi.connects > k0 and dsi.client, 5), "404: connects")
        dsi.send([CLAMP_ON, fuel(61)])
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup", n0), 8)
        check(r, "404: startup push")
        check(wait_for(lambda: ha.ctl_attempts == a0 + 1, 4), "404: one upgrade attempt")
        check(wait_for(lambda: status(st).get("control") == "down", 4), "404: status control=down")
        ha.commands = [{"id": "m4", "type": "message", "text": "no control socket", "ttl_s": 600}]
        t0 = time.time()
        d = wait_for(lambda: ha.delivered("m4"), 7)
        check(d and d - t0 <= 4 + 1.5, f"404: command delivered by the regular push ({d - t0 if d else -1:.1f} s)")
        time.sleep(4)
        check(ha.ctl_attempts == a0 + 1, "404: no retry within minutes (next try after 10 min)")
        check(status(st).get("state") == "ok", "404: pushes ok, no error state")
        log = open(f"{tmp}/hamib.log", errors="replace").read()
        check("not offered by Home Assistant (HTTP 404" in log, "404 logged once as 'not offered'")
    finally:
        rc = stop_proc(proc)
    check(rc == 0, "404: clean exit")

    # ---- control=0 in the config: never opened
    ha.control_mode = "ok"
    write_conf(conf, **base_conf(tmp, ha, dsi.port, 1, control=0, heartbeat_s=4))
    a0, n0, k0 = ha.ctl_attempts, len(ha.pushes), dsi.connects
    proc = subprocess.Popen([hamib, "-c", conf])
    try:
        check(wait_for(lambda: dsi.connects > k0 and dsi.client, 5), "control=0: connects")
        dsi.send([CLAMP_ON, fuel(62)])
        check(wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup", n0), 8), "control=0: startup push")
        time.sleep(3)
        check(ha.ctl_attempts == a0 and status(st).get("control") == "off", "control=0: no control socket, control=off")
    finally:
        stop_proc(proc)
    ha.close()


# --------------------------------------------------------------------------- awake reporting

def power(n):
    """updatePowerManagementState: POWERSTATE_* n (0 off, 1 on, 2 standby, ...), valid."""
    return ("5#org.dsi.ifc.powermanagement.DSIPowerManagementListener#updatePowerManagementState#3|"
            f"int:{n}|int:7|int:1")


def hmi_gone(dsi):
    """The HMI dies: its tracer socket closes and nothing listens on the port any more (the
    shutdown wakes the accept thread; a plain close would leave the port listening)."""
    try:
        dsi.sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    dsi.sock.close()
    c = dsi.client
    if c:
        try:
            c.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        c.close()


def awake_conf(t, ha, dsi, **extra):
    """Awake timers scaled down for the test: gap 2 s, heartbeat 4 s. settings=1: write
    awake_reporting=0. The boot-with-the-ignition-off cases use the unit's first_push_delay_s
    (5 s, longer than the 3 s grace of a first "off"), as on the car: with the 1 s of the other
    scenarios the startup push would go out before the off is confirmed."""
    kv = dict(awake_min_gap_s=2, awake_heartbeat_s=4, heartbeat_s=4)
    kv.update(extra)
    return base_conf(t, ha, dsi.port, 1, awake="settings" not in kv, **{k: v for k, v in kv.items() if k != "settings"})


def gaps(ha, start):
    with ha.lock:
        ts = ha.push_times[start:]
    return [b - a for a, b in zip(ts, ts[1:])]


def test_awake(hamib, tmp):
    print("awake reporting: the MMI runs with the ignition off (boot with the ignition off, drive, "
          "awake_reporting=0)")
    grace = max(ms(3000), 2000) / 1000

    # ---- boot with the ignition off (an unlock wakes the MMI): awake reporting from the start
    ha = FakeHA("leaf_ec_chain.pem", "leaf_ec.key")
    dsi = FakeDSI()
    t = f"{tmp}/boot_off"
    conf = f"{t}/c.conf"
    write_conf(conf, **awake_conf(t, ha, dsi, ignition_grace_ms=int(grace * 1000), first_push_delay_s=5))
    st = f"{t}/status"
    proc = subprocess.Popen([hamib, "-c", conf])
    try:
        check(wait_for(lambda: dsi.client, 5), "boot_off: connects")
        dsi.send([CLAMP_OFF, power(2), fuel(60)])
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup"), grace + 8)
        if check(r, "boot_off: startup push with the ignition off (0.3.8 stayed silent)"):
            j = r[1]
            check(j["ignition"] is False and j.get("awake") is True and "schema" in j
                  and j["sensors"].get("fuel_level") == 60,
                  "boot_off: ignition false, awake true, schema and the full set")
            check(ha.pushes[r[0]][0].get("connection") == "close", "boot_off: Connection: close (no kept connection)")
        check(not ha.find_push(lambda j: j["event"] == "ignition_off"), "boot_off: no ignition_off push (never on)")
        wait_for(lambda: status(st).get("awake") == "on", 3)
        s = status(st)
        check(s.get("awake") == "on" and s.get("parked") == "1" and s.get("control") == "off"
              and s.get("awake_reporting") == "1",
              f"boot_off: status awake=on parked=1 control=off ({s.get('awake')}, {s.get('parked')})")
        check(ha.ctl_attempts == 0, "boot_off: no control socket with the ignition off")

        # a change: pushed, at least awake_min_gap_s after the previous push
        n0 = len(ha.pushes)
        dsi.send(fuel(55))
        r = wait_for(lambda: ha.find_push(lambda j: j["sensors"].get("fuel_level") == 55, n0), 6)
        if check(r, "boot_off: a change is pushed"):
            check(r[1]["event"] == "update" and r[1]["ignition"] is False and r[1].get("awake") is True,
                  "boot_off: update, ignition false, awake true")
        # three changes within the gap: one push, the gap kept
        n1 = len(ha.pushes)
        dsi.send(fuel(54))
        time.sleep(0.3)
        dsi.send(fuel(53))
        time.sleep(0.3)
        dsi.send(fuel(52))
        r = wait_for(lambda: ha.find_push(lambda j: j["sensors"].get("fuel_level") == 52, n1), 6)
        check(r and r[0] == n1, f"boot_off: 3 changes within the gap -> 1 push ({len(ha.pushes) - n1})")
        g = gaps(ha, n0 - 1)
        check(g and min(g) >= 1.9, f"boot_off: pushes at least awake_min_gap_s (2 s) apart ({[round(x, 1) for x in g]})")

        # heartbeat without changes
        n2 = len(ha.pushes)
        r = wait_for(lambda: ha.find_push(lambda j: not j["sensors"], n2), 8)
        if check(r, "boot_off: heartbeat push without changes"):
            dt = ha.push_times[r[0]] - ha.push_times[r[0] - 1]
            # push_times is wall-clock time: WSL2 steps it by a second or two now and then
            # (seen: 6.2 s here while the daemon's log said 4.0 s), hence the upper margin
            check(3.5 <= dt <= 7, f"boot_off: heartbeat after awake_heartbeat_s (4 s): {dt:.1f} s "
                  f"(seq {ha.pushes[r[0] - 1][1]['seq']} -> {r[1]['seq']})")
            check(r[1].get("awake") is True, "boot_off: heartbeat says awake true")

        # tunnel_open with the ignition off: refused, no WebSocket
        ha.commands = [{"id": "tw1", "type": "tunnel_open", "ttl_s": 120}]
        r = wait_for(lambda: ha.find_push(lambda j: "tw1" in j.get("results", {})), 12)
        if check(r, "boot_off: tunnel_open answered"):
            check(r[1]["results"]["tw1"] == {"ok": False, "msg": "ignition off"},
                  f"boot_off: tunnel_open refused: {r[1]['results']['tw1']}")
        check(ha.ws_headers is None and ha.ctl_attempts == 0, "boot_off: no tunnel and no control socket opened")

        # the MMI power state says it goes down: one "awake": false push, then silence
        n3 = len(ha.pushes)
        t0 = time.time()
        dsi.send(power(0))
        r = wait_for(lambda: ha.find_push(lambda j: j.get("awake") is False, n3), 4)
        if check(r, "boot_off: power state off -> one push with awake false"):
            check(ha.push_times[r[0]] - t0 < 2.5, f"boot_off: at once ({ha.push_times[r[0]] - t0:.1f} s)")
        # the status file is written at most every 2 s; 6 s leaves room for a wall-clock step
        check(wait_for(lambda: status(st).get("awake") == "stopped", 6),
              f"boot_off: status awake=stopped ({status(st).get('awake')})")
        n4 = len(ha.pushes)
        time.sleep(7)  # beyond the 4 s heartbeat
        dsi.send(fuel(51))
        time.sleep(3)
        check(len(ha.pushes) == n4, f"boot_off: silence after the power state off ({len(ha.pushes) - n4} pushes)")

        # standby again (a door opened, the IOC keeps the MMI up): reports again
        dsi.send(power(2))
        r = wait_for(lambda: ha.find_push(lambda j: j.get("awake") is True, n4), 6)
        check(r and r[1]["sensors"].get("fuel_level") == 51, "boot_off: power state standby -> reports again")

        # the HMI dies (stream closed, port gone): silence, no "awake": false push
        n5 = len(ha.pushes)
        hmi_gone(dsi)
        check(wait_for(lambda: status(st).get("awake") == "stopped", 6), "boot_off: stream closed -> awake=stopped")
        time.sleep(7)
        check(len(ha.pushes) == n5, f"boot_off: silence after the stream closed ({len(ha.pushes) - n5} pushes)")
    finally:
        rc = stop_proc(proc)
        ha.close()
    check(rc == 0, "boot_off: SIGTERM, clean exit")
    log = open(f"{t}/hamib.log", errors="replace").read()
    check("awake reporting: the MMI runs with the ignition off" in log and "MMI power state off" in log
          and "awake reporting stopped: DSI stream closed" in log, "boot_off: transitions logged")

    # ---- drive: ignition on -> off (final push, then awake reports) -> on again; and the same
    #      drive with awake_reporting=0: silence while parked, as in 0.3.8
    for case in ("drive", "drive_awake_off"):
        ha = FakeHA("leaf_ec_chain.pem", "leaf_ec.key")
        dsi = FakeDSI()
        t = f"{tmp}/{case}"
        conf = f"{t}/c.conf"
        extra = {"settings": 1} if case == "drive_awake_off" else {}
        write_conf(conf, **awake_conf(t, ha, dsi, **extra))
        st = f"{t}/status"
        proc = subprocess.Popen([hamib, "-c", conf])
        try:
            check(wait_for(lambda: dsi.client, 5), f"{case}: connects")
            dsi.send([CLAMP_ON, power(1), fuel(60)])
            r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup"), 6)
            check(r and r[1]["ignition"] is True and "awake" not in r[1], f"{case}: startup push, no awake key")
            check(wait_for(lambda: ha.ctl_up is not None, 6), f"{case}: control socket up with the ignition on")
            time.sleep(grace + 0.2)  # beyond the post-connect grace
            n0 = len(ha.pushes)
            c0, a0 = ha.ctl_n, ha.ctl_attempts
            dsi.send([CLAMP_OFF, power(2)])
            r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_off", n0), 6)
            if check(r, f"{case}: ignition_off push"):
                j = r[1]
                check(j["ignition"] is False and j["sensors"].get("fuel_level") == 60,
                      f"{case}: ignition false, full set")
                if case == "drive":
                    check(j.get("awake") is True, f"{case}: ignition_off push says awake true")
                else:
                    check("awake" not in j, f"{case}: no awake key (the body of 0.3.8)")
            check(wait_for(lambda: ha.ctl_close == (1000, "ignition_off"), 4),
                  f"{case}: control closed with 'ignition_off' ({ha.ctl_close})")
            check(wait_for(lambda: status(st).get("parked") == "1", 4), f"{case}: parked")
            n1 = len(ha.pushes)
            dsi.send(fuel(50))
            if case == "drive":
                r = wait_for(lambda: ha.find_push(lambda j: j["sensors"].get("fuel_level") == 50, n1), 6)
                if check(r, f"{case}: a change with the ignition off is pushed"):
                    check(r[1]["ignition"] is False and r[1].get("awake") is True and r[1]["event"] == "update",
                          f"{case}: update, ignition false, awake true")
                    check(ha.pushes[r[0]][0].get("connection") == "close", f"{case}: Connection: close")
                check(status(st).get("awake") == "on" and status(st).get("control") == "off",
                      f"{case}: status awake=on control=off")
                time.sleep(5)  # a heartbeat goes out meanwhile
                check(ha.ctl_n == c0 and ha.ctl_attempts == a0, f"{case}: control socket not reopened while awake")
            else:
                time.sleep(7)  # beyond the 4 s heartbeats
                check(len(ha.pushes) == n1, f"{case}: silence while parked ({len(ha.pushes) - n1} pushes)")
                check(status(st).get("awake") == "off" and status(st).get("awake_reporting") == "0",
                      f"{case}: status awake=off awake_reporting=0")
            n2 = len(ha.pushes)
            dsi.send([CLAMP_ON, power(1)])
            r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_on", n2), 6)
            if check(r, f"{case}: ignition_on push"):
                check(r[1]["ignition"] is True and "awake" not in r[1], f"{case}: ignition true, no awake key")
                check(r[1]["sensors"].get("fuel_level") == 50 or case == "drive",
                      f"{case}: the change made while parked is delivered")
            check(wait_for(lambda: ha.ctl_n > c0, 6), f"{case}: control socket opened again")
            check(wait_for(lambda: status(st).get("awake") == "off" and status(st).get("parked") == "0", 4),
                  f"{case}: status awake=off parked=0")
        finally:
            rc = stop_proc(proc)
            ha.close()
        check(rc == 0, f"{case}: SIGTERM, clean exit")


def test_awake_stop(hamib, tmp):
    print("awake reporting: a shutdown signal aborts a push in flight; awake_max_s")
    grace = max(ms(3000), 2000) / 1000

    # ---- a push in flight when the power state says the MMI goes down: cut short, nothing after
    ha = FakeHA("leaf_ec_chain.pem", "leaf_ec.key")
    dsi = FakeDSI()
    t = f"{tmp}/abort"
    conf = f"{t}/c.conf"
    write_conf(conf, **awake_conf(t, ha, dsi, ignition_grace_ms=int(grace * 1000), first_push_delay_s=5,
                                  net_timeout_s=20))
    st = f"{t}/status"
    proc = subprocess.Popen([hamib, "-c", conf])
    try:
        check(wait_for(lambda: dsi.client, 5), "abort: connects")
        dsi.send([CLAMP_OFF, power(2), fuel(60)])
        check(wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup"), grace + 8), "abort: startup push")
        ha.delay = 8  # the next push waits for its response
        n0 = len(ha.pushes)
        dsi.send(fuel(40))
        check(wait_for(lambda: ha.find_push(lambda j: j["sensors"].get("fuel_level") == 40, n0), 6),
              "abort: push in flight")
        t0 = time.time()
        dsi.send(power(0))
        logf = f"{t}/hamib.log"
        aborted = wait_for(lambda: "push in flight aborted" in open(logf, errors="replace").read(), 3)
        dt = time.time() - t0
        check(aborted and dt < 2, f"abort: the push in flight is aborted at once ({dt:.1f} s, response due in 8 s)")
        check(wait_for(lambda: status(st).get("awake") == "stopped", 6), "abort: status awake=stopped")
        ha.delay = 0
        n1 = len(ha.pushes)
        time.sleep(7)
        check(len(ha.pushes) == n1 and not ha.find_push(lambda j: j.get("awake") is False),
              f"abort: nothing after it, not even an awake false push ({len(ha.pushes) - n1})")
    finally:
        rc = stop_proc(proc)
        ha.close()
    check(rc == 0, "abort: SIGTERM, clean exit")

    # ---- awake_max_s: one awake false push, then silence until the ignition is on
    ha = FakeHA("leaf_ec_chain.pem", "leaf_ec.key")
    dsi = FakeDSI()
    t = f"{tmp}/cap"
    conf = f"{t}/c.conf"
    write_conf(conf, **awake_conf(t, ha, dsi, ignition_grace_ms=int(grace * 1000), first_push_delay_s=5,
                                  awake_max_s=10))
    st = f"{t}/status"
    proc = subprocess.Popen([hamib, "-c", conf])
    try:
        check(wait_for(lambda: dsi.client, 5), "cap: connects")
        t0 = time.time()
        dsi.send([CLAMP_OFF, power(2), fuel(60)])
        check(wait_for(lambda: ha.find_push(lambda j: j["event"] == "startup"), grace + 8), "cap: startup push")
        r = wait_for(lambda: ha.find_push(lambda j: j.get("awake") is False), 16)
        if check(r, "cap: awake false push after awake_max_s"):
            dt = ha.push_times[r[0]] - t0
            check(grace + 9 <= dt <= grace + 14, f"cap: after about awake_max_s (10 s) of awake reporting ({dt:.1f} s)")
        check(wait_for(lambda: status(st).get("awake") == "stopped", 6), "cap: status awake=stopped")
        n0 = len(ha.pushes)
        dsi.send(fuel(30))
        time.sleep(7)
        check(len(ha.pushes) == n0, f"cap: silence afterwards ({len(ha.pushes) - n0} pushes)")
        dsi.send(CLAMP_ON)
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_on", n0), 6)
        check(r and r[1]["sensors"].get("fuel_level") == 30, "cap: ignition on: pushes again")
        n1 = len(ha.pushes)
        dsi.send(CLAMP_OFF)
        r = wait_for(lambda: ha.find_push(lambda j: j["event"] == "ignition_off", n1), 6)
        check(r and r[1].get("awake") is True, "cap: next ignition off: awake reporting again (own awake_max_s)")
    finally:
        rc = stop_proc(proc)
        ha.close()
    check(rc == 0, "cap: SIGTERM, clean exit")
    log = open(f"{t}/hamib.log", errors="replace").read()
    check("awake reporting stopped: awake_max_s reached" in log, "cap: logged")


def _map_ids():
    ids = set()
    with open(os.path.join(ROOT, "conf", "ha_sensors.map"), encoding="utf-8") as f:
        for ln in f:
            p = ln.split()
            if len(p) >= 3 and not ln.lstrip().startswith("#"):
                ids.add(p[2])
    return ids


MAP_IDS = _map_ids()


SCENARIOS = {
    "fixtures": lambda hamib, tmp: test_fixtures_have_no_vin(),
    "tls": test_tls,
    "dns": test_dns,
    "daemon": test_daemon,
    "events": test_events,
    "flap": test_flap,
    "tunnel": test_tunnel_unknown_and_loop,
    "final_retry": test_final_retry,
    "tunnel_bulk": test_tunnel_bulk,
    "tunnel_idle": test_tunnel_idle_messages,
    "recorder": test_recorder,
    "reboot": test_reboot,
    "location": test_location,
    "extra": test_extra,
    "engine": test_engine,
    "control": test_control,
    "control_dead": test_control_dead,
    "awake": test_awake,
    "awake_stop": test_awake_stop,
}
QUICK = ["fixtures", "tls", "events", "flap"]  # smoke set for `make test-quick`


def run_one(name, hamib):
    """Run one scenario in this process (own temp dir, ephemeral ports)."""
    tmp = tempfile.mkdtemp(prefix=f"hamib_e2e_{name}_")
    t0 = time.time()
    try:
        SCENARIOS[name](hamib, tmp)
    except Exception as e:  # a crash is a failure, not a silent skip
        check(False, f"{name}: exception {e!r}")
    finally:
        if FAILS:
            print(f"(log kept in {tmp})")
        else:
            shutil.rmtree(tmp, ignore_errors=True)
    print(f"@@RESULT {name} {CHECKS} {len(FAILS)} {time.time() - t0:.1f}", flush=True)
    return 1 if FAILS else 0


def main():
    """tests/e2e.py [--only a,b] HAMIB      all scenarios in parallel processes
       tests/e2e.py --one NAME HAMIB        one scenario in this process
       env HAMIB_E2E_SERIAL=1               one scenario at a time
       env HAMIB_E2E_TIME_SCALE=0.25        scale the ms timers and the waits tied to them"""
    args = sys.argv[1:]
    if args[:1] == ["--one"]:
        return run_one(args[1], os.path.abspath(args[2]))
    names = list(SCENARIOS)
    if args[:1] == ["--only"]:
        names = [n for n in args[1].split(",") if n]
        args = args[2:]
    unknown = [n for n in names if n not in SCENARIOS]
    if unknown:
        print(f"unknown scenario(s): {unknown}; known: {list(SCENARIOS)}")
        return 2
    hamib = os.path.abspath(args[0] if args else "build/host/hamib")
    serial = os.environ.get("HAMIB_E2E_SERIAL") == "1"
    t0 = time.time()

    def start(n):
        return subprocess.Popen([sys.executable, "-B", "-u", os.path.abspath(__file__), "--one", n, hamib],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    results = []
    if serial:
        for n in names:
            p = start(n)
            results.append((n, p, p.communicate(timeout=900)[0]))
    else:
        procs = [(n, start(n)) for n in names]
        for n, p in procs:
            results.append((n, p, p.communicate(timeout=900)[0]))

    checks = fails = 0
    for n, p, out in results:
        m = re.search(r"^@@RESULT \S+ (\d+) (\d+) ([\d.]+)$", out, re.M)
        print(re.sub(r"^@@RESULT .*\n?", "", out, flags=re.M), end="")
        if m:
            checks += int(m.group(1))
            fails += int(m.group(2))
            print(f"  [{n}: {m.group(1)} checks, {m.group(2)} failed, {m.group(3)} s]")
        else:
            fails += 1
            print(f"  FAIL {n}: no result (exit {p.returncode})")
    print(f"e2e: {checks} checks, {fails} failed ({time.time() - t0:.0f} s, "
          f"{'serial' if serial else 'parallel'}, time scale {SCALE:g})")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
