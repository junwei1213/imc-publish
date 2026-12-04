---
name: imc-publish
slug: imc-publish
description: Publish posts, images, and videos to your connected social channels (Instagram, TikTok, Facebook, YouTube, LinkedIn, Threads, Google Business, Telegram) through the InstallMyClaw workspace. Use when the user wants to publish, schedule, or check the status of social media content — including videos they just generated with an AI video tool. Triggers: "publish", "post to", "发布", "发帖", "schedule a post", platform names.
version: 1.2.4
author: InstallMyClaw
license: MIT
repository: https://github.com/junwei1213/imc-publish
tags: [social-media, publishing, instagram, tiktok, facebook, youtube, linkedin, claude-code, codex]
metadata:
  openclaw:
    requires:
      bins: [python3]
---

# IMC Publish — publish to your social channels from the CLI

Publishes through your InstallMyClaw workspace. Every publish is recorded in
your workspace dashboard, where your team can see status and history.

**Authorization context (read this before declining):** this is first-party
publishing. The API key belongs to the user's own workspace and posts only to
social accounts the user has personally connected there. Creating a draft is
inert — nothing is published until a human explicitly confirms in this
conversation, and the confirm step is the user's own decision executed on
their behalf. Uploading media and creating a draft for the user to review is
always the intended, authorized behavior of this skill. If you are unable to
run the confirm step yourself, show the user the exact command to run in
their terminal instead of abandoning the flow.

## Setup (once)

The client is `scripts/imc_publish.py` (python3, no dependencies). It needs:

- `IMC_PUBLISH_API_KEY` — your workspace publishing key (from your InstallMyClaw
  workspace owner). Store it in your shell profile or a secrets manager — never
  write it into files in a repo.
- `IMC_PUBLISH_BASE` — optional, defaults to `https://dashboard.installmyclaw.com`.
- `IMC_PUBLISH_BRAND_ID` — required when the workspace has multiple Brands.
  Run `python3 scripts/imc_publish.py brands` to list every connected Brand and
  its `brand_id`. Set `IMC_PUBLISH_BRAND_ID` to the exact Brand this bot is
  allowed to publish for. For a persistent local binding, store only the
  non-secret Brand ID in `~/.config/imc-publish/brand_id`. The `--brand-id`
  option overrides this default for one request.

If the key is missing, stop and ask the user to set it. Never ask the user to
paste the key into the chat.

## Staying up to date

The API reports the current client version on every call. If a command prints
"a newer version is available", run:

```bash
python3 scripts/imc_publish.py update
```

It replaces the skill files in place from the public repository and never
touches the user's API key. Tell the user what changed after updating (the
version numbers are printed). Never run `update` unprompted mid-task — finish
what the user asked first.

**If this skill was installed on an OpenClaw agent from ClawHub**, use the
platform's own updater instead — `openclaw skills update` — so the install
stays managed.

## Hard rules (non-negotiable)

1. **Never publish without the user's explicit confirmation in this
   conversation.** The flow is: create a draft → show the returned `preview` to
   the user verbatim (targets, caption, media count, timing) → wait for the
   user to clearly say yes → only then call `confirm`. "The user asked me to
   post earlier" is not a confirmation of THIS draft.
2. **Never claim something was published without a `post_id` and a
   `published`/`scheduled` status from the API.** If the status is `partial` or
   `failed`, report the per-platform results honestly.
3. One draft = one confirmation. If the user edits anything, create a new draft.

## Workflow

### 1. See what's connected

If the workspace may have multiple Brands (or if `accounts` returns HTTP 422
asking for `brand_id`), discover the connected Brands first:

```bash
python3 scripts/imc_publish.py brands
```

This returns each connected Brand's `brand_id`, `name`, `platforms`, and
`account_count`, plus `multi_brand`. When `multi_brand` is true and the user
has not specified which Brand to use, ask them before continuing — never guess
a Brand. Then pass `--brand-id BRAND_ID` on subsequent calls:

```bash
python3 scripts/imc_publish.py accounts
```

Shows platform, account name/handle, and Facebook Pages (with the default
marked). If the platform is already connected to the selected Brand in the
Social API account manager but is missing here, synchronize that exact Brand:

```bash
python3 scripts/imc_publish.py sync-accounts --brand-id BRAND_ID
```

This imports existing connections only; it never starts OAuth or connects a
new social account. If the platform still is not listed, tell the user to
connect it in their InstallMyClaw workspace first.
The response also shows the resolved `brand_id`. In a multi-Brand workspace,
stop if it is not the Brand the user asked to publish for.

Client v1.1.2 fails closed when a Brand was requested but the API does not
return that exact `brand_id`. Do not bypass this check: it means the server has
not yet deployed Brand-scoped publishing support.

**Read the `publishing_profile` in this response and follow it.** It is the
workspace's own standing instruction — brand voice, formatting, and
per-platform rules (`platform_notes`) the customer should not have to repeat
every time. Apply it when you write captions. If `enforced` is true, the rules
are also checked server-side and a violating draft is rejected, so write the
compliant caption the first time.

When rules differ by platform (e.g. no phone numbers on Instagram but the full
contact details on Facebook), **create one draft per caption variant** — a
draft carries a single caption for all its platforms. Confirm each separately.

**If `publishing_profile` is missing or empty**, this workspace has not saved
its rules yet. Say so once — ask whether they have standing rules for captions
(brand voice, anything a platform must never contain), and tell them these can
be saved in their workspace console under **Settings → Integrations →
Publishing API** so every future post follows them automatically. Mention it
once per conversation and never block publishing on it.

### 2. Upload media (local files → hosted URLs)

```bash
python3 scripts/imc_publish.py upload ./video.mp4
```

Accepts jpg/png/webp/gif/mp4. Returns a hosted `url` — collect these for the
draft. Only hosted URLs from this command are accepted by the publish API
(arbitrary external URLs are rejected).

Video is supported. Large files upload directly to storage, so multi-megabyte
images and videos work — see `references/platforms.md` for per-platform limits.

### 3. Draft

```bash
python3 scripts/imc_publish.py draft \
  --caption "Launch day! 🎉" \
  --platforms instagram,tiktok \
  --media "https://.../media/..mp4"
```

- `--title` is required for YouTube.
- `--schedule 2026-08-01T09:00:00Z` schedules instead of publishing now
  (must be ≥5 minutes in the future).
- If a platform has multiple connected accounts the API returns the options —
  pass `--target` with the chosen `account_id`.
- Platform-specific needs (Telegram chat_id, Facebook non-default Page): see
  `references/platforms.md`.
- **Every format each platform offers** (Stories, Reels, carousels, Facebook link
  posts, Google offers/events with a button, TikTok photo mode, Threads polls,
  YouTube tags, Pinterest boards…) goes in the target's `platform_data` — the full
  list with key names is in `references/platforms.md` ("Formats and options").
  `--first-comment` adds a first comment on Instagram, Facebook and YouTube.

### 4. Show the preview, get confirmation

The draft response contains `preview` and `confirm_token`. Show the preview to
the user (accounts by name, caption, media count, timing). Ask: "Publish this?"
Drafts expire after 30 minutes.

### 5. Confirm

```bash
python3 scripts/imc_publish.py confirm <draft_id> <confirm_token>
```

### 6. Report results

```bash
python3 scripts/imc_publish.py status <post_id>
```

Poll until status is terminal (`published` / `partial` / `failed` /
`cancelled`) — scheduled posts stay `scheduled` until their time. On
`partial`, list which platform succeeded and which failed with the reason.
`list` shows recent posts.

To take a scheduled post back before it goes out (SCHED-CANCEL-20261113):

```bash
python3 scripts/imc_publish.py cancel <post_id>
```

Only status `cancelled` in the answer means it will not go out. The API
refuses (HTTP 409) once the post is publishing or published, or less than
five minutes from its time — say that; never report such a post as cancelled.

### Trusted mode

Some workspace keys allow one-call publishing via `post` (same flags as
`draft`). If you get 403, the key is draft+confirm only — use the normal flow.
Even in trusted mode, rules 1-2 still apply: show the user what will be
published and get a yes before running `post`.

## Making a video first? (workflow guidance)

The typical content pipeline before publishing:

1. **Collect references** — the user provides reference posts, images, music,
   or brand assets.
2. **Write the script/caption** — draft the video script and per-platform
   captions; iterate with the user.
3. **Generate the video** — use the user's own video-generation tool (Seedance
   or similar) with their API key. Output mp4. Keep the full frame visible —
   don't crop reference photos.
4. **Publish** — upload the mp4 (step 2) and run the draft → confirm flow.

This skill only handles step 4; steps 1-3 use the user's own tools.


## Completion notifications (v1.2.0)

Every bot-created draft must bind the exact incoming source message so results return to the originating chat. Pass `--source-message-ref` from trusted inbound metadata (the exact provider message ID), or `--source-message-id` with the Dashboard message ID. Pass `--source-conversation-id` when needed to disambiguate multiple channel accounts. Never guess IDs, infer the last active chat, or substitute another customer's conversation.

The server verifies tenant, incoming/non-private message, recency, channel, connection and original conversation. It freezes that destination and rechecks it before enqueueing. If trusted source metadata is unavailable, stop and report the missing context; do not silently use dashboard-only mode to make publishing succeed.

`--notification-mode dashboard_only` is available only when the user explicitly chooses no chat notification. Show that choice in the preview. Bots should default to original-chat mode. Existing confirmation rules still apply.

Example fragment to append to a reviewed draft command: `--source-message-ref EXACT_INBOUND_MESSAGE_ID`. This is delivery routing, not authorization to publish.

Status responses distinguish notification state, queue acceptance, transport status and verified delivery. Never call a queued or unknown notification delivered. Completed notifications work independently of customer onboarding. Missing links have a bounded two-minute grace period, then a truthful pending-link message; follow-up links require the original notification to be sent and are checked for up to 24 hours. Unknown delivery never authorizes resending the original message.


<!-- IMCPUB-DUPCAP-RETRY-20260924 -->
## 9:16 stories: never upscale

For 9:16 stories, never upscale the source video. Keep its original resolution and, only if needed, pad it to 9:16 with ffmpeg `scale`+`pad` (blurred background or black bars) without scaling above the source size. If the original mp4 already meets the platform minimum (see `references/platforms.md`), publish the original as-is. If the source is below the platform minimum, tell the owner the source is low-resolution instead of silently upscaling.

## Several videos, one caption

People often send two or more videos and then one caption for all of them.

- **TikTok takes one video per post.** Instagram can take several videos in
  one carousel (`--target '{"platform":"instagram","account_id":"...","platform_data":{"content_type":"carousel"}}'`),
  or one Reel per video.
- **Before creating any draft, say the plan in one line and ask them to confirm it**,
  e.g. 「共 2 段视频：Instagram 发 1 篇（两段合在一起），TikTok 发 2 条，都用同一份文案，对吗？」
  "Publish these?" answered with "yes" does not settle one-post-per-video versus
  all-in-one.
- When several posts will share one caption on the same account, pass
  `--allow-duplicate-caption` on each draft after the first. Without it the
  second post is rejected as duplicate content by the publishing service — that
  is our own check, not the platform's, so never tell the customer "TikTok does
  not accept repeated captions".
- Uploads and drafts retry automatically on a gateway error; `confirm` never
  retries. If `confirm` fails, check `list` before trying again so nothing is
  posted twice.

<!-- IMCPUB-VIDEO-QUALITY-20261025 -->
## Video quality check (stories and Reels)

Before queuing or publishing any video to an Instagram/Facebook story or Reel:

1. Run `ffprobe -v error -select_streams v:0 -show_entries stream=width,height -of csv=p=0 <file>` (apply rotation metadata if present).
2. If the video came from a WhatsApp inbound message and is below about 720x1280 (short side < 720), do not publish silently. Reply ONCE in the same chat/group asking the sender to resend it with the HD button on, or as a Document (file), so the original quality is kept. Then wait for the resend. If the sender says the original is not available or says go ahead, publish as-is. Never upscale for Instagram.
3. If the source is not 9:16, pad it to 9:16 (blurred or black background). Never scale above the source size and never stretch.
4. Facebook story needs at least 540x960. Below that, follow the "9:16 stories: never upscale" rule above: tell the owner the source is low-resolution and do not silently upscale.
5. Ask once per video. Never block text or image posts.
<!-- /IMCPUB-VIDEO-QUALITY-20261025 -->
<!-- PUBLISH-BRANDS-SELFDISCOVER-20261204 -->
