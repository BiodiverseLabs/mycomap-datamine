# Speed test on a rented server

Times DataMine on a server that holds nothing else, in about a day. On hold since 26 December 2026: the phoenixNAP servers were out of stock.

Files: `test.sh` (the stages), `site.py` (times searches and checks the answers), `grow.rs` (makes larger made-up data).
They are also on the branch `claude/project-thread-r01txa`, folder `site/server-test`.

## Before it starts

Stephen orders the server and deletes it afterwards. Turning it off does not stop the billing.
Order it hourly, with Ubuntu 24.04 (Noble), RAID 1, the root size left blank, a public IP, and the public key `datamine-box`.
The private half is `~/.ssh/datamine_box` on Stephen's PC, so log in from there. Never copy it elsewhere.

## Steps

1. From Stephen's PC: `scp -i ~/.ssh/datamine_box test.sh site.py grow.rs ubuntu@IP:`, then `ssh -i ~/.ssh/datamine_box ubuntu@IP`.
2. `sudo bash test.sh setup`, then `sudo bash test.sh facts`. Look at `lscpu -e`: `site` copies the live server with 4 processors, `LIVE_CPUS=0-3`.
   They must be 4 separate full-speed cores. If 0 to 3 share cores (likely on the i9), name one from each, such as `LIVE_CPUS=0,2,4,6`.
3. Write `/data/links.txt`, one line a file: name, tab, address. Make the addresses with the AWS tool for presigned downloads: at most 25 a call, valid 15 minutes, so run `fetch` at once.
   They open private data: never post them. In the bucket `mycomap-datamine-pilot-471112623752`:

   | name in links.txt | key in the bucket |
   |---|---|
   | `2026-12-27-full.tar.gz` | `site/2026-12-27-full.tar.gz` (43 GB) |
   | `add/FILE`, for each file | `one-sample-format1/add/FILE` (18 files, 20 GB) |
   | `add.sha256` | `one-sample-format1/add.sha256` |
   | `shelved.sha256` | `one-sample-format1/shelved.sha256` |

   Amazon charges about $6 at most for the download. A second server can copy `/data/in` from the first.
4. `sudo bash test.sh fetch`
5. `sudo SUM=564bdb65b22bb0c8dea118655a1993e38f9e500e95c48718a361e0ad590df912 bash test.sh edition`
6. `sudo bash test.sh site`, then `update`, then `world`, one at a time.
7. `sudo bash test.sh heavy 6` for 6 hours of full load with checked results.
8. `sudo bash test.sh report` prints the logs, which are in `/data/log`. Copy that folder off, then ask Stephen to delete the server.

Start long stages with `sudo systemd-run --unit STAGE bash /home/ubuntu/test.sh STAGE` (add `--setenv=SUM=...` for `edition`), so that they go on if the connection drops.

## Compare with

AWS, 4 processors, 31 GB, slow disk, 26 December, new search files with likely errors, 18S and 28S on the disk: 1.39 s alone, 2.66 s with 4 at once, 11.8 s with 15 at once (54 searches a minute).
The same day's live data: 0.48 s alone, 13.9 s with 15 at once (44 a minute).

## Tried and not tried

Tried in a container with tiny made-up data: `setup` (without the firewall), `facts`, `fetch`, unpacking, splitting, `check`, `site`, `world`, `heavy`.
Not tried: adding the one-sample files, the comparison with the files made on AWS, `update`, the firewall, and anything at full size.

Say in the result:
- `world` uses made-up copies and times only the search engine, not the pages or the database.
- A day without errors does not prove that a processor is stable. This matters most for the i9-14900K; `facts` and `heavy` print its microcode.

## On another server

- **s4.c3.medium** (EPYC 4345P, 128 GB, 2 x 2 TB): as above.
- **s3.c3.large** (i9-14900K, 192 GB, 2 x 4 TB): set `LIVE_CPUS` as in step 2. Run `heavy` for as long as the rental allows.
- **s2.c2.large** (Xeon E-2388G, 8 cores, 128 GB, 2 x 1 TB, $0.40 an hour on 26 December): the same steps and settings.
  - The test needs about 300 GB (an estimate), so mirrored drives (RAID 1, 1 TB) are enough for it. Joined drives (RAID 0) give 2 TB, but one broken drive then loses everything. Choose them only if more room is wanted for the test.
  - For real use, 1 TB is tight: live data is 122 GB an edition, more than one is kept, and the worldwide data, Atlas and Library come on top.
  - It is an older processor than the EPYC, so its times say little about how fast the EPYC would be.
