#!/usr/bin/env python3
"""Sends the copies that backup.py made to private storage on Amazon S3, for the day the server is lost.

datamine-offsite.timer runs it once a day, after the copies are made. It sends those of the last three days, so a day without a connection is
made up for. The key it uses can add new files and nothing else: it can't read, list, replace or delete (offsite-setup.sh). S3 deletes the files
after two weeks. /etc/datamine/offsite.env holds the bucket and the key, and only root can read it; without that file nothing is sent.
"""
import datetime
import hashlib
import hmac
import http.client
import os
import sys
import urllib.parse

import backup

DAYS = 3


def signed(method, host, path, headers, payload, region, key, secret, now):
    """The headers of a request to S3 with its signature (AWS Signature Version 4)."""
    time = now.strftime("%Y%m%dT%H%M%SZ")
    headers = {**headers, "host": host, "x-amz-content-sha256": payload, "x-amz-date": time}
    names = ";".join(sorted(headers))
    request = "\n".join([method, urllib.parse.quote(path), "", *(f"{n}:{headers[n]}" for n in sorted(headers)), "", names, payload])
    scope = f"{time[:8]}/{region}/s3/aws4_request"
    text = "\n".join(["AWS4-HMAC-SHA256", time, scope, hashlib.sha256(request.encode()).hexdigest()])
    step = ("AWS4" + secret).encode()
    for part in (*scope.split("/"), text):
        step = hmac.digest(step, part.encode(), "sha256")
    return {**headers, "authorization": f"AWS4-HMAC-SHA256 Credential={key}/{scope}, SignedHeaders={names}, Signature={step.hex()}"}


def send(path, settings, now, folder=""):
    """True if the file was sent, False if it was there already."""
    bucket, region = settings["DATAMINE_OFFSITE_BUCKET"], settings["DATAMINE_OFFSITE_REGION"]
    host = f"{bucket}.s3.{region}.amazonaws.com"
    name = f"/{folder}{os.path.basename(path)}"
    with open(path, "rb") as file:
        payload = hashlib.file_digest(file, "sha256").hexdigest()
        headers = signed("PUT", host, name, {"if-none-match": "*", "x-amz-server-side-encryption": "AES256"}, payload, region,
                         settings["DATAMINE_OFFSITE_KEY"], settings["DATAMINE_OFFSITE_SECRET"], now)
        file.seek(0)
        connection = connect(host)
        try:
            connection.request("PUT", name, body=file, headers={**headers, "content-length": str(os.path.getsize(path))})
            answer = connection.getresponse()
            text = answer.read(2000).decode(errors="replace")
        finally:
            connection.close()
    if answer.status == 412:
        return False
    if answer.status != 200:
        # S3's answer to a refused request can repeat the key's ID, so only its error code is written to the log.
        code = text.partition("<Code>")[2].partition("</Code>")[0]
        raise OSError(f"S3 answered {answer.status} {code}")
    return True


def connect(host):
    return http.client.HTTPSConnection(host, timeout=120)


def main(settings, now):
    missing = [n for n in ("DATAMINE_OFFSITE_BUCKET", "DATAMINE_OFFSITE_REGION", "DATAMINE_OFFSITE_KEY", "DATAMINE_OFFSITE_SECRET") if not settings.get(n)]
    if missing:
        print(f"not set in /etc/datamine/offsite.env: {', '.join(missing)}", file=sys.stderr)
        return 1
    today = now.date()
    recent = [c for c in backup.copies() if c[1] > (today - datetime.timedelta(days=DAYS)).isoformat()]
    failed = 0
    for name, date, path in recent:
        try:
            print(f"{name} of {date}: {'sent' if send(path, settings, now) else 'there already'}")
        except (OSError, http.client.HTTPException) as e:
            print(f"{name} of {date}: not sent: {e}", file=sys.stderr)
            failed += 1
    if not any(date == today.isoformat() for _, date, _ in recent):
        print("backup.py has made no copy today", file=sys.stderr)
        failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(os.environ, datetime.datetime.now(datetime.timezone.utc)))
