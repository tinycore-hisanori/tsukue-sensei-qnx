"""tunnel.py — keep an SSH reverse tunnel open so a parent can reach the possess page from outside.

    Pi (QNX)  ──ssh -R 127.0.0.1:18080 → 127.0.0.1:8080──►  VPS (nginx, HTTPS + password)  ◄── phone

Only outgoing SSH from the Pi: nothing is opened on the home router. On the VPS the key is locked to
`restrict,port-forwarding,permitlisten="127.0.0.1:18080"`, so it cannot open a shell or other ports.
Settings (state.json / env):  TUNNEL_HOST (empty = off), TUNNEL_USER, TUNNEL_PORT, TUNNEL_KEY.
"""
import os, subprocess, time
from common import cfg, event

HOST = str(cfg("TUNNEL_HOST", "118.27.25.9"))
USER = str(cfg("TUNNEL_USER", "tsukue-tunnel"))
REMOTE = str(cfg("TUNNEL_REMOTE", "127.0.0.1:18080"))
LOCAL = str(cfg("TUNNEL_LOCAL", "127.0.0.1:8080"))
KEY = str(cfg("TUNNEL_KEY", "/data/tsukue/secrets/tunnel_key"))
KNOWN = "/data/tsukue/secrets/tunnel_known_hosts"


def main():
    if not HOST or not os.path.exists(KEY):
        event("tunnel", "tunnel_off", reason="no host" if not HOST else "no key")
        while True:                      # idle; SLM keeps us alive, a restart picks up new settings
            time.sleep(3600)
    backoff = 5
    while True:
        cmd = ["ssh", "-N", "-T", "-i", KEY, "-R", f"{REMOTE}:{LOCAL}",
               "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes",
               "-o", "ServerAliveInterval=20", "-o", "ServerAliveCountMax=3",
               "-o", f"UserKnownHostsFile={KNOWN}", "-o", "StrictHostKeyChecking=accept-new",
               "-c", "aes128-ctr", "-m", "hmac-sha2-256",     # the ciphers that are reliable on this QNX image
               f"{USER}@{HOST}"]
        t0 = time.time()
        event("tunnel", "tunnel_start", host=HOST)
        p = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        up = time.time() - t0
        event("tunnel", "tunnel_down", code=p.returncode, up_sec=round(up), err=(p.stderr or "")[-200:])
        backoff = 5 if up > 60 else min(backoff * 2, 300)
        time.sleep(backoff)


if __name__ == "__main__":
    main()
