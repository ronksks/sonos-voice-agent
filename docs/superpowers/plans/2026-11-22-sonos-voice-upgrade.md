# Sonos Voice Upgrade Implementation Plan

> Execute with superpowers:executing-plans and use a red-green test cycle for every task.

**Goal**

Resolve spoken Sonos requests against the household's saved media and execute common commands with minimal latency.

**Architecture**

SonosService owns the household snapshot and its refresh. The voice router reads one published snapshot, builds a deterministic or Ollama action plan, and uses the same Sonos operations as MCP.

**Tech stack**

Python 3.11, FastAPI, Pydantic, httpx, SoCo, pytest, and standard-library matching.

**Spec**

[Approved design](../specs/2026-11-22-sonos-voice-upgrade-design.md)

## Global constraints

- Use the isolated Git worktree and test only in-memory Sonos devices and mocked HTTP transports.
- Keep all audio playback and volume changes confined to fake devices.
- Preserve existing Siri response fields, MCP schemas, explicit rooms, and volume guardrails.
- Measure parser time and enforce an Ollama deadline in tests. Physical speaker and GPU response times require separate verification.

## Review focus

- Empty Favorites and failed refreshes must avoid request-time discovery loops.
- A room name inside a media title and bilingual conjunctions must keep their intended meaning.
- An unresolved explicit room must avoid selecting the default speaker.
- An explicit music source, ambiguous title, or unrelated media error must avoid accidental recovery playback.
- A stalled model and a compound request must have a bounded response and meaningful server telemetry.

### Task 1 — Shared snapshot and cached health

- [x] Add a pytest guard covering real discovery, requests, HTTPX and non-loopback socket connections.
- [x] Add failing tests for repeated cache-only health, a read-only explicit refresh, empty catalog, and last good snapshot after refresh failure. Run the focused tests and observe failures.
- [x] In `sonos_service.py`, implement `household_snapshot` and `refresh_household_cache()`. Publish room names, visible group membership, devices and cached Favorite objects together. In `agent.py`, start and stop one coalescing refresh worker; cache Ollama availability from background probes. Make normal health requests entirely in-memory.
- [x] Run the cache and existing MCP tests and record the result.

### Task 2 — Favorite resolution and bilingual routing

- [x] Write and run failing tests for the English and Hebrew command families, titled playback, the reported baby/lullaby variants, KAN 88 and GLGLZ aliases, ambiguous media, compound utterances and the 10 ms parser budget.
- [x] Implement `FavoriteCatalog` in `media_resolver.py` and the anchored patterns in `agent.py`. Index room and Favorite context outside the request path where practical. Keep exact titles ahead of fuzzy and semantic resolution. Keep keyword fallback for unsupported model responses.
- [x] Run resolver, parser, and MCP tests and record the result.

### Task 3 — Voice execution, model fallback, and Siri telemetry

- [x] Write and run failing integration tests for exact Favorite playback from the snapshot, one same-room recovery, source preservation, equivalent MCP playback, compact prompt context, model preload and deadline, shortcut replies, and command stage timings.
- [x] In `sonos_service.py`, provide cached-only voice lookups and optional lightweight action results. Preserve coordinator-aware execution and full typed MCP responses. In `agent.py`, apply shared resolution to model output, retry only a clean media miss, and add timing with a final request log.
- [x] In `config.py`, `.env.example`, `docker-compose.yml`, and `README.md`, wire and document 60-second refresh, 24-hour default keep-alive, `num_predict`, and a configurable fallback deadline. Include any new runtime module in `Dockerfile`.
- [x] Run the entire suite guarded against outbound traffic, check the diff, and review all requirements. Leave the tested changes on the isolated branch.

## Review and verification

The mocked regression tests caught duplicate refreshes, unknown rooms falling back to the default room, stale health after discovery failure, and replay after an ambiguous playback timeout. The fixes coalesce refreshes, retain last-good topology, report stale data in strict health, preserve explicit rooms and music sources, and limit direct-stream fallback to known Sonos queue incompatibility. A failed Ollama warm-up is retried in the background once the model is available.
