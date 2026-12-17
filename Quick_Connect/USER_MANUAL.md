# Quick Connect — user manual

## What you type

On the **viewer** computer you only enter:

- Session ID (example: `407897315`)
- Password

You never enter a relay URL, IP address, or LAN name.

## Share (host)

1. Open Quick Connect → **Share this computer**.
2. Wait until status is **Ready**. The session ID is not usable before that —
   the app waits for a real `*.trycloudflare.com` hostname **and** public DNS.
3. Read the session ID and password to the person who will join.
4. Leave the window open while they are connected.

## Join (viewer)

1. Open Quick Connect → **Join a computer**.
2. Enter the session ID and password.
3. Click **Connect**.

The viewer looks up the host’s public tunnel URL automatically.

## If a previous session failed with Errno 11001

That error meant DNS could not resolve the hostname that was looked up
(empty ntfy topic, a placeholder like `….trycloudflare.com`, a LAN address,
or a dead tunnel).

Retry with this build:

1. On the **host**, Stop sharing, then Share again. Wait for **Ready**.
2. Use the **new** session ID and password (old IDs such as `407897315` die
   when the tunnel stops).
3. On the **viewer**, Connect with only that ID and password.

Do not type a `trycloudflare.com` URL anywhere.

## Rebuild on Windows

From `Quick_Connect`:

```
python -m pip install -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm QuickConnect.spec
```

Copy `dist\Quick Connect.exe` to your install folder if you use one.
This environment cannot copy files onto your PC.
