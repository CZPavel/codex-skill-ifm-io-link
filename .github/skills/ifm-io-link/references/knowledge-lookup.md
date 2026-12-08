# Verified local KB lookup

Keep full vendor evidence and machine outputs outside Git. `ifm_kb_lookup.py` is
a stdlib CLI adapter to DATA Grab, not a document processor or second search index.
It uses the existing `search.sqlite3` FTS5 index and delegates `validate-machine`
and `search` to `python -m manual_pipeline.dataset`. Select the actual DATA Grab
Python with `--python`; check that runtime's help before use.

```powershell
python scripts/ifm_kb_lookup.py C:\kb\machine 'AL1304' '/pdin/getdata' --evidence C:\kb\evidence --python C:\grab\Scripts\python.exe
python scripts/ifm_kb_lookup.py C:\kb\machine 'PQI' --evidence C:\kb\evidence --model AL1304 --document-id DOCUMENT_ID
```

Several short query arguments are searched independently and deduplicated.
Default `--mode phrase` delegates exact substring lookup and preserves punctuation
in paths/indices; `--mode terms` uses FTS terms. Filters `--model`, `--firmware`,
`--source-sha256`, `--document-id` map exactly to DATA Grab product, version, source
hash and document identity. Missing metadata produces no match; do not infer a FW
from an article number. `--firmware` filters document version metadata and is only
useful when that metadata actually denotes firmware scope.

By default the adapter validates the full supplied dataset and machine projection.
For a large, already indexed package, add `--use-verified-index`. This uses DATA
Grab's `evidence_verified` index, checks the dataset-to-projection manifest binding
and verifies the returned evidence files and source bindings by SHA-256. The result
reports which scope was checked. Every accepted hit needs an in-root evidence file,
record number and source locator or source unit. Inspect the returned source SHA,
locator, evidence class and pending/review status before making a claim.
Structural integrity does not certify technical truth. Rebuild stale indexes using
DATA Grab `index MACHINE --output INDEX --evidence EVIDENCE --rebuild`.
