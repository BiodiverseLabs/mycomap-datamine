# Saved results: how mycomap.org keeps, shows and cites DataMine's part of a MycoBLAST version

A saved result is one JSON file that holds a finished DataMine search: the matches, the samples each is in, the distance charts, the map, and the names,
validation and flags that MycoMap.org had that day. It never changes, and drawing it needs no search and no edition. Any merge percentage, region and view can
still be chosen on it. DataMine makes it on its own server, so nothing in it comes from a browser but the DNA and how far to look.

- `server/src/edition/whole.rs` and `server/src/results.rs` make and keep it.
- `web/assets/saved.js` answers the page's questions from it.

## The page, `https://datamine.mycomap.org/embed/search`, in a frame

It opens without a sign-in and says `{ type: 'ready', margins: false }`. Then it does nothing until it is told to.

**Show a saved result.** Nothing is searched and no name is looked up. No sign-in is needed.

```js
frame.contentWindow.postMessage({ type: 'show', result: 'AbCdEfGh12345678', view: 'modern', search: true }, 'https://datamine.mycomap.org');
```

- `result`: the ID, or the whole file as an object, if mycomap.org would rather show the copy it keeps. That also works if DataMine no longer has the file.
- `view`: `modern` or `classic`, as before.
- `search`: `true` if this person may make a new version. They can then change "Show matches", which searches again (see below), and get a DataMine link.
  Leave it out for a cited version and for readers who are not signed in: the page then stays on the saved result.

**Search again.** Needs a sign-in on datamine.mycomap.org, as before. Send this only when a person asks for it, or when a job has no saved result yet.

```js
{ type: 'search', name, bases, view, save: true, difference: 0.03 }
```

- `save: true` is new. Without it nothing is saved and all is as it was, so the page of today goes on working.
- `difference` is new: 0, 0.01, 0.02, 0.03 or 0.05. Send the one of the last version, so that a new version can be compared with it. Without it, it is what the page is set to, which is 0.03 at first.

**What it answers.** `shown`, `signed-out`, `failed`, `size` and `full` are as before. New:

| Message | When |
| --- | --- |
| `{ type: 'searching', difference }` | A search starts, also when the person changed "Show matches". What is on the page is no longer the saved result |
| `{ type: 'saved', result: { id, made, edition, difference, matches, sha256, bytes, packed_bytes } }` | The new result is saved. That takes longer than the search: usually under half a minute after `shown`, but allow two minutes. `made` is in seconds since 1970 |
| `{ type: 'not-saved', message }` | It could not be saved. The matches are on the page all the same |

## The server

**Fetch a saved result:** `GET https://datamine.mycomap.org/api/v1/saved-results/<id>`. No key or sign-in is needed: whoever has the ID can read it, and an ID is 96 random bits.

- The answer is the JSON file, packed with gzip if the request accepts that. The header `datamine-sha256` has the SHA-256 of the file as unpacked, the same as in `saved`.
- 404: there is no such result. One that nobody has opened is deleted after 90 days, and fetching it counts as opening it, so fetch it as soon as `saved` comes.
- **Compare `sequence` in the file with the job's own DNA before keeping it.** The ID comes from a browser, so it could be the ID of another search. The bases are as they were sent, without spaces.
- Keep the file. DataMine keeps results on its server but not in its backups, so mycomap.org's copy is the lasting one.

**For a citation,** the file has `edition` (the data edition), `specimens_read` (when newer specimens than the edition's were last read, or null), `made`, `difference` and `format` (now 1).
`matches` is how many matches the page says there are when it opens the result: in the modern view, with nothing else changed. The ITS1 and the ITS2 that the same
specimen has are one match there, so it is less than the totals of both regions together, and records that are not validated, are non-targets or come from the wrong
specimen don't count. Another view or region, or hiding likely errors, gives another number on the page. The `matches` in `shown` is smaller for common species, because it only
counts the closest ones, which are listed. The first results saved don't have `matches`: leave the number out for those.
`names.complete` is false if MycoMap.org could not be asked about every record; those names are from DataMine's copy.

**A server can also start a search itself:** `POST /api/v1/saved-results` with `{"sequence": "ACGT…", "difference": 0.03}` and a DataMine API key as `Authorization: Bearer …`. The answer is what `result` holds in `saved`.
`"genbank": "show"` also puts GenBank's close sequences in the file, which only DataMine's own page shows. `"likely_errors": "show"` also searches the sequences that are likely errors, which a search otherwise leaves out.
One person, or one key, can save 500 a day.

**Cited on DataMine itself.** `"cite": true` in the same request keeps the result for good, in a file of its own that the daily copies hold too, and
`https://datamine.mycomap.org/cited/<id>` shows it to anyone. The search page's "Cite this result" does this, 50 a day for one person. `"merged"` can go with it: the
options of `/api/v1/merged` (region, identity, likely_errors, non_fungi, specimens), for a sequence with more matches than a search lists. Its answer is then kept in the file as
`merged`, so that the page shows the same merged result as on that day. mycomap.org doesn't need it for its versions.
