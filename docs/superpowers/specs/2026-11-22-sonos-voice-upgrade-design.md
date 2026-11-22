# Sonos Voice Upgrade Design

The voice assistant should understand ordinary English and Hebrew requests against real Sonos rooms and Favorites. In particular, baby and lullaby requests should play the saved Bae Bee favorite when present.

## Approach

The approved design extends the shared Sonos caches so voice and MCP use the same household data and execution logic. A separate voice cache would reduce the initial changes in the service but would duplicate refresh and create inconsistent lookup results.

A background worker publishes a household snapshot at startup and every 60 seconds. Explicit refresh coalesces with background work. A failed refresh preserves the last successful data. Health reads cached availability and never polls tags directly. Fully resolved actions need zero Ollama calls. Remaining utterances use compact bilingual context and a strict, bounded JSON response from a warmed model.

Media resolution tries exact, fuzzy and phonetic, then semantic matches. An automatic clean media miss gets one recovery attempt in the same room. A spoken request for a specific source is honored. Voice confirmations use display names, while existing MCP action schemas still include their typed state. Sonos execution continues to honor volume guardrails and group coordination.

The keep-alive defaults to 24 hours and is configurable for the shared 6 GB GPU. Verification uses fake Sonos devices, mock HTTP responses, and outbound transport guards. Parser latency is measured locally. The sub-500-ms inference and sub-second end-to-end goals depend on the deployed GPU and speaker network.

