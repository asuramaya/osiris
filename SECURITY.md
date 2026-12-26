# Security

## Reporting a vulnerability

If you find a security issue, especially one that could leak data, expose secrets or let a
connector be abused, please open a private report (a GitHub Security Advisory) or email the
maintainer instead of filing a public issue. Please allow a few days before you disclose it.

## What Osiris is built for

Osiris is built for one person on one computer. It has no accounts, no sign-in and no
multi-user separation. Everything that can run programs as you on that computer is trusted, as it
is with any local development tool. Do not expose it to a network, and do not run it as a shared
service.

## What protects it

- **Listening address.** The memory server (port 8790), the console (port 8011), the database and
  the queue all listen on `127.0.0.1` only.
- **The console refuses other web pages.** A page open in your browser, or a name made to point at
  this computer, could otherwise ask the console for things. A guard in front of every route
  (`src/api/read_guard.py`) refuses a request whose `Host` is not this computer, whose `Origin` is
  not the console, or that the browser says comes from another site. Anything that changes data
  (POST, PUT, PATCH, DELETE) must come from a page of the console itself. A new route is
  guarded by default; the few open ones are listed in that file with the reason for each. Request
  bodies are size-limited.
- **The memory server's plain routes** (the ones hooks use, beside the protocol route `/mcp`) apply
  the same rule (`src/side_doors.py`). The protocol route is checked by its library.
- **The identity setting `OSIRIS_ACTOR` is a label** for who did something in the history. It does
  not control access.
- **Transcripts are encrypted at rest** with the soul key, which is sealed by systemd on the machine
  (and by its TPM chip where there is one), or kept in a file only you can read on a machine
  without systemd. Without the key the memory server
  and the worker refuse to start. Keys, backups and recovery are described in
  [docs/KEYS.md](docs/KEYS.md) and [docs/BACKUP.md](docs/BACKUP.md). Agents cannot create, rotate or
  recover the key; those steps need you at a terminal.

## Secrets

- API keys go in `.env` in the working folder or in `~/.config/osiris/install.env`. `.env` is
  ignored by git; check that nothing secret is committed before you push a fork.
- The cookie-lease feature stores browser session cookies encrypted at rest (Fernet), with the key
  in the operating system's keyring or, on a machine without one, in a file only you can read.
  A lease is tied to the address and browser it was made from.
- Connectors make outbound requests to third-party services under your keys and must respect those
  services' terms and rate limits. See [RESPONSIBLE_USE.md](RESPONSIBLE_USE.md).

## Keeping your data

The database is the source of truth. Back it up ([docs/BACKUP.md](docs/BACKUP.md)); everything else
can be restarted.
