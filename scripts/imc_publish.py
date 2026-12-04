#!/usr/bin/env python3
"""IMC Publishing API client (stdlib only).

Environment:
  IMC_PUBLISH_API_KEY   required, workspace publishing key
  IMC_PUBLISH_BASE      optional, default https://dashboard.installmyclaw.com
  IMC_PUBLISH_BRAND_ID  recommended when a workspace has multiple Brands

Commands:
  brands                                   List Brands connected to this workspace
  accounts                                 List connected social accounts
  sync-accounts                            Sync accounts for one exact Brand
  upload <file>                            Upload local media, prints hosted URL
  draft --caption C --platforms a,b [...]  Create a draft, prints preview + confirm token
  confirm <draft_id> <confirm_token>       Publish a prepared draft
  post --caption C --platforms a,b [...]   One-call publish (trusted keys only)
  status <post_id>                         Check publish status (per-platform results)
  cancel <post_id>                         Take a scheduled post back before it goes out
  list [--limit N]                         Recent posts from this workspace
  update                                   Update this skill to the latest version
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import shutil
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

__version__ = "1.2.4"  # SCHED-CANCEL-20261113 PUBLISH-BRANDS-SELFDISCOVER-20261204

BASE = os.environ.get("IMC_PUBLISH_BASE", "https://dashboard.installmyclaw.com").rstrip("/")
SOURCE_TARBALL = "https://codeload.github.com/junwei1213/imc-publish/tar.gz/refs/heads/main"

# Set from the X-IMC-Latest-Version response header so the user learns about a
# new version through normal use instead of having to check.
_latest_seen: str | None = None


def _load_key() -> str:
    key = os.environ.get("IMC_PUBLISH_API_KEY", "").strip()
    if key:
        return key
    path = os.path.expanduser("~/.config/imc-publish/key")
    try:
        with open(path) as handle:
            return handle.read().strip()
    except OSError:
        return ""


KEY = _load_key()


def _load_brand_id() -> str:
    brand_id = os.environ.get("IMC_PUBLISH_BRAND_ID", "").strip()
    if brand_id:
        return brand_id
    path = os.path.expanduser("~/.config/imc-publish/brand_id")
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return ""


BRAND_ID = _load_brand_id()

MEDIA_MIME = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".mp4": "video/mp4",
}


def _die(message: str, code: int = 1) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    sys.exit(code)


_RETRY_HTTP_CODES = {502, 503, 504, 520, 521, 522, 523, 524}
_RETRY_WAITS = (5, 15, 30)


def _retry_wait(attempt: int, reason: str) -> None:
    wait = _RETRY_WAITS[min(attempt, len(_RETRY_WAITS) - 1)]
    print(f"publishing service unavailable ({reason}); retrying in {wait}s", file=sys.stderr)
    time.sleep(wait)


def _request(method: str, path: str, *, body: bytes | None = None, headers: dict | None = None, retries: int = 0):
    if not KEY:
        _die("IMC_PUBLISH_API_KEY is not set. Ask your workspace owner for a publishing key.")
    request = urllib.request.Request(
        BASE + path,
        data=body,
        method=method,
        headers={
            "Authorization": f"Bearer {KEY}",
            "Accept": "application/json",
            "User-Agent": f"imc-publish-skill/{__version__}",
            "X-IMC-Client-Version": __version__,
            **(headers or {}),
        },
    )
    global _latest_seen
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                _latest_seen = response.headers.get("X-IMC-Latest-Version")
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            _latest_seen = exc.headers.get("X-IMC-Latest-Version") if exc.headers else None
            raw = exc.read().decode("utf-8", "replace")
            if attempt < retries and exc.code in _RETRY_HTTP_CODES:
                _retry_wait(attempt, f"HTTP {exc.code}")
                continue
            try:
                detail = json.dumps(json.loads(raw), ensure_ascii=False, indent=2)
            except ValueError:
                detail = raw[:2000]
            _die(f"HTTP {exc.code} {path}\n{detail}", 2)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            reason = getattr(exc, "reason", exc)
            if attempt < retries:
                _retry_wait(attempt, str(reason))
                continue
            _die(f"cannot reach publishing service: {reason}", 3)


def _json_request(method: str, path: str, payload: dict, retries: int = 0):
    return _request(
        method,
        path,
        body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        retries=retries,
    )


def _print(data) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


# --- self-update --------------------------------------------------------------

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _version_tuple(value: str) -> tuple[int, ...]:
    parts = (value.strip().split(".") + ["0", "0"])[:3]
    try:
        return tuple(int(part) for part in parts)
    except ValueError:
        return (0, 0, 0)


def _version_hint() -> None:
    """Tell the user about a newer version; never update on its own."""
    if not _latest_seen or _version_tuple(_latest_seen) <= _version_tuple(__version__):
        return
    print(
        f"\nNote: imc-publish v{_latest_seen} is available (you have v{__version__}).\n"
        f"Update with: python3 {os.path.abspath(__file__)} update",
        file=sys.stderr,
    )


def _skill_version(path: str) -> str:
    try:
        with open(os.path.join(path, "SKILL.md"), encoding="utf-8") as handle:
            head = handle.read(4000)
    except OSError:
        return ""
    match = re.search(r"^version:\s*(\S+)", head, re.MULTILINE)
    return match.group(1) if match else ""


def _extract_verified(archive_path: str, dest: str) -> str:
    """Extract the release archive, refusing anything but plain files in-tree."""
    with tarfile.open(archive_path) as archive:
        for member in archive.getmembers():
            if member.name.startswith("/") or ".." in member.name.split("/"):
                _die(f"refusing unsafe path in archive: {member.name}")
            if not (member.isfile() or member.isdir()):
                _die(f"refusing non-regular entry in archive: {member.name}")
        archive.extractall(dest)
    roots = [
        os.path.join(dest, name)
        for name in os.listdir(dest)
        if os.path.isdir(os.path.join(dest, name))
    ]
    if len(roots) != 1:
        _die("unexpected archive layout")
    return roots[0]


def cmd_update(_args) -> None:
    installed = _skill_version(SKILL_DIR)
    if not installed:
        _die(f"{SKILL_DIR} does not look like an imc-publish install (no SKILL.md)")
    with tempfile.TemporaryDirectory() as tmp:
        archive_path = os.path.join(tmp, "source.tar.gz")
        try:
            with urllib.request.urlopen(SOURCE_TARBALL, timeout=120) as response:
                with open(archive_path, "wb") as out:
                    shutil.copyfileobj(response, out)
        except (urllib.error.HTTPError, urllib.error.URLError) as exc:
            _die(f"cannot download the update: {exc}", 3)
        source = _extract_verified(archive_path, os.path.join(tmp, "unpacked"))
        latest = _skill_version(source)
        if not latest or not os.path.isfile(os.path.join(source, "scripts", "imc_publish.py")):
            _die("downloaded archive is not a valid imc-publish release")
        if _version_tuple(latest) <= _version_tuple(installed):
            print(f"Already up to date (v{installed}).")
            return
        for extra in ("install.sh", "uninstall.sh"):
            path = os.path.join(source, extra)
            if os.path.exists(path):
                os.remove(path)
        shutil.copytree(source, SKILL_DIR, dirs_exist_ok=True)
    print(f"Updated imc-publish {installed} -> {latest} in {SKILL_DIR}")
    print("Your API key was not touched.")


def _brand_id(args) -> str:
    return str(getattr(args, "brand_id", None) or BRAND_ID or "").strip()


def _require_brand_scope(response: object, requested_brand_id: str) -> object:
    """Fail closed unless the API proves it honored the requested Brand."""
    if not requested_brand_id:
        return response
    acknowledged = ""
    if isinstance(response, dict):
        acknowledged = str(response.get("brand_id") or "").strip()
    if acknowledged != requested_brand_id:
        _die(
            "Publishing API did not acknowledge the requested Brand. "
            "Refusing to continue in this multi-Brand workspace; upgrade the API first.",
            4,
        )
    return response


def cmd_brands(_args) -> None:
    _print(_request("GET", "/v1/publish/brands"))


def cmd_accounts(args) -> None:
    brand_id = _brand_id(args)
    query = "?" + urllib.parse.urlencode({"brand_id": brand_id}) if brand_id else ""
    response = _request("GET", "/v1/publish/accounts" + query)
    _print(_require_brand_scope(response, brand_id))


def cmd_sync_accounts(args) -> None:
    brand_id = _brand_id(args)
    if not brand_id:
        _die("sync-accounts requires --brand-id or IMC_PUBLISH_BRAND_ID")
    response = _json_request("POST", "/v1/publish/accounts/sync", {"brand_id": brand_id})
    _print(_require_brand_scope(response, brand_id))


def cmd_upload(args) -> None:
    path = args.file
    if not os.path.isfile(path):
        _die(f"file not found: {path}")
    ext = os.path.splitext(path)[1].lower()
    mime = MEDIA_MIME.get(ext) or mimetypes.guess_type(path)[0]
    if mime not in set(MEDIA_MIME.values()):
        _die(f"unsupported media type: {ext} (use jpg/png/webp/gif/mp4)")
    size = os.path.getsize(path)
    if size > 100 * 1024 * 1024:
        _die("file exceeds the 100MB upload limit")
    with open(path, "rb") as handle:
        raw = handle.read()
    _print(
        _request(
            "POST",
            "/v1/publish/media",
            body=raw,
            headers={"Content-Type": mime, "X-Filename": os.path.basename(path)},
            # Media is content-addressed, so a repeated upload is harmless.
            retries=3,
        )
    )


def _draft_payload(args) -> dict:
    payload = {
        "caption": args.caption,
        "platforms": [item.strip() for item in args.platforms.split(",") if item.strip()],
        "publish_now": not args.schedule,
    }
    mode = getattr(args, "notification_mode", "original_chat")
    message_id = getattr(args, "source_message_id", None)
    message_ref = getattr(args, "source_message_ref", None)
    conversation_id = getattr(args, "source_conversation_id", None)
    if mode == "original_chat" and not (message_id or message_ref):
        _die("Source message is required for completion notifications. Pass --source-message-id or --source-message-ref from trusted inbound context. Use --notification-mode dashboard_only only when the user explicitly chooses no chat notification.")
    payload["notification_mode"] = mode
    for key, value in (("source_message_id", message_id), ("source_message_ref", message_ref), ("source_conversation_id", conversation_id)):
        if value is not None:
            payload[key] = value
    if args.title:
        payload["title"] = args.title
    if args.media:
        payload["media_urls"] = [item.strip() for item in args.media.split(",") if item.strip()]
    if args.schedule:
        payload["scheduled_at"] = args.schedule
    if args.language:
        payload["language"] = args.language
    brand_id = _brand_id(args)
    if brand_id:
        payload["brand_id"] = brand_id
    targets = []
    for raw in args.target or []:
        try:
            targets.append(json.loads(raw))
        except ValueError:
            _die(f"--target must be JSON, got: {raw}")
    if targets:
        payload["targets"] = targets
    if getattr(args, "allow_duplicate_caption", False):
        payload["allow_duplicate_caption"] = True
    if getattr(args, "first_comment", None):
        payload["first_comment"] = args.first_comment
    return payload


def cmd_draft(args) -> None:
    payload = _draft_payload(args)
    # An unconfirmed draft publishes nothing, so retrying one is safe.
    response = _json_request("POST", "/v1/publish/drafts", payload, retries=2)
    _print(_require_brand_scope(response, str(payload.get("brand_id") or "")))


def cmd_confirm(args) -> None:
    _print(
        _json_request(
            "POST",
            f"/v1/publish/drafts/{int(args.draft_id)}/confirm",
            {"confirm_token": args.confirm_token},
        )
    )


def cmd_post(args) -> None:
    payload = _draft_payload(args)
    response = _json_request("POST", "/v1/publish/posts", payload)
    _print(_require_brand_scope(response, str(payload.get("brand_id") or "")))


def cmd_status(args) -> None:
    _print(_request("GET", f"/v1/publish/posts/{int(args.post_id)}"))


def cmd_cancel(args) -> None:
    """Take a scheduled post back. The API refuses (HTTP 409) once the post is publishing, published,
    or less than five minutes from its time: nothing that is out is ever deleted here.
    Cancelling a cancelled post answers it as it is, so a gateway hiccup is safe to retry."""
    _print(_request("POST", f"/v1/publish/posts/{int(args.post_id)}/cancel", retries=2))


def cmd_list(args) -> None:
    _print(_request("GET", f"/v1/publish/posts?limit={int(args.limit)}"))


def _add_draft_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--notification-mode", choices=["original_chat", "dashboard_only"], default="original_chat")
    parser.add_argument("--source-message-id", type=int)
    parser.add_argument("--source-message-ref", help="exact provider message ID from trusted inbound context")
    parser.add_argument("--source-conversation-id", type=int)
    parser.add_argument("--caption", required=True)
    parser.add_argument("--platforms", required=True, help="comma-separated, e.g. instagram,tiktok")
    parser.add_argument("--title", help="required for youtube")
    parser.add_argument("--media", help="comma-separated hosted media URLs (from `upload`)")
    parser.add_argument("--schedule", help="RFC3339 UTC time, e.g. 2026-08-01T09:00:00Z")
    parser.add_argument("--language", help="content language hint, e.g. en / zh")
    parser.add_argument("--brand-id", help="override IMC_PUBLISH_BRAND_ID")
    parser.add_argument(
        "--allow-duplicate-caption",
        action="store_true",
        help="allow a caption another post already uses (e.g. several videos under one caption)",
    )
    parser.add_argument(
        "--first-comment",
        help="posted as the first comment right after publishing (Instagram, Facebook, YouTube)",
    )
    parser.add_argument(
        "--target",
        action="append",
        help='JSON per platform when needed, e.g. \'{"platform":"telegram","account_id":"...","platform_data":{"chat_id":"-100123456"}}\'',
    )


def main() -> None:
    parser = argparse.ArgumentParser(prog="imc-publish", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    brands = sub.add_parser("brands", help="list Brands connected to this workspace")
    brands.set_defaults(fn=cmd_brands)

    accounts = sub.add_parser("accounts")
    accounts.add_argument("--brand-id", help="override IMC_PUBLISH_BRAND_ID")
    accounts.set_defaults(fn=cmd_accounts)

    sync_accounts = sub.add_parser("sync-accounts")
    sync_accounts.add_argument("--brand-id", help="override IMC_PUBLISH_BRAND_ID")
    sync_accounts.set_defaults(fn=cmd_sync_accounts)

    upload = sub.add_parser("upload")
    upload.add_argument("file")
    upload.set_defaults(fn=cmd_upload)

    draft = sub.add_parser("draft")
    _add_draft_args(draft)
    draft.set_defaults(fn=cmd_draft)

    confirm = sub.add_parser("confirm")
    confirm.add_argument("draft_id")
    confirm.add_argument("confirm_token")
    confirm.set_defaults(fn=cmd_confirm)

    post = sub.add_parser("post")
    _add_draft_args(post)
    post.set_defaults(fn=cmd_post)

    status = sub.add_parser("status")
    status.add_argument("post_id")
    status.set_defaults(fn=cmd_status)

    cancel = sub.add_parser("cancel", help="take a scheduled post back before it goes out")
    cancel.add_argument("post_id")
    cancel.set_defaults(fn=cmd_cancel)

    listing = sub.add_parser("list")
    listing.add_argument("--limit", default=20)
    listing.set_defaults(fn=cmd_list)

    sub.add_parser("update", help="update this skill to the latest version").set_defaults(fn=cmd_update)

    parser.add_argument("--version", action="version", version=f"imc-publish {__version__}")

    args = parser.parse_args()
    args.fn(args)
    _version_hint()


if __name__ == "__main__":
    main()
