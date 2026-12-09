# Importing existing results

The importer reads benchmark result files and stores each as a run in PostgreSQL. The original files stay intact. Imported runs are marked as legacy and remain available in Runs and run reports. Current rankings and comparison verdicts exclude them.

```bash
python -m app.cli import --root /path/to/results [--map family-map.json]
```

Inside the compose stack: `docker compose exec server python -m app.cli import --root /data/results`, with the folder mounted.

## What is recognised

| File                  | Becomes                                                                                            |
| --------------------- | -------------------------------------------------------------------------------------------------- |
| `Measure-*.json`      | A speed run with one sample per request                                                            |
| `Test-Quality-*.json` | A quality run with one score per set (files saved mid-run become `interrupted` and are not scored) |
| Agent result `*.json` | An agent run with pass or fail and duration                                                        |
| Anything else         | An evidence row (path, type and size), so nothing is dropped                                       |

Large prompt and response bodies are removed from the stored copy of each record. The original file keeps them.

## Assigning a model family

Older quality files may name only the quantisation. A map file assigns them a model family so the archived records can be found under the correct model:

```json
[{ "path": "^2026-quality-folder", "family": "my-model" }]
```

The first rule whose `path` pattern matches the file's relative path wins. Files that already name their model are not changed by the map.

## Re-importing

Each run is keyed by its path relative to the results folder, so importing the same folder again adds only new files.

## Reference task evidence

`Test-LocalBench.json` and `Test-LocalBenchSmb.json` import as independent quality runs using the existing run and per-task score tables. Keep each profile's `Get-RunSettings.json` beside its results to retain model identity, hardware, request settings, reasoning configuration, timestamps and source provenance. Use the same import root on subsequent imports so relative source paths remain stable. There is no automatic import at startup.

Example files are in `server/tests/fixtures/reference/{mid,large}/`: the four reference result files contain 198 cases and 36 per-task score rows. Import a staged folder containing only those two profiles' reference files and settings when those are the intended evidence. Importing an entire parent folder can include additional recognised runs.

The archived records preserve weighted scores for SMB and scores from 0 to 1 for Local-Bench, alongside binary pass counts and source provenance. Local-Bench's `speed-tps` task is informational because its scorer always passes without checking correctness.

[LocalBench SMB](https://github.com/atxatlarge-code/localbench-smb/tree/01b73ecaae4ab681a99b3771e54a5250ae905899) is copyright 2026 LocalBench Contributors. The [Local-Bench Python port](https://github.com/satiricalguru/Local-Bench/tree/c3c80b713ca9c74dbc8c6b8acd6e987d8a8ed3ad) derives from work copyright 2026 Jatin Pandey. Both use MIT licences. The importer changes neither reference prompts nor graders.
