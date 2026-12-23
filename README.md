# VoiceForge

[![VoiceForge checks](https://github.com/Ga-lib/pipecat-voice-agent/actions/workflows/checks.yml/badge.svg)](https://github.com/Ga-lib/pipecat-voice-agent/actions/workflows/checks.yml)

A voice assistant you talk to in the browser. It answers in real time, and you can interrupt it.

**Live:** <https://voiceforge-qdk5.onrender.com> (press **Try a one-minute demo**, no password needed; the first load can take a minute)

![VoiceForge during a conversation](docs/screenshot.png)

## How it works

```mermaid
flowchart LR
  B[Browser microphone and speaker] <-->|WebSocket, raw audio| P[Pipecat pipeline on the server]
  P <-->|speech to speech| G[Gemini Live]
```

The browser sends 16 kHz microphone audio and plays the 24 kHz reply. When you interrupt, the server tells the browser to drop the audio that is still waiting. No calling service sits in between, so the only outside account you need is Google's.

| File | Purpose |
| --- | --- |
| `bot.py` | The Pipecat pipeline between the browser and Gemini Live |
| `sessions.py` | Runs one conversation at a time |
| `security.py` | Password check and failed-attempt limit |
| `demo.py` | Daily limits for the public demo |
| `main.py` | FastAPI routes and response headers |
| `static/` | Interface in plain HTML, CSS and JavaScript |

## How a session ends

One conversation runs at a time, to protect the free quotas. It ends when you press End, close the tab, stay silent for two minutes, or reach the 15-minute limit. It also ends if Gemini rejects the key or the quota runs out, and the page says so.

## Public demo

Visitors can talk for one minute without a password. To protect the free Gemini quota, each visitor gets 3 conversations a day and everyone together gets `DEMO_DAILY_LIMIT`. The counts are kept in memory, so they start again when the server restarts or wakes up. When the owner signs in, a running demo ends, so the owner never has to wait.

## Settings

| Variable | Required | Notes |
| --- | --- | --- |
| `APP_PASSWORD` | yes | Long and unique. Without it the API stays locked. |
| `GOOGLE_API_KEY` | yes | From Google AI Studio. Keep billing off to stay on the free tier. |
| `GEMINI_LIVE_MODEL` | no | Default `models/gemini-live-1` |
| `GEMINI_VOICE` | no | Default `Aoede` |
| `DEMO_DAILY_LIMIT` | no | Demo conversations per day for everyone. Default `0`, which turns the demo off. |
| `SESSION_MAX_SECONDS` | no | Default `900`, from 60 to 3600 |

## Deploy on Render (free)

`render.yaml` describes a free Docker web service. In Render choose **New → Blueprint**, select this repository, and enter the two secrets when asked. Later deploys wait for the GitHub checks to pass.

A free service sleeps after 15 minutes without traffic, so the first request can take about a minute. The page keeps the server awake during a conversation. `GET /health` shows `"configured": true` once both secrets are set.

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

The tests start the real server, pipeline and Gemini client, and talk to them over a real WebSocket. Only Gemini Live is replaced, by a local stand-in. They check the greeting, audio in both directions, interruptions, a rejected key, silence and the time limit. No keys are needed.

## Security

- The password is sent as the first message, not in the address, so it does not end up in logs.
- Only this site's own page can open the voice connection.
- What you say is not written to the server logs.
- Eight wrong passwords from one address block it for five minutes.

## Limits

- Audio travels over a WebSocket, which is simple and free but less forgiving than WebRTC on a weak connection.
- Headphones give the best result, because the browser has to remove the agent's voice from your microphone.
- Free quotas from Render and Google apply, and model availability can differ by country.
- Google may use free-tier audio to improve its products. Do not use it for confidential conversations.

## License

[MIT](LICENSE)
