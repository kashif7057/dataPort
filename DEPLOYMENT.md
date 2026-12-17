# Free demo deployment

This deploys the static web app to Netlify and the FastAPI service to Render's
free web service. PostgreSQL remains on Neon. The API and database-backed job
worker run together on one Render instance because this project's extracts are
written to local files.

## Free-tier limitations

- The Render service can sleep after inactivity, so the first API request may
  take a while to respond.
- Render's free filesystem is ephemeral. Generated CSV downloads can disappear
  after a restart or redeploy; the UI may still show a completed request whose
  file is gone.
- A free web service is not an always-on production worker. Long extracts may
  be interrupted when the instance stops.
- Email is not configured by these deployment files. The app defaults to a
  local SMTP server, so notifications require an SMTP service and additional
  production SMTP configuration.
- This setup is for a demo, not production or sensitive real-world data.

## 1. Prepare the database

Create a Neon PostgreSQL database and retain both connection strings:

- Pooled connection string for `DATABASE_URL`.
- Direct (non-pooled) connection string for `DATABASE_URL_DIRECT`.

The database must allow the extensions used by the migrations. From a local
copy of the project, create `.env` from `.env.example`, fill in those database
URLs and generate strong values for `READER_DB_PASSWORD`, `JWT_SECRET`,
`PII_HMAC_KEY`, and `DEMO_USER_PASSWORD`. Never commit `.env`.

From `backend`, install dependencies and initialize the demo database:

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m dbtools.setup_all
```

`setup_all` creates the schemas, reader role, sample warehouse data, catalog,
and demo accounts. Use a new demo database: this command loads/rebuilds sample
data and creates shared-password demo accounts. Do not use real or sensitive
data in this free deployment.

## 2. Push the project to GitHub

Render Blueprints and Netlify Git deployments both need a Git repository.
Ensure `.env`, local virtual environments, `node_modules`, and generated exports
are excluded before pushing.

## 3. Deploy the API and worker on Render

In Render, create a Blueprint from the repository and select `render.yaml`.
It creates a free web service. Add these environment variables when prompted:

| Variable | Value |
|---|---|
| `DATABASE_URL` | Neon pooled connection string |
| `DATABASE_URL_DIRECT` | Neon direct connection string |
| `READER_DATABASE_URL` | Direct Neon URL for the `dataport_reader` user created by setup |
| `JWT_SECRET` | Random string, at least 32 characters |
| `PII_HMAC_KEY` | Random string, at least 32 characters; keep stable |
| `CORS_ORIGINS` | Netlify site origin, e.g. `https://your-site.netlify.app` |
| `APP_BASE_URL` | Same Netlify site origin |
| `GROQ_API_KEY` | Groq API key; needed for the AI assistant |

Wait for the backend service to deploy and note its public URL, for example
`https://dataport-api.onrender.com`. Confirm that
`https://YOUR-RENDER-HOST/api/health` returns `{"status":"ok"}`.

The worker and API are supervised in one Render service. `render.yaml` sets the
free plan and a temporary export directory deliberately; don't scale this
service horizontally because local files aren't shared between instances.

## 4. Deploy the frontend on Netlify

Import the same GitHub repository into Netlify. The included `netlify.toml`
sets the frontend directory, build command, and publish folder. In the Netlify
site's environment variables, set:

```text
VITE_API_BASE_URL=https://YOUR-RENDER-HOST
```

Replace the example with the actual Render URL, without a trailing slash, then
trigger a new deploy. The `CORS_ORIGINS` and `APP_BASE_URL` values on Render
must exactly match the published Netlify origin.

## 5. Smoke test

1. Open the Netlify URL and sign in with one of the demo accounts:
   `analyst@dataport.local`, `approver@dataport.local`, or
   `admin@dataport.local`.
2. Use the `DEMO_USER_PASSWORD` configured during database setup.
3. Check Render logs for both the API and worker starting without errors.
4. Preview a small query, submit an extract, and check its status in the app.
5. Remember that a CSV download is temporary and may be lost on a Render
   restart. Configure an SMTP provider separately if email notifications are
   required.
