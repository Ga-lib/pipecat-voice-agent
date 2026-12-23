# VoiceForge

[![VoiceForge checks](https://github.com/Ga-lib/pipecat-voice-agent/actions/workflows/checks.yml/badge.svg)](https://github.com/Ga-lib/pipecat-voice-agent/actions/workflows/checks.yml)

A voice assistant you talk to in the browser. It answers in real time, and you can interrupt it.

**Live:** <https://voiceforge-qdk5.onrender.com> (private, needs the app password; the first load can take a minute)

![VoiceForge during a conversation](docs/screenshot.png)

## How it works

```mermaid
flowchart LR
  B[Browser microphone and speaker] <-->|WebRTC| D[Private Daily room]
  D <--> P[Pipecat pipeline on the server]
  P <-->|speech to speech| G[Gemini Live]
  B -->|password| F[FastAPI] --> P
```

| File | Purpose |
| --- | --- |
| `bot.py` | The Pipecat pipeline between Daily and Gemini Live |
| `sessions.py` | Private rooms, access tokens, and the life of each conversation |
| `security.py` | Password check and failed-attempt limit |
| `main.py` | FastAPI routes and response headers |
| `static/` | Interface in plain HTML, CSS and JavaScript, with a pinned copy of `daily-js` 0.96.0 |

## How a session ends

One conversation runs at a time, to protect the free quotas. It ends when you press End, close the tab, stay silent for two minutes, or reach the 15-minute limit. It also ends if Gemini rejects the key or the quota runs out, and the page says so. The Daily room is deleted afterwards. If that fails, Daily removes it when it expires.

## Settings

| Variable | Required | Notes |
| --- | --- | --- |
| `APP_PASSWORD` | yes | Long and unique. Without it the API stays locked. |
| `GOOGLE_API_KEY` | yes | From Google AI Studio. Keep billing off to stay on the free tier. |
| `DAILY_API_KEY` | yes | From the Daily dashboard |
| `GEMINI_LIVE_MODEL` | no | Default `models/gemini-live-1` |
| `GEMINI_VOICE` | no | Default `Aoede` |
| `SESSION_MAX_SECONDS` | no | Default `900`, from 60 to 3600 |

## Deploy on Render (free)

`render.yaml` describes a free Docker web service. In Render choose **New → Blueprint**, select this repository, and enter the three secrets when asked. Later deploys wait for the GitHub checks to pass.

A free service sleeps after 15 minutes without traffic, so the first request can take about a minute. The page keeps the server awake during a conversation. `GET /health` shows `"configured": true` once the three secrets are set.

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env                                # then fill in the values
uvicorn main:app --env-file .env
```

Browsers allow the microphone only on HTTPS or `localhost`.

## Tests

```bash
ruff check . && pytest --cov=.
```

The tests run the real Pipecat pipeline and Gemini client against a local stand-in for Gemini Live. They check that the bot greets, plays audio, hears audio, and stops on time. No keys are needed. A full call through Daily and Google still needs real keys and is not part of CI.

## Limits

- Free quotas from Render, Daily and Google apply, and model availability can differ by country.
- Google may use free-tier audio to improve its products. Do not use it for confidential conversations.
