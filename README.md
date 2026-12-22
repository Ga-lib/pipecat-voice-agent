# VoiceForge — browser voice agent with Pipecat

A browser-based voice assistant built with the open-source Pipecat framework, Gemini Live speech-to-speech, and Daily WebRTC rooms. The backend runs remotely; the browser only needs microphone permission.

## Architecture
- FastAPI creates short-lived Daily rooms and separate bot/guest meeting tokens.
- Pipecat joins the room as the bot participant.
- Gemini Live handles real-time speech-to-speech conversation.
- The browser joins using Daily's JavaScript client and streams microphone audio.

## Free-tier deployment
1. Create a Daily developer account and obtain a Daily API key. Stay within its free allowance and do not add a payment card.
2. Create a Google AI Studio API key for Gemini Live. Keep billing disabled and verify that your project has free-tier access to models/gemini-live-1 before using it.
3. Create a Render Web Service from this repository using Docker and the Free instance. The included render.yaml defines the service.
4. Set APP_PASSWORD, GOOGLE_API_KEY and DAILY_API_KEY as Render secrets. Do not add them to GitHub.
5. Deploy and open the generated onrender.com URL. Enter your app password, allow microphone access and start a conversation.

## Important free-tier limitations
- Render free web services spin down after 15 minutes without inbound HTTP/WebSocket traffic and may take about a minute to wake. The browser sends periodic health requests during an active session; this uses free instance hours. The service is a prototype, not a 24/7 endpoint.
- Gemini Live quotas and model availability vary by account and region. Do not enable billing or configure a paid fallback. If free quota is not available, the voice agent will not start.
- Daily's published Video SDK allowance is 10,000 free participant-minutes per month. Do not add a payment card; monitor usage and stop testing before exhausting the free allowance.
- Render and Google have their own usage limits. This setup is not intended for production or high concurrency.
- Audio is sent to the selected AI provider. Do not use this demo for confidential conversations.

## Quality checks
GitHub Actions installs the pinned-compatible Pipecat dependency set, compiles the Python files, and imports the actual Gemini Live, Daily transport, PipelineTask, PipelineRunner, and FastAPI app modules on every push and pull request.

## Status
Initial implementation pushed. Live deployment and end-to-end audio verification still require your Daily and Google keys plus Render setup.