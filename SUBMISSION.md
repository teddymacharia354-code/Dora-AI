# Dora AI: #BuildHybridAI 2026 write-up (draft)

## Tagline
Build anything on cloud just by chatting, even when you're offline.

## Value proposition
Cloud engineers lose connectivity all the time: on a matatu, during a power cut, on a flight or on expensive mobile data. Today's cloud consoles and AI assistants stop working the moment the network drops. Dora keeps working. It answers questions about your AWS, Azure and GCP resources from an encrypted on-device snapshot and saves what you want to build as drafts. When you're back online, it shows what changed and continues each draft with your approval. Nothing is ever created without approval, online or offline.

## How we use Firebase AI Logic
- **Cloud, ordinary conversation:** `getGenerativeModel(ai, { mode: InferenceMode.ONLY_IN_CLOUD, model: "gemini-3.5-flash-lite" })`, initialised once, streamed with `generateContentStream`, with function calling. Gemini calls Dora's tools (list accounts, read-only cloud inspection, propose plan, OpenTofu deploy plan) through `/api/hybrid/tool`. The backend runs the tools and enforces approval rules; it never holds a model key and calls no other model.
- **Cloud, only where needed:** `gemini-3.8-flash` for build requests and attachments, with one bounded fallback to the fast model on quota, overload or server errors.
- **On-device, offline:** `InferenceMode.ONLY_ON_DEVICE` with Gemini Nano in desktop Chrome, single turn, JSON `responseConstraint` (`intent`, `answer`, `draft`). Nano gets the request plus the relevant rows of the latest cached project snapshot. Nano is never initialised during online chat and never asked to do multi-turn chat or function calling.
- **Summaries:** `InferenceMode.PREFER_ON_DEVICE`, so chat summaries run locally when Nano is installed.
- **Proof of routing:** every turn records the SDK's `inferenceSource` (`in_cloud` / `on_device`) and latency on the Diagnostics page, which also has cloud, on-device and hybrid self-tests. The chat UI itself shows only "Dora is ready", "Offline" or "Reconnecting".
- **App Check:** the demo runs Firebase AI Logic with App Check enforcement Unenforced (`APPCHECK_ENFORCEMENT=unenforced`), so no reCAPTCHA key or debug token is required. Optional reCAPTCHA support via `initializeAppCheck` is there for deployments that enforce it. Diagnostics distinguishes intentionally disabled enforcement from a misconfiguration and never shows token values.
- **Remote Config:** `cloud_model`, `cloud_model_deep` and `snapshot_minutes` can be changed without redeploying; model values outside the server's allowlist of current Firebase AI Logic models are ignored.
- **Google Analytics for Firebase:** cloud turns, offline turns and snapshots.

## Features
1. Chat to plan cloud infrastructure on AWS, Azure and GCP, then approve it. Approvals are hash-bound, destructive actions need a typed confirmation, and every result is verified.
2. Automatic project snapshots: the first as soon as there is meaningful state, then every 5 minutes while online and after plans and deployments. Unchanged state is not re-uploaded. One snapshot per user at a stable S3 key, uploaded first and only then made current. An AES-GCM encrypted copy is cached in IndexedDB. The status panel shows created, uploaded, cached locally and available offline.
3. Offline answers from the snapshot by Gemini Nano, labelled with the snapshot time. Nano is used only in its officially supported languages (English, Spanish, Japanese, German, French). Where Nano is unavailable or the language is unsupported, Dora says so honestly, shows only facts copied from the snapshot and offers cloud Gemini once back online.
4. Offline drafts: build requests are saved and never executed offline. No cloud call is attempted while offline.
5. On reconnect: offline turns are synced to their chats, a fresh snapshot is diffed against the old one, and a "You're back online" dialog offers Send, Delete or Later for each draft. Send continues in the original chat against live data.
6. Structured, localized errors (English, French, Italian, Swahili, Spanish, German, Portuguese) with Retry, Answer from snapshot and Save as draft. No canned model answers.
7. Installable PWA that opens with no network, including after a browser restart.

## Existing app and what's new
Dora existed before the submission period as a self-hosted, approval-gated AI cloud engineer (FastAPI, OpenTofu, multi-cloud, Telegram/Slack/WhatsApp channels) with a server-side LLM. It brings the core value to this project: safe, verified cloud changes from plain-language chat. Built during the submission period:
- The move to Firebase AI Logic (cloud Gemini with function calling, plus on-device Gemini Nano)
- The hybrid snapshot, draft and reconnect system, Diagnostics page and localized errors
- App Check, Remote Config and Analytics
- The PWA
- Tests

## Platforms
Web. On-device Gemini Nano needs desktop Chrome 148+ (139-147 behind a flag) on Windows, macOS, Linux or ChromeOS Plus with 22 GB free disk; it has not yet been verified on physical hardware for this submission. Other browsers and Android use cloud Gemini online; offline they get snapshot facts and drafts, with an honest notice that offline assistance is unavailable on that device.

## Links
- Code: https://github.com/teddymacharia354-code/Dora-AI (Apache 2.0)
- Demo: TODO hosted URL
- Video: TODO YouTube link (3 minutes or less)
