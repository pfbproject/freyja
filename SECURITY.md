# Security

## Reporting a vulnerability
Please **do not open a public issue** for a security problem. Use GitHub's
**private vulnerability reporting** on this repository (*Security* tab → *Report
a vulnerability*). Include the version, how to reproduce it and what it lets an
attacker do.

You will get an answer within 3 working days. A fix for a confirmed problem is
released as a PATCH version (1.0.x) and credited to you, unless you prefer
otherwise.

## Supported versions
Only the latest 1.x release gets security fixes.

## How Freyja protects your data
- **No default password.** Each new database gets a random administrator password,
  replaced on the first-start page. That page only works from the computer
  Freyja runs on.
- **Passwords** are hashed with PBKDF2-SHA256 and a salt per password. They cannot
  be read back.
- **Sign-in brake.** After 5 wrong passwords for one user code (20 on any codes)
  from one computer within 15 minutes, sign-in from there is refused for 15 minutes.
- **Every API route needs a permission.** A route without one is refused, and
  the app will not start with one missing.
- **Just this computer** answers only on 127.0.0.1, so nothing is reachable from
  the network. **Server for my team** uses HTTPS with its own certificate, and the
  firewall rule only opens the domain and private networks.
- **Same-origin only** by default. Other origins (a webshop) must be listed in
  `SM_ORIGINS`.
- **The change log** records who changed what, with the old and new values.
- **No backdoor.** Recovery (`admin_cli.py`) needs access to the computer that
  holds the database.

## What stays your responsibility
- Keep the server in a trusted network. Do not expose port 8443 to the internet
  without a VPN or a reverse proxy you manage.
- Set a second backup place, and check now and then that copies arrive there.
- Keep Windows updated, and install new Freyja versions when they come out.
