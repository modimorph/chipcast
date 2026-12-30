# History

This repository was re-created on 30 Dec 2026 from an earlier copy. History was rewritten before publication: machine-specific paths were generalised, commit authors and commit time zones were normalised, some wording was edited and clock times in prose were converted to UTC. Earlier commit ids do not resolve here.

- Every commit was rewritten, so commit SHAs differ from the earlier copy. SHAs cited inside files (docs, tests, cards, reports, the ledger and stamped manifests) are the earlier ones and do not resolve here. [`history-map.tsv`](history-map.tsv) maps each earlier commit SHA of `main` and `ledger` to its SHA here. Where a commit message named a kept commit by SHA, the rewrite updated it.
- Commit times are stored in UTC. Each instant is unchanged.
- Clock times written in prose (docs and commit messages) are given in UTC; each instant is unchanged. Recorded data, stamped files and test inputs keep the offsets they were written with.
- Issue and pull request numbers (#N) in files and commit messages refer to the earlier tracker, which is not public.
- Only `main` and `ledger` and the version tags were kept; other branches are not included.

## Withheld file and redacted copy

`research/oref/wp10-h1/manifest.json` and its RFC 3161 token `manifest.json.tsr` are withheld. A redacted copy is `research/oref/wp10-h1/manifest.redacted.json`: local paths were removed. The copy does not match the sha256 `61940e1c3360a3748ab1f2768a03b80a7a3f892f748823ce0471dad4f8a5a65e` pinned in `src/chipcast/oref_suite.py` and `suites/oref_h1.yaml`, and the token does not verify against it. Without `manifest.json` the suite `oref_h1` cannot be regenerated here; `tests/test_issue83_oref_h1.py` skips with a reason that points to this note. No hash or stamp was recomputed.

Two commit SHAs in `tests/test_scorefix_repeat_not_held_out.py` (`LEDGER_V02`, `LEDGER_H100`) name ledger states. They were replaced with the SHAs of the same ledger states here (see the map); the ledger files at those commits are byte-identical to the earlier ones.

Files differ from the earlier copy only where the rewrite edited paths, wording or prose times as described above. No other stamped file changed: each other `.tsr` and `.ots` file and the file it stamps, the ledger manifests, predictions, measurements and `ledger/settled.jsonl` keep their earlier bytes.
