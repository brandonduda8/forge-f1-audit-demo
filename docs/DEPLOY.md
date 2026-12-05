# Deploying the audit demo

The demo runs as one container: `audit-demo/server.py` serves the web flow and
runs each audit as a background job. It needs no database, no persistent disk
and no API keys.

## Docker (any host)

```bash
docker build -t forge-audit-demo .
docker run --rm -p 10000:10000 forge-audit-demo
# open http://127.0.0.1:10000  (GET /health returns 200)
```

The image is `python:3.12-slim` plus the packages in `requirements.txt`. It
sets the paths the app reads from the environment:

| Variable | Value in the image |
|---|---|
| `BIND` | `0.0.0.0` |
| `PORT` | `10000` (a platform may inject its own) |
| `F1_DIR` | `/app/f1-audit-product` |
| `F1_SAMPLES` | `/app/f1-audit-product/samples` |
| `AUDIT_PYBIN` | `/usr/local/bin/python` |

## Render (free tier)

`render.yaml` is a Render Blueprint for a single web service on the free plan.

1. In the Render dashboard choose **New → Blueprint** and connect this repo.
2. Check that the plan shows **Free**, then apply. Render builds the
   `Dockerfile` and uses `/health` as the health check.
3. Open the service URL, start an audit, and download the PDF.

Free-tier services sleep after 15 minutes without traffic, so the first
request after a quiet spell takes 30 to 60 seconds. With 512 MB of RAM and
0.1 CPU, audits run one at a time comfortably; a browser-based engine
(Playwright or Chromium) would not fit.

## Secrets

None. If a later version adds email delivery or a model call, put those keys
in the host's environment settings, never in the repo.
