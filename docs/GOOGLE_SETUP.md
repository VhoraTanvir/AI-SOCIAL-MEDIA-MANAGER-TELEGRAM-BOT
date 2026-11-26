# Connecting YouTube (Google OAuth)

You do this once, in your browser. The bot never sees your Google password; tokens are stored encrypted.

1. https://console.cloud.google.com → create a project (e.g. "smm-bot").
2. **APIs & Services → Library →** enable **YouTube Data API v3**.
3. **OAuth consent screen:** User type **External**. Add your own Google address as a **Test user**.
   Scopes: `.../auth/youtube.upload` and `.../auth/youtube.force-ssl`.
4. **Credentials → Create credentials → OAuth client ID → Web application.**
   Authorized redirect URI (exact, https): `https://<your-service>.onrender.com/oauth/google/callback`
5. Put the client ID/secret in your host's environment as `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`, redeploy.
6. In Telegram: `/connect_accounts` → **Connect YouTube** → approve with the Google account that owns the channel.

## Things that will surprise you (all from Google's policies, not this bot)
- **Testing-mode apps: refresh tokens expire after 7 days.** The bot then says "Reconnect your account". To stop this,
  set the consent screen's publishing status to **In production**. For your own account you'll click through an
  "unverified app" warning; that is expected.
- **Unaudited API projects upload as private.** Videos from API projects that haven't passed YouTube's API compliance
  audit are locked to private, whatever you request, and **scheduled publishing won't make them public**. The bot detects this
  and tells you after each upload. To lift it, apply for the audit: https://support.google.com/youtube/contact/yt_api_form
  (until then you can switch videos to public manually in YouTube Studio).
- **Quota:** default 10,000 units/day; one upload costs 1,600 (about 6 uploads/day). Resets at midnight Pacific time.
- **Scheduled videos are published by YouTube**, so the bot's emergency STOP cannot stop them after upload. To cancel one,
  change it in YouTube Studio.
- **Pinned comments can't be set via the API** (Phase 3 can post a comment, but you pin it manually).

## Large files
Telegram bots can only download files up to **20 MB**. For bigger videos send a direct **https link** (Dropbox share link,
S3/R2 presigned URL, your own server). Google Drive share links are not supported. For durable storage across restarts
configure `S3_*` variables; without them files sit on local disk, which free hosts wipe on restart (the bot then asks you to resend).
