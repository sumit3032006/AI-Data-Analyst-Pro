"""Raw socket diagnostic to smtp.gmail.com: check TCP connect + greeting arrival with timeouts."""
import socket
import time

for host, port in [("smtp.gmail.com", 587), ("smtp.gmail.com", 465), ("smtp.gmail.com", 25)]:
    t0 = time.time()
    try:
        s = socket.create_connection((host, port), timeout=5)
        print(f"[raw] {host}:{port} TCP connect OK in {time.time()-t0:.2f}s")
        s.settimeout(15)
        try:
            data = s.recv(1024)
            print(f"[raw] {host}:{port} greeting after {time.time()-t0:.2f}s: {data[:120]!r}")
        except Exception as e:
            print(f"[raw] {host}:{port} greeting recv failed: {type(e).__name__}: {e}")
        finally:
            s.close()
    except Exception as e:
        print(f"[raw] {host}:{port} TCP failed: {type(e).__name__}: {e}")
