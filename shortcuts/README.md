# iOS Shortcut Setup

This document describes how to build the "Capture Reel" iOS Shortcut manually in the Shortcuts app.
The Shortcut appears in the iOS Share Sheet so you can send a reel URL directly from Instagram, TikTok, or YouTube.

---

## Prerequisites

- Fine-grained GitHub PAT (see "PAT Setup" below)
- Repo secrets configured (`DEEPGRAM_API_KEY`, `ANTHROPIC_API_KEY`, `INSTAGRAM_COOKIES`)
- Obsidian Git installed and pointed at `YOUR_USERNAME/obsidian-reels-capture`

---

## PAT Setup

1. Go to GitHub Settings > Developer settings > Personal access tokens > Fine-grained tokens.
2. Click "Generate new token".
3. Set name: `reels-capture-shortcut`.
4. Set expiration: 90 days (maximum recommended -- set a calendar reminder to rotate).
5. Under "Repository access", select "Only select repositories" and choose `YOUR_USERNAME/obsidian-reels-capture`.
6. Under "Permissions > Repository permissions", set:
   - **Contents: Read and Write** (required for `repository_dispatch`)
   - Metadata: Read (auto-enabled)
7. Generate the token and copy it.
8. Store it in iOS Keychain:
   - Open Shortcuts on iPhone.
   - Create a temporary shortcut.
   - Add action: "Set Keychain Item".
   - Set the key name to exactly: `reels-capture-pat`.
   - Run the shortcut once, paste your token when prompted.
   - Delete the temporary shortcut.

The token is now in your iOS Keychain, not in any Shortcut JSON that syncs to iCloud.

---

## Building the Shortcut

Create a new shortcut named "Capture Reel" in the Shortcuts app.
Enable it in Share Sheet under Shortcut Settings > Show in Share Sheet, with "URLs" selected as the input type.

### Steps (add in this order)

**Step 1 -- Receive input**
- Action: "Receive" / Share Sheet input
- Input type: URLs
- Variable: `shortcut_input`

**Step 2 -- Get URL text**
- Action: "Get text from [shortcut_input]"
- Variable: `url`

**Step 3 -- Ask for annotation (optional)**
- Action: "Ask for Input"
- Prompt: "Add a note (optional)"
- Input type: Text
- Default: (empty)
- Allow cancelling: yes (treat cancel as empty string)
- Variable: `note`

**Step 4 -- Get PAT from Keychain**
- Action: "Get Keychain Item"
- Key name: `reels-capture-pat`
- Variable: `pat`

**Step 5 -- Get current timestamp**
- Action: "Get Current Date"
- Format: ISO 8601 (or format date as `YYYY-MM-DD'T'HH:mm:ssZZZZZ`)
- Variable: `ts`

**Step 6 -- Detect source**
- Action: "If [url] contains instagram.com"
  - Set variable `source_hint` to `instagram`
- Otherwise if [url] contains tiktok.com
  - Set variable `source_hint` to `tiktok`
- Otherwise
  - Set variable `source_hint` to `youtube`
- End if

**Step 7 -- Build payload dictionary**
- Action: "Dictionary"
- Keys:
  ```
  event_type  = "capture-reel"
  client_payload = {
    url: [url variable],
    note: [note variable],
    source_hint: [source_hint variable],
    captured_at: [ts variable]
  }
  ```
- Variable: `payload`

**Step 8 -- POST to GitHub API**
- Action: "Get Contents of URL"
- URL: `https://api.github.com/repos/YOUR_USERNAME/obsidian-reels-capture/dispatches`
- Method: POST
- Headers:
  - `Accept`: `application/vnd.github+json`
  - `Authorization`: `Bearer [pat variable]`
  - `X-GitHub-Api-Version`: `2022-11-28`
  - `Content-Type`: `application/json`
- Request Body: JSON (select the `payload` dictionary)

**Step 9 -- Notify**
- Action: "Show Notification"
- Title: "Reel queued"
- Body: "Processing -- check vault in ~2 minutes."

---

## Expected GitHub API response

A successful dispatch returns HTTP 204 (No Content). The Shortcut's "Get Contents of URL" action will
return an empty response body. This is correct -- 204 means the event was accepted.

If you receive 401, your PAT is wrong or expired. If you receive 404, the repo name or event type is wrong.

---

## Refreshing Instagram Cookies

Instagram session cookies expire after approximately 30-60 days of static storage.
The capture workflow auto-opens a GitHub issue titled "Instagram cookies expired" when it detects an
authentication failure, so you will be notified automatically.

To refresh:

1. Install the "Get cookies.txt LOCALLY" Chrome extension or equivalent Firefox extension.
2. Log in to `instagram.com` in that browser.
3. Navigate to any Instagram reel page.
4. Click the extension icon and export cookies for `instagram.com`.
5. Copy the full content of the exported `cookies.txt` file.
6. Go to: `https://github.com/YOUR_USERNAME/obsidian-reels-capture/settings/secrets/actions`
7. Click the pencil icon next to `INSTAGRAM_COOKIES`.
8. Paste the new cookies content and save.
9. Close the "Instagram cookies expired" issue on GitHub.

Set a calendar reminder every 30 days to check and refresh proactively.

See also: https://github.com/vovinacci/instagram-cookie-generator for a Dockerised automated refresh tool.

---

## Debugging a Failed Capture

**Check the Actions tab first:**
- Go to https://github.com/YOUR_USERNAME/obsidian-reels-capture/actions
- Find the most recent "capture-reel" workflow run.
- Expand each step to see logs and error messages.
- The final "Job summary" step shows the pipeline exit code and JSON output.

**Common failure modes:**

| Symptom | Likely cause | Fix |
|---------|-------------|-----|
| Step fails with "login required" | Instagram cookies expired | Refresh cookies (see above) |
| Shortcut reports error | Bad PAT or expired PAT | Regenerate PAT, update Keychain |
| No new note in vault | Obsidian Git not pulling | Check Desktop Obsidian Git pull interval |
| Note written but empty summary | Deepgram/Anthropic key invalid | Check repo secrets |
| "Duplicate" in job log | Same reel shared twice | Expected behaviour, no action needed |

**Manual test run from terminal:**
```bash
gh workflow run capture.yml \
  -f url="https://www.instagram.com/reel/YOURREELID/" \
  -f note="test run" \
  -f source_hint="instagram"
```

Then watch the run:
```bash
gh run watch
```

**Local pipeline test (requires .env populated):**
```bash
cd reels-capture
python -m src.capture \
  --url "https://www.tiktok.com/@user/video/1234567890" \
  --note "local test"
```

---

## Obsidian Git Setup

On desktop (reliable, recommended primary surface):
1. Install Obsidian Git community plugin.
2. Go to plugin settings.
3. Set "Pull on startup": enabled.
4. Set "Pull interval (minutes)": 5.
5. Point the plugin at the `YOUR_USERNAME/obsidian-reels-capture` repo.
   (Either clone it directly as a vault, or add it as a subfolder using the "Vault Root" setting.)
6. Notes appear under `notes/reels/` within 5 minutes of capture.

On iOS (best-effort, read-only recommended):
- Use the Working Copy app to clone `YOUR_USERNAME/obsidian-reels-capture`.
- Configure Working Copy to sync its working copy folder to an Obsidian vault folder via the Files app.
- See: https://forum.obsidian.md/t/mobile-setting-up-ios-git-based-syncing-with-mobile-app-using-working-copy/16499
- Treat iOS Obsidian as read-only. Do not edit captured notes on iOS to avoid Obsidian Git conflicts.

**Dataview query to show recent captures:**
```dataview
TABLE creator, duration_s, captured_at
FROM #reels
WHERE transcription_quality = "good"
SORT date DESC
LIMIT 20
```
