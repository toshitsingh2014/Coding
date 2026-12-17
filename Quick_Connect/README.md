# Quick Connect

Internet-only remote session. The viewer types a **session ID** and **password**.
There is no LAN fallback and no user-entered relay URL.

## How it works

1. **Host** starts a local websocket server, opens a Cloudflare quick tunnel
   (`*.trycloudflare.com`), **waits until that hostname is a live public
   address**, then publishes the `wss://` URL to [ntfy.sh](https://ntfy.sh)
   on a topic derived from the session ID. If the Cloudflare name never
   appears in public DNS (some cloud IPs), it falls back to another public
   HTTPS tunnel. It never publishes a placeholder or LAN URL.
2. **Viewer** looks up that topic by session ID, **rejects** private/LAN/
   placeholder hosts, resolves the hostname (system DNS, then DNS-over-HTTPS /
   trycloudflare.com anycast IPs with SNI if Windows `getaddrinfo` / Errno
   11001 fails), and connects with TLS SNI set to the tunnel hostname.

Placeholder names such as `….trycloudflare.com`, empty ntfy payloads, and
RFC1918 addresses are never used as a websocket host — that is what caused
`[Errno 11001] getaddrinfo failed`.

## Run

```bash
cd Quick_Connect
python -m pip install -r requirements.txt
python -m quick_connect          # GUI
python -m quick_connect host     # share this computer
python -m quick_connect join SESSION_ID PASSWORD
```

`cloudflared` is downloaded into `tools/` on first share if it is not on PATH.

## Tests

```bash
python -m pip install -r requirements-dev.txt
python -m pytest tests -q
python -m pytest tests/test_live_tunnel_connect.py -q   # real tunnel, 3 cycles
```
