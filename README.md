# Folio Batches

Build separate, auditable batches of text from an explicitly selected local JSONL export. A new filter run can share an output parent with older runs without inheriting their files. Each finished directory includes the exact input list, one reason per omitted file, and an inventory of the records written. Runs work offline with Python 3.10 or later and its standard library.

## Try it

Use the two fictional exports bundled in this repository.

```sh
python folio_batches.py build "examples/Project [1]" runs --batches 3
python folio_batches.py build "examples/Project [1]" runs --batches 3 --min-bytes 100
python folio_batches.py build "examples/Project [1]" runs --min-bytes 2000
```

The commands print JSON. Use the specific `run` path from the response for the next step. The three example runs include two, one and zero files respectively. The first run still holds both of its original batches after the third command. Never combine files from different runs when consuming one selection.

```sh
python folio_batches.py check "runs/run-REPLACE_WITH_THE_RETURNED_ID"
python -B -m unittest -v test_folio_batches
```

A successful build or check exits 0 and prints counts. Invalid input or an inconsistent run exits 2. Keep the destination outside the input directory. Treat the results as private if your input is private. They contain filenames and plain text. No background discovery, account access, network calls or model inference are involved.

## Input and selection

Each top-level, lowercase `.jsonl` filename is taken literally. Files are read in filename order. A line is a JSON object. For `type` equal to `user` or `assistant`, `message.content` can be a string or a list of typed blocks. Every text block becomes a separate entry. Short answers and newlines are preserved. Metadata records, other roles, non-text blocks, blank text and standalone system-reminder blocks are excluded. Malformed records, duplicate keys, unreadable files or invalid text structures fail the build. The reader accepts UTF-8 with an optional BOM.

Choose 1 to 1000 batches with `--batches` (default 5). The minimum raw file size is zero by default. Optional `--from YYYY-MM-DD` and `--to YYYY-MM-DD` apply to inclusive UTC file modification dates. Use a stable, exported input directory while building. A file size or timestamp change during reading stops the run, but this does not provide a transactional snapshot of a changing filesystem.

## Results

Every included source occupies one line in a numbered JSONL batch. Each line has a `source` filename and a `messages` array of role/text objects. Round-robin assignment skips empty batches. The program keeps at most one source file's extracted text plus the inventory in memory during a build. It stages the result, checks it, then renames it into a new run directory. Consumers should only read the printed run path. No old run is deleted or updated.

`check` compares the run with its own manifest. It checks input coverage, assignments, file membership, record counts, per-line SHA-256 digests and source names. It detects missing, extra, duplicated and accidentally altered output. It cannot certify that a manifest is truthful or that the supplied source folder contained everything you intended to export.

## Reproduction and credit

We tested the [pinned Brainmaxxing extractor by Lauren Tan](https://github.com/poteto/brainmaxxing/blob/ec4d8e43dee639d6f5d94aed3ca16af7b298ecfc/.agents/skills/ruminate/scripts/extract-conversations.py) using only synthetic records.

* Three eligible files in a plain folder were discovered. The same input in a directory named `Project [1]` produced zero selections. [justluan1's PR #1](https://github.com/poteto/brainmaxxing/pull/1) also covers literal directory handling.
* With three batches already in the output directory, increasing the size threshold left one eligible file. The original command reported one extraction, but all three batch manifests remained. Reading those lists yielded both a stale record and a repeated record. A fresh directory gave the correct single record. The original source files were unchanged.

The [optional patch](patches/isolated-output.patch) targets that exact upstream revision. Check it from the matching checkout with `git apply --check /path/to/isolated-output.patch`. It escapes the input directory, requires a new or empty output directory, and uses exclusive file creation. It preserves the upstream extraction and ordering rules. In the synthetic replay the patched command found all three files in both layouts, rejected repeated writes to populated output directories and left the earlier content byte-for-byte unchanged. It was also checked in reverse. The patch does not change the Markdown indexing hook.

The standalone tool has its own JSONL format and filtering rules. No live sessions, installed hooks, upstream application integration or downstream agents were tested. See the [MIT license](LICENSE) and the [original MIT notice](LICENSE.upstream).
