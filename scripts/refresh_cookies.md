# Refreshing Instagram Cookies

Instagram session cookies stored in the `INSTAGRAM_COOKIES` repo secret expire after approximately 30-60 days.
The capture workflow auto-opens a GitHub issue when it detects authentication failure.

## Export New Cookies

### Chrome (recommended)

1. Install the "Get cookies.txt LOCALLY" extension:
   https://chrome.google.com/webstore/detail/get-cookiestxt-locally/cclelndahbckbenkjhflpdbgdldlbecc
2. Log in to `instagram.com` in Chrome using your normal Instagram account.
3. Navigate to any Instagram page (e.g. `https://www.instagram.com/`).
4. Click the extension icon.
5. Select `instagram.com` in the dropdown.
6. Click "Export" to download `instagram.com_cookies.txt`.
7. Open the file in a text editor -- confirm it starts with `# Netscape HTTP Cookie File`.

### Firefox

1. Install the "cookies.txt" add-on:
   https://addons.mozilla.org/en-US/firefox/addon/cookies-txt/
2. Log in to `instagram.com`.
3. Click the extension icon and download cookies for `instagram.com`.

## Update the Repo Secret

1. Open: https://github.com/YOUR_USERNAME/obsidian-reels-capture/settings/secrets/actions
2. Click the pencil (edit) icon next to `INSTAGRAM_COOKIES`.
3. Open the exported `cookies.txt` in a text editor.
4. Select all content (`Cmd+A`) and paste into the secret value field.
5. Click "Update secret".

## Verify

Trigger a test capture:
```bash
gh workflow run capture.yml \
  -f url="https://www.instagram.com/reel/KNOWN_PUBLIC_REEL_ID/" \
  -f source_hint="instagram"

gh run watch
```

If the "Cookie health check" step passes and the reel downloads, the new cookies are working.

## Close the Issue

If GitHub opened an "Instagram cookies expired" issue automatically, close it once the new cookies are confirmed working:
```bash
gh issue list --label "cookies-expired"
gh issue close <number>
```

## Rotation Schedule

Set a calendar reminder every 30 days to proactively refresh cookies before they expire.
The exact lifetime varies (2 weeks to 90 days depending on account activity) but 30 days is a safe rotation interval.

## Automated Refresh (advanced, optional)

For fully automated cookie refresh, see:
https://github.com/vovinacci/instagram-cookie-generator

This is a Dockerised Selenium/headless-Firefox tool. It requires a persistent Docker host (not GitHub Actions),
so it is out of scope for this project's free-infrastructure goal. A VPS or home server running Docker Compose
could run it on a schedule and update the GitHub secret via the API.
