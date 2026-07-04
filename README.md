# R2 Bucket Access Visibility

Tools for inspecting the layout of our Cloudflare R2 buckets, for planning and
access-review purposes.

## list_bucket_structure.py

Walks an entire R2 bucket (paginated `ListObjectsV2`) and prints its
"/"-delimited keys as a nested text tree, e.g.:

```
qqq-options-chain-data/
├── auth/
│   └── remember_token.json  [312B]
├── derived/
│   └── OIranges.csv  [48.2KB]
├── prices/
│   ├── qqq_intraday_20260618.csv  [9.8KB]
│   └── qqq_intraday_20260619.csv  [9.6KB]
├── raw/
│   ├── opex/
│   │   └── qqq_chain_20260619.csv  [301.4KB]
│   └── qqq_chain_20260618.csv  [298.1KB]
└── manifest.json  [1.1KB]

6 objects, 668.4KB total  (as of 2026-07-04 00:00:00 UTC)
```

No dashboard access needed -- just S3-compatible API credentials.

### Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then fill in the values below
```

Required environment variables (set in `.env` or your shell):

| Variable                | Description                          |
|-------------------------|---------------------------------------|
| `R2_ACCOUNT_ID`          | Cloudflare account ID                 |
| `R2_ACCESS_KEY_ID`       | R2 API token key ID                   |
| `R2_SECRET_ACCESS_KEY`   | R2 API token secret                   |
| `R2_BUCKET_NAME`         | Default bucket name (or use `--bucket`)|

### Usage

```bash
# Full tree of the default bucket
python list_bucket_structure.py

# Include object sizes and last-modified timestamps
python list_bucket_structure.py --sizes --modified

# Limit to a prefix, target a different bucket, and save to a file
python list_bucket_structure.py --bucket other-bucket --prefix raw/ --output tree.txt

# Collapse programmatically-named siblings (e.g. hundreds of timestamped
# snapshot files) into one summary line per naming pattern
python list_bucket_structure.py --sizes --modified --condense
```

`--condense` groups sibling files whose names differ only by digits (e.g.
`snapshot_082346489951.csv`, `snapshot_083447126115.csv`, ... ->
`snapshot_#.csv`) and collapses any group of `--group-threshold` (default 3)
or more into one line showing the file count, average/total size, and the
modified-time range:

```
├── intraday/
│   └── 20260623/
│       └── snapshot_#.csv  (320 files, ~36.1KB each, 11.3MB total, 2026-06-23 12:23:46 → 2026-06-23 20:14:53 UTC)
```

Credentials only need read access (`ListBucket` / `GetObject` are sufficient --
`GetObject` isn't even required, since only object metadata is read).
