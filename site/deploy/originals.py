#!/usr/bin/env python3
"""Sends the original files of MycoMap.org's sequencing runs to private storage on Amazon S3, where they stay for good.

    originals.py FOLDER

specimens/new_runs.py leaves an archive in FOLDER for each run it reads. datamine-originals.timer runs this every hour. An archive is deleted here once S3 has taken it:
S3 checks it against its SHA-256 first. The key can add new files under one folder of the bucket and nothing else. /etc/datamine/originals.env holds it, with the
names of offsite.env and DATAMINE_OFFSITE_FOLDER, and only root can read it; without that file nothing is sent.
"""
import datetime
import glob
import http.client
import os
import sys

import offsite

LARGEST = 5 * 10**9                     # what S3 takes in one piece


def main(folder, settings, now):
    missing = [n for n in ("DATAMINE_OFFSITE_BUCKET", "DATAMINE_OFFSITE_REGION", "DATAMINE_OFFSITE_KEY", "DATAMINE_OFFSITE_SECRET", "DATAMINE_OFFSITE_FOLDER") if not settings.get(n)]
    if missing:
        print(f"not set in /etc/datamine/originals.env: {', '.join(missing)}", file=sys.stderr)
        return 1
    failed = 0
    for path in sorted(glob.glob(f"{folder}/run-*.tar")):
        name = os.path.basename(path)
        try:
            if os.path.getsize(path) > LARGEST:
                raise OSError("it is too large for one piece")
            new = offsite.send(path, settings, now, settings["DATAMINE_OFFSITE_FOLDER"].strip("/") + "/")
            os.remove(path)
            print(f"{name}: {'sent' if new else 'there already'}")
        except (OSError, http.client.HTTPException) as e:
            print(f"{name}: not sent: {e}", file=sys.stderr)
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], os.environ, datetime.datetime.now(datetime.timezone.utc)))
