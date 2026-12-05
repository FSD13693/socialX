# Free / open-access deploy

SocialX currently runs **without login**. Anyone who can open the URL is an admin.

> Do **not** expose this on the public internet without a lock (VPN, Cloudflare Access, basic auth, IP allowlist).

## Local (no Docker)

```bash
# terminal 1 — API
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp -n .env.example .env
.venv/bin/python main.py

# terminal 2 — UI + /api/dms proxy
cd frontend
python3 -u serve_dms.py
```

Open http://localhost:7080/inbox.html

## One-command Docker (recommended free self-host)

From the repo root:

```bash
docker compose -f deployment/docker-compose.free.yml up --build -d
```

- App: http://localhost:7080/
- Also on: http://localhost:8080/
- Data persists in the `socialx_data` Docker volume (SQLite)

Stop:

```bash
docker compose -f deployment/docker-compose.free.yml down
```

## Free public URL (tunnel)

With the app running locally or in Docker:

```bash
# option A — Cloudflare quick tunnel (no account needed for a try)
cloudflared tunnel --url http://localhost:7080

# option B — ngrok
ngrok http 7080
```

Share the HTTPS URL it prints. Reminder: open access = anyone with the link is admin.

## Cheap VPS (always-on)

1. Create a small VM (Hetzner / DigitalOcean / Oracle free tier).
2. Install Docker.
3. Copy the repo and run `docker compose -f deployment/docker-compose.free.yml up --build -d`.
4. Point a domain / use the VPS IP on port 7080.
5. Optionally put nginx/Caddy + HTTPS + Cloudflare Access in front.

## What changed for auth

- No JWT / password / portal login.
- Backend auto-uses `open@socialx.local` as admin.
- Optional test headers: `X-Open-User-Email`, `X-Open-User-Role`, `X-Open-Username`.
