# VoiceForge — browser voice agent with Pipecat

A browser-based voice assistant built around the open-source Pipecat framework and WebRTC. It is designed to run on a remote host; the user does not install anything locally.

## Architecture
- Browser UI requests a short-lived room/token from the backend.
- Pipecat Python worker handles the real-time audio pipeline.
- WebRTC transport connects browser and agent.
- Provider adapters are isolated so free-tier speech/LLM providers can be changed without rewriting the pipeline.

## Free-tier reality
Pipecat is open source, but a continuously available WebRTC agent still needs compute, media transport, and speech/model inference. Free tiers have quotas, cold starts, or sleep limits. Do not enter a payment method or enable paid billing to use this demo. Provider keys are configured only as server secrets.

## Deploy
Use a free remote Python container host if its current free allowance supports the required long-running WebRTC process; otherwise the UI can be hosted free while the voice backend remains undeployed until a genuinely free compute/transport combination is available. Set secrets in the host dashboard, never in Git.

## Status
Initial scaffold. Browser voice requires provider credentials and a compatible remote runtime; no claim of live deployment is made yet.