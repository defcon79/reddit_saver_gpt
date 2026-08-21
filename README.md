# save_reddit

Offline Reddit saver using public JSON endpoints, with optional merge from old saved Old Reddit HTML/MHTML files.

## Install

```bash
pip install requests lxml rich
```

## Main usage

Single URL or stub:

```bash
python save_reddit.py "https://www.reddit.com/r/Python/comments/1abc123/example/"
python save_reddit.py 1abc123
```

Batch (URL or stub per line):

```bash
python save_reddit.py --batch batch_urls.txt
```

Use old saved files for deleted-content restore:

```bash
python save_reddit.py 1abc123 --saved-dir /path/to/saved_files
```

Discover mode (no targets, read all threads from saved folder):

```bash
python save_reddit.py --saved-dir /path/to/saved_files
```

Skip expensive merge while still using saved-dir for URL discovery:

```bash
python save_reddit.py --saved-dir /path/to/saved_files --skip-merge
```

Windows path example:

```bash
python save_reddit.py 1abc123 --base-dir "C:\\my\\dir\\reddit_save"
```

## Other commands

```bash
python save_reddit.py --from-json reddit_save/json/Python/Title_1abc123.json
python save_reddit.py --rebuild-all
python save_reddit.py --no-dashboard
```

## Subreddit batch downloader

Use `save_subs.py` with a config file to page through multiple subreddits and append downloads over time.

```bash
python save_subs.py --config subs_config.json
python save_subs.py --config subs_config.json --count 10
python save_subs.py --config subs_config.json --dry-run
```

Config format example: `subs_config.example.json`

Behavior:

- For each subreddit, fetches `K` posts from `new` or `top` (`t=all`) using `after` pagination.
- Next run continues from stored `after` token.
- Uses the same save pipeline and dedup behavior as `save_reddit.py`.
- Updates subreddit state in config after each run.
- Writes `save_subs_log.txt` and generates `sub_index.html`.
- `--dry-run` fetches subreddit listings and shows what would be processed (including next `after`) without downloading posts or writing config/index/log files.

## Output layout

```text
reddit_save/
├── index.html
├── assets/
├── img/<subreddit>/<stub>/
├── json/<subreddit>/<Title>_<stub>.json
├── threads/<subreddit>/<Title>_<stub>.html
└── threads_md/<subreddit>/<Title>_<stub>.md
```

## Notes

- Fresh Reddit data is fetched first.
- If a matching old saved file exists, only deleted post/comment content is restored.
- Non-deleted fresh content is not replaced.
- Media links in comments are downloaded and shown inline in output HTML.
- Giphy links are resolved to direct media URLs and downloaded when possible.