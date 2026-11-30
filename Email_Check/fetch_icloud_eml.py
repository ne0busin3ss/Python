#!/usr/bin/env python3
"""Interactively list recent iCloud Mail Junk & Quarantine messages and export as .eml."""

import argparse
from datetime import datetime, timezone
import email
from email import policy
from email.utils import parsedate_to_datetime
import getpass
import imaplib
from pathlib import Path
import re
import sys

IMAP_HOST = "imap.mail.me.com"
IMAP_PORT = 993
DEFAULT_FOLDERS = ["Junk", "Quarantine"]


def parse_date(raw_date: str) -> tuple[datetime, str]:
    if not raw_date:
        return datetime.min.replace(tzinfo=timezone.utc), "Unknown date"
    try:
        dt = parsedate_to_datetime(raw_date)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc), dt.astimezone().strftime("%Y-%m-%d %H:%M")
    except Exception:
        return datetime.min.replace(tzinfo=timezone.utc), raw_date[:16]


def safe_slug(text: str, max_len: int = 36) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", text or "no_subject").strip("_")
    return (slug[:max_len] or "no_subject").lower()


def extract_payload(fetch_data) -> bytes:
    for item in fetch_data:
        if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], bytes):
            return item[1]
    return b""


def quote_folder(folder: str) -> str:
    return f'"{folder}"' if " " in folder and not folder.startswith('"') else folder


def select_folder(conn: imaplib.IMAP4_SSL, folder: str) -> None:
    status, _ = conn.select(quote_folder(folder), readonly=True)
    if status != "OK":
        _, folders = conn.list()
        print(f"Could not open folder {folder!r}. Available iCloud folders:", file=sys.stderr)
        for line in folders or []:
            print(" ", line.decode(errors="replace"), file=sys.stderr)
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Export selected iCloud Mail messages as .eml (defaults to Junk + Quarantine)"
    )
    parser.add_argument(
        "-f",
        "--folder",
        action="append",
        help="IMAP folder to check; repeat for multiple (default: Junk and Quarantine)",
    )
    parser.add_argument(
        "-n",
        "--limit",
        type=int,
        default=15,
        help="Recent messages to inspect per folder (default: 15)",
    )
    parser.add_argument(
        "-o",
        "--out",
        type=Path,
        default=Path("."),
        help="Output directory (default: current dir)",
    )
    args = parser.parse_args()
    folders = args.folder if args.folder else DEFAULT_FOLDERS

    user = input("iCloud login (username or full @icloud.com address): ").strip()
    password = getpass.getpass("App-specific password: ").strip()

    try:
        with imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT) as conn:
            conn.login(user, password)

            entries = []
            counts = []
            for folder in folders:
                select_folder(conn, folder)
                status, data = conn.uid("SEARCH", None, "ALL")
                if status != "OK" or not data or not data[0]:
                    counts.append(f"{folder} (0)")
                    continue

                all_uids = data[0].split()
                counts.append(f"{folder} ({len(all_uids)})")
                recent_uids = [u.decode() for u in all_uids[-args.limit:]]

                for uid in recent_uids:
                    _, hdr_data = conn.uid(
                        "FETCH", uid, "(BODY.PEEK[HEADER.FIELDS (DATE FROM SUBJECT)])"
                    )
                    msg = email.message_from_bytes(
                        extract_payload(hdr_data), policy=policy.default
                    )
                    sort_dt, date_str = parse_date(str(msg.get("Date", "")))
                    sender = str(msg.get("From", "") or "(no sender)").replace("\n", " ").strip()
                    subject = str(msg.get("Subject", "") or "(no subject)").replace("\n", " ").strip()
                    entries.append((sort_dt, folder, uid, date_str, sender, subject))

            print(f"Mailboxes checked: {', '.join(counts)}\n")
            if not entries:
                print("No messages found.")
                return

            entries.sort(key=lambda item: item[0], reverse=True)
            folder_w = max(len(item[1]) for item in entries)

            for idx, (_, folder, _, date_str, sender, subject) in enumerate(entries, start=1):
                print(
                    f"[{idx:2d}] {date_str} | {folder:<{folder_w}} | "
                    f"{sender[:34]:<34} | {subject[:46]}"
                )

            choice = input(
                "\nEnter number(s) to save (e.g. 1 or 1,3), or 'q' to quit: "
            ).strip()
            if not choice or choice.lower() == "q":
                return

            picks = []
            for token in choice.split(","):
                token = token.strip()
                if not token.isdigit() or not (1 <= int(token) <= len(entries)):
                    print(f"Skipping invalid choice: {token!r}")
                    continue
                picks.append(entries[int(token) - 1])

            args.out.mkdir(parents=True, exist_ok=True)
            active_folder = None
            for _, folder, uid, date_str, _, subject in picks:
                if folder != active_folder:
                    select_folder(conn, folder)
                    active_folder = folder

                _, raw_data = conn.uid("FETCH", uid, "(BODY.PEEK[])")
                raw_bytes = extract_payload(raw_data)
                if not raw_bytes:
                    print(f"Warning: empty body returned for {folder} UID {uid}")
                    continue

                date_tag = re.sub(r"[^0-9]", "", date_str)[:8] or "nodate"
                folder_tag = safe_slug(folder, max_len=16)
                out_path = args.out / f"{date_tag}_{folder_tag}_uid{uid}_{safe_slug(subject)}.eml"
                out_path.write_bytes(raw_bytes)
                print(f"Saved: {out_path}")

    except imaplib.IMAP4.error as exc:
        print(f"IMAP error: {exc}", file=sys.stderr)
        print(
            "Tip: Use an App-Specific Password from account.apple.com, and try both "
            "your short iCloud username and full @icloud.com address.",
            file=sys.stderr,
        )
        sys.exit(1)


if __name__ == "__main__":
    main()