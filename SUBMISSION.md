# Dora AI: #BuildHybridAI 2026 write-up (draft)

## Tagline
Build anything on cloud just by chatting, even when you're offline.

## Value proposition
Cloud engineers lose connectivity all the time: on a matatu, during a power cut, on a flight or on expensive mobile data. Today's cloud consoles and AI assistants stop working the moment the network drops. Dora keeps working. It answers questions about your AWS, Azure and GCP resources from an encrypted on-device snapshot and saves what you want to build as drafts. When you're back online, it shows what changed and continues each draft with your approval. Nothing is ever created without approval, online or offline.

## How we use Firebase AI Logic
- **Cloud (online):** `getGenerativeModel(ai, { mode: InferenceMode.ONLY_IN_CLOUD, model: "gemini-3.5-flash" })` with function calling. Gemini calls Dora's tools (list accounts, read-only cloud inspection, propose plan, OpenTofu deploy plan) through `/api/hybrid/tool`. The backend runs the tools and enforces approval rules, and it never holds a Gemini key.
- **On-device (offline):** `InferenceMode.ONLY_ON_DEVICE` with Gemini Nano in Chrome and a JSON `responseConstraint` (`intent`, `answer`, `draft_title`). Nano decides whether you're asking about your cloud or asking to build, and answers from the relevant snapshot rows.
- **Source transparency:** every reply shows a badge: Cloud • Gemini, On-device • Gemini Nano or Offline • from snapshot.
- **App Check:** `initializeAppCheck` is in the app (`app/static/hybrid.js`), with the reCAPTCHA Enterprise provider for production and a **localhost-only debug-token path** for development. The token is not returned by public configuration endpoints or enabled on the hosted demo. The rules accept debug tokens. **Enforcement is off for the demo only**. The demo does not expose or require a debug token. Enabling enforcement in production requires configuring an App Check provider.
- **Remote Config:** `cloud_model` and `snapshot_minutes` can be changed without redeploying.
- **Google Analytics for Firebase:** `cloud_turn`, `offline_turn`, `offline_ai_enabled`.

## Features
1. Chat to plan cloud infrastructure on AWS, Azure and GCP, then approve it. Approvals are hash-bound, destructive actions need a typed confirmation, and every result is verified.
2. Automatic snapshots of all connected accounts while online. Only `current` and `previous` are kept, encrypted with AES-GCM in IndexedDB using a non-extractable key, per user, and wiped on sign-out.
3. Offline answers from the snapshot, labelled with the snapshot time.
4. Offline drafts: build requests are saved and never executed offline.
5. On reconnect: a fresh snapshot, a diff (new, removed and changed resources), a notification and a "You're back online" dialog with Continue, Discard or Later for each draft. Continue re-plans against live data.
6. Installable PWA that opens with no network.

## Existing app and what's new
Dora existed before the submission period as a self-hosted, approval-gated AI cloud engineer (FastAPI, OpenTofu, multi-cloud, Telegram/Slack/WhatsApp channels) with a server-side LLM. It brings the core value to this project: safe, verified cloud changes from plain-language chat. Built during the submission period:
- The move to Firebase AI Logic (cloud Gemini with function calling, plus on-device Gemini Nano)
- The hybrid snapshot, draft and reconnect system
- App Check, Remote Config and Analytics
- The PWA
- Tests

## Platforms
Web (Chrome desktop 139+ for on-device Gemini Nano). Other browsers use cloud Gemini and a deterministic offline fallback.

## Links
- Code: https://github.com/teddymacharia354-code/Dora-AI (Apache 2.0)
- Demo: TODO hosted URL
- Video: TODO YouTube link (3 minutes or less)
