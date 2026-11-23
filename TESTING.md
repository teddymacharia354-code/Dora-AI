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
