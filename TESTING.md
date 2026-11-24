# Test script (the 10 scenarios)

Setup: `cp .env.example .env`, fill `JWT_SECRET`, `FERNET_KEY`, an App Check key (README > Hybrid AI setup), then
`docker compose up --build -d` and `curl localhost:8000/health` -> `{"ok":true}`. Open http://localhost:8000.
Automated: `docker compose run --rm api pytest -q` (new: tests/test_v3_*.py).

1. **Web login** - Continue with Email, Create workspace (Google/GitHub buttons show only if configured).
2. **Connect AWS** - Cloud Accounts, Validate and connect (region us-east-1). Sidebar shows "AWS - us-east-1".
3. **Static portfolio** - New Chat: "build a static portfolio website". Approval card appears; Approve; wait for
   "Done", with the CloudFront URL and the line "re-checked against the cloud API".
4. **User-data EC2** - "+ Paste your files", paste a user-data script, "launch a web server with this user-data".
   Check the card lists the instance and the file; approve; open the output IP/URL.
5. **Lambda from description** - "create a lambda that returns the current time as JSON". Dora writes the code,
   the card shows handler.py under files; approve; ask "invoke it" (inspect) or open the function in the console.
6. **Azure on AWS account** - "create a storage account on Azure". With only AWS connected: "Connect Azure first in
   Cloud Accounts." No plan appears. (If a plan with azurerm resources is forced onto an AWS chat, the server rejects
   it at proposal and again at execution.)
7. **Missing permission** - remove `s3:CreateBucket` from the test user, build a bucket. Card: "Missing
   s3:CreateBucket", steps, exact policy JSON, Copy, Retry. Fix IAM, press Retry, approve the new plan.
8. **Memory** - open an old chat from the sidebar, ask "what happened?". Dora answers from the last 10 messages in
   full, the rolling summary of older ones and the live plan list (names, URLs, status).
9. **Telegram** - Channels, Generate link code, send `link CODE` to the bot, ask "what's my account?" then a build.
   You get the approval request and result in Telegram; chat approvals stay off unless an admin enables them.
10. **Per-chat switching** - connect a second account "AWS prod". In chat A: "switch to AWS prod eu-west-1".
    Header shows "AWS prod - eu-west-1"; the next plan card says AWS prod / eu-west-1. Chat B still shows the
    old account/region. Tick "Make this my default" in the switcher to change new chats.

Secret scanning: paste a file containing `AKIA...` or `password = "..."`: the chip turns red, the file is not stored,
and nothing deploys. Pasting a secret in the message text is redacted before it is saved or sent to the model.


# Hybrid acceptance tests (v4)

Automated: `pytest -q` covers snapshot dedup, upload-then-replace, failed uploads, offline sync idempotency, the retired
`/api/chat` endpoint, structured error codes and locale key parity.

Manual, in desktop Chrome 139+ (Nano tests need `chrome://flags/#prompt-api-for-gemini-nano-multimodal-input` enabled,
about 22 GB free disk and Gemini Nano downloaded from **user menu > Diagnostics > Download Gemini Nano**). An Android
phone cannot prove that Web Nano works.

0. **Diagnostics self-test.** User menu > Diagnostics. Click Test cloud model (expect `inferenceSource: in_cloud`),
   Test on-device model (expect `on_device`, or a clear "not available" on unsupported devices) and Test hybrid routing.
   Recent events list every turn with its model, source and latency.
1. **Login.** Continue with Email, type the email and password, press Enter: nothing is sent. Click **Sign in** once:
   exactly one `/api/auth/login` request (DevTools > Network). Double-clicking does not send a second one.
2. **Immediate chat.** Send a message: it appears at once, a thinking line shows progress, the reply streams in. A Stop
   button cancels it.
3. **Internet outage mid-project.** Connect an account, have a plan in a chat, wait for "Saved just now" in the status
   pill. DevTools > Network > Offline. The pill shows Offline within a few seconds. Ask "what's running?" (answered
   from the snapshot by Nano, or honestly "offline assistance unavailable on this device" plus facts copied from the
   snapshot) and "add a second bucket for backups" (saved as a draft). The Network tab shows no request to
   `firebasevertexai.googleapis.com` while offline.
4. **Model outage.** Set Remote Config `cloud_model_deep` to a non-existent model, or block
   `firebasevertexai.googleapis.com` in DevTools > Network request blocking. Send a build request. Dora shows a
   localized explanation with Retry / Answer from snapshot / Save as draft and never an invented answer. With only the
   deep model broken, Diagnostics shows `cloud.fallback` to the fast model and the reply still arrives.
5. **Failed snapshot upload.** Stop MinIO (`docker compose stop minio`) and trigger a snapshot (deploy something or wait
   5 minutes). The status panel shows the upload error, the previous snapshot is still listed as uploaded, and the
   local copy is still available offline. Restart MinIO; the next snapshot uploads and replaces it.
6. **Browser restart while offline.** Go offline, close Chrome completely, reopen Dora. The app opens from the service
   worker, the sidebar shows cached chats, the pill says Offline with the last snapshot time, and offline questions
   still use the cached snapshot.
7. **Reconnect with a queued draft.** From test 3 or 6, go back online. The pill shows Reconnecting, then Dora is
   ready. Offline turns are saved to their chats, a fresh snapshot is taken and the "You're back online" dialog lists
   the draft with Send / Delete / Later. Send continues it in the original chat against live cloud state.
8. **Languages.** User menu > Language > Français (or Italiano, Kiswahili). Navigation, status, errors, offline notices
   and the reconnect dialog switch language. With "Automatic", writing in French switches fixed strings to French.
