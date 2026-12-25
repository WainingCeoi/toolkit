# Toolkit CLI

Run `make dev` from the repository root and leave it running. In another
terminal, run `source backend/.venv/bin/activate` from the same directory to
use `toolkit`. The CLI reads the running backend's OpenAPI description. To
point an AI agent at Toolkit, tell it to run `backend/.venv/bin/toolkit --help`.

The CLI connects to `127.0.0.1` on port 8000 by default. If you started
Toolkit with `make dev PORT=9000`, use `toolkit --port 9000 api`. Pass the
API port to each command, including `job wait`.

| Command | Use |
| --- | --- |
| `toolkit api` | List the operations mounted on this backend. |
| `toolkit api METHOD PATH` | Read the notes, input schema, and confirmation requirement. Template paths such as `'/jobs/{job_id}'` work here. |
| `toolkit call METHOD PATH` | Call a listed operation, filling in its path parameters. Results go to stdout as JSON. |
| `toolkit job wait JOB_ID` | Follow progress on stderr and print the final snapshot. An optional `--timeout SECONDS` ends the wait. Use the same job ID to resume. |

Use paths as listed, omitting `/api`. Supply a JSON body with `--json VALUE`,
`--json @file`, or `--json -` for stdin. Repeat `--query k=v` for query
parameters. For multipart inputs, use `--form k=v` and `--file field=path`.
Repeat a file field to upload several files.

## Convert a document to Markdown

Inspect the operation, then upload a local `report.docx`. The call waits for
conversion and downloads a ZIP containing the Markdown.

```sh
toolkit api POST /doc-to-markdown
toolkit call POST /doc-to-markdown --file files=report.docx --form tier=flash \
  --wait -o report-markdown.zip
```

Without `--wait`, the start response gives you a `job_id` for `toolkit job wait`.
Use `toolkit call GET /jobs/JOB_ID` to read a snapshot. When available,
`progress.phase` names the current step. Document conversion reports the
one-based position in that step in `current` and the original zero-based
file index in `index`. File operations report processed counts, including
failures. A missing `total` means the size of that step is unknown.
For remuxing, each item stays pending until its worker starts and reports
its own result on exit. A cancellation request sets `cancelling` until the
worker finishes. Check the final state and per-item results before retrying.

If the final snapshot contains `result.artifact_id`, substitute that value in
`toolkit call GET /artifacts/ARTIFACT_ID -o report-markdown.zip` to download it.
Non-JSON responses require `-o FILE`. The parent directory must exist. Add
`--force` to replace an existing file.

Use absolute paths for folders in request bodies. The CLI resolves relative
paths for `--file`, `--json @file` and `-o` from the current directory.

## Operations requiring `--yes`

| Operation | Effect |
| --- | --- |
| `POST /gather/start` | Moves matching files into the target folder. |
| `POST /purge/delete` | Permanently deletes files from the reviewed scan. |
| `POST /photofilter/run` | Writes the destination Photos library and deletes entries outside the plan. |
| `POST /remux/start` | Writes remuxed videos and can overwrite existing output files. |
| `POST /deps/apply` | Applies the scan named by `scan_job_id`, including runtime files and [GitHub Actions workflows](tools.md#github-actions-workflows), and can create Git commits. Pass [`project_roots`](tools.md#dependency-upgrader) to limit the updates to specific projects. |

If a job fails or is cancelled, completed writes remain on disk.
