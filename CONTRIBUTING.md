# Contributing to Freyja

Thank you for taking the time. Freyja is small on purpose: plain Python
(FastAPI), one SQLite file, plain HTML and JavaScript, no build step. Please keep
it that way.

## Reporting a problem
Open an issue on GitHub with:
- what you did, what you expected, what happened;
- the version (Parameters > General) and how it is installed (*Just this
  computer*, *Server for my team*, or from the source);
- the last lines of `data/logs/freyja.log` if Freyja stopped.

**Never attach a database or customer documents**: they hold real people's data.
For a security problem, see [SECURITY.md](SECURITY.md) instead of an issue.

Questions and ideas go to GitHub Discussions. You can also use the **Rate Freyja**
button in the app.

## Changing the code
1. Fork, then branch from `main`.
2. Run it: `start.bat` on Windows, or see *Run it from the source* in the README.
3. Run the tests before and after your change:
   ```bash
   pip install pytest httpx
   python -m pytest          # from the project folder; py -m pytest on Windows
   ```
   Every test runs on a fresh temporary database. Add a test for what you change.
4. Open a pull request saying **why** as well as what.

## The house rules
These are what make Freyja trustworthy. A pull request that breaks one will not be merged.
- **Stock only changes through movements.** Never write a stock quantity directly.
- **Every API route has a permission** in `ROUTE_PERMS` (`backend/auth.py`). An
  unlisted route is refused at startup.
- **Every change to master data is logged** (`audit.track`).
- **Database changes go through `backend/upgrade.py`**, so an existing customer
  database upgrades itself at the next start, after a backup.
- **No new dependency** without a strong reason. The standard library comes first.
- **Plain words on screen.** The people using it run warehouses and workshops.
  Say what to do, not what went wrong inside.
- **One standard product.** No customer-specific branches. Make it a setting, or
  leave it out.

## Licence
By contributing you agree your contribution is licensed under GPL-3.0, like the
rest of Freyja (see [LICENSE](LICENSE) and [COPYRIGHT](COPYRIGHT)).
