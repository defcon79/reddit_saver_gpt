# save_reddit

Save Reddit threads for offline reading using Reddit's public JSON endpoint.

## Features

- Retry + backoff for rate limits and connection errors.
- HTML output plus JSON sidecar for rebuilds.
- Batch mode with per-thread failure isolation.
- Parallel image downloads.
- Auto-generated `index.html`.
- Restore deleted post/comment content from old saved Old-Reddit HTML/MHTML files.
- Rich terminal dashboard (progress bar, current thread, counters, recent logs).

## Requirements

- Python 3.10+
- `requests`
- `lxml` (required only when using `--saved-folder`)
- `rich` (dashboard)

Install:

```bash
pip install requests lxml rich
```

## Usage

Single thread by URL:

```bash
python save_reddit.py "https://www.reddit.com/r/Python/comments/1abc123/example/"
```

Single thread by stub:

```bash
python save_reddit.py 1abc123
```

Batch file (each line can be URL or stub):

```bash
python save_reddit.py --batch urls.txt
```

With archive merge for deleted content:

```bash
python save_reddit.py 1abc123 --saved-folder /path/to/old_saved_pages
```

Discover mode (no targets): extract threads from saved folder and refetch all:

```bash
python save_reddit.py --saved-folder /path/to/old_saved_pages
```

Disable dashboard output:

```bash
python save_reddit.py --batch urls.txt --no-dashboard
```

Re-fetch and merge new comments into existing JSON/thread save:

```bash
python save_reddit.py 1abc123 --update
```

Rebuild one thread from JSON sidecar:

```bash
python save_reddit.py --from-json reddit_save/Python/Some_Title_1abc123.json
```

Rebuild all threads from JSON sidecars:

```bash
python save_reddit.py --rebuild-all
```

## Deleted-content restore behavior

- Fresh Reddit data is always fetched first.
- If a matching archive file is found by thread stub, archive data is parsed.
- Only deleted/removed entries in fresh data are restored from archive.
- Non-deleted entries are not replaced.
- Restored data is written to the output HTML and JSON sidecar with no special markers.

## Output structure

```text
reddit_save/
├── index.html
├── assets/
│   ├── style.css
│   └── script.js
├── img/<subreddit>/<stub>/
└── <subreddit>/<Title>_<stub>.html
   <subreddit>/<Title>_<stub>.json
```
