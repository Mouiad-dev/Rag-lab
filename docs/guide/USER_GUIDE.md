# RAG Foundry user guide

RAG Foundry is source-available under the PolyForm Strict License 1.0.0; use requires the owner's permission (see [LICENSE](../../LICENSE)).

This guide describes only features that exist today. Each section names the UI page and the API path family. Exact request and response shapes are in `apps/api/openapi.json`. Known limitations are listed at the end.

## Concepts

- **Project**: the scope every request runs in. Your token lists the project IDs you may use. Data from one project is not returned to another.
- **Document**: an uploaded file, with its own ID.
- **Version**: one uploaded revision of a document, with a version number.
- **Extraction view**: the text and block structure extracted from one version by one extractor. A view has an ID and reports its block and character counts.
- **Source anchor**: a pointer into a source version. It holds the exact quoted text, its position, and the document ID. Anchors are the stable way to refer to a source. Chunk IDs are not stable.
- **Index version**: a built set of chunks from one or more extraction views, made with one embedding model. Pipelines and the assistant run against an index version.
- **Technique ID**: the catalogue ID of a technique. Each technique is a plugin keyed by its ID.

## Sign in with a token

- **UI page**: the **Sign in** control opens "Sign in with an API token". Sign out is in the same header.
- The token is kept in `sessionStorage` for the browser session. See the known limitations below.
- Tokens start with `ragf_` and have a fixed shape. The server checks the token; the page only checks the format. Do not paste tokens into tickets, chats or screenshots.
- **First admin token**: run `rag-foundry-auth bootstrap` (default settings). It prints the first admin token once. Save it then. The CLI exits with code 2 when an admin token already exists. Anyone with database access can run bootstrap again, so restrict database access.
- **Token admin** (create, list, revoke): done through the admin API, not a UI page. Tokens expire after 90 days by default, and at most 365 days. Tokens are never non-expiring. A tenant admin can grant, list and revoke only tokens within their own projects. A revoked token stops working on the next request, with no restart.
- **API path family**: `/api/v1/auth/...`. For example, `/api/v1/auth/me` returns the project IDs your token can use.
- **Modes**: the default auth mode is `tokens`. `dev` mode (`RAG_FOUNDRY_AUTH_MODE=dev`) turns sign-in off and runs every request as the local dev user. The UI shows a banner in that mode. `dev` is refused when the environment is `prod`. Never use it on a shared server.
- **Errors**: a missing token gives 401 `auth_required`. A wrong token gives 401 `auth_invalid`. A server with no authenticator gives 401 `auth_not_configured`. Too many failed sign-ins give 429 `auth_rate_limited`.

## Documents and chunking

- **UI pages**: **Documents** and **Chunking**.
- **Upload**: on the Documents page, choose a file and select **Upload**. The server limit is 100 MiB by default (`RAG_FOUNDRY_MAX_UPLOAD_BYTES`).
- **Versions and extraction**: open a document to see its versions. Select **Extract** on a version. The job status is one of queued, running, waiting to retry, succeeded, failed or cancelled. Succeeded extraction creates an extraction view. The views list shows the extractor, its version, block count and character count.
- **Source inspector**: select a view to inspect its blocks. Paste anchor JSON and select **Resolve anchor**. Each result is an exact match, a mismatch, or unavailable, with a reason.
- **Chunking playground**: choose a document, version and view. Add up to 4 strategies, each with a label and a JSON config, then select **Compare**. The results show each chunk's range in code points, a token estimate (lab-regex-v1), and the overlap between chunks. The page does not rank strategies. A strategy that needs a model that is not available shows "requires models" and produces no chunks.
- **API path family**: `/api/v1/projects/{project_id}/documents`. Upload is a POST to this path.

## Retrieval playground

- **UI pages**: **Retrieval** and **Pipelines**.
- **Pipelines** are saved on the server. A pipeline has an index version, a retriever, up to two selectors and an optional reranker. Saving checks the revision, so a pipeline changed elsewhere must be reloaded.
- **Retrieval** runs a saved pipeline or a custom one. The pipeline is validated first. Nothing runs while it has issues. The query length limit is shown on the page.
- **Results**: ranked hits with score components, a stage trace (hits in, hits out, dropped), pins (index version, embedding key prefix, chunker, reranker model) and usage (embedding and rerank calls). Each hit shows its anchors and the exact text.
- **Reranker**: needs the reranker extra and a local model folder set by the operator (`RAG_RERANK_MODEL_DIR`). Otherwise the page reports the reranker as unavailable.
- **Local models only**: a run that would use a model that is not local is refused.
- **API path family**: `/api/v1/projects/{project_id}/...` for pipelines, index versions and retrieval runs.

## Assistant with citations and abstention

- **UI page**: **Assistant**.
- Choose an index version, or "No retrieval (model only)". Enter a question and select **Ask**.
- The run shows its progress: retrieving evidence, generating the answer, checking citations.
- While citations are being checked, the draft is labelled as not verified yet. The checked answer then replaces it. If the answer is not supported by the sources, it is labelled "Not grounded".
- **Abstention**: the assistant gives no answer when it cannot ground one. The page shows the reason: no matching evidence, scores too low, the model declined, the answer was cut off, the answer had no citations, a citation was invalid or unresolved.
- **Citations and evidence**: each citation links to its anchors. The evidence list shows each retrieved item and whether the answer used it.
- **Cancel**: a running answer can be cancelled.
- **API path family**: `/api/v1/projects/{project_id}/...` for streamed assistant runs.

## Tasks and approvals

- **UI page**: **Tasks**, with a **Jobs** tab and an **Approvals** tab.
- **Jobs**: each job shows its type, status, attempt, error and creation and update times. Long jobs run in the background and are not limited by the fast-answer timeout. You can cancel a job after a confirmation.
- **Approvals**: the tabs are Pending, Approved, Rejected and Expired. You can approve or reject a pending request. An approval is bound to its canonical arguments, the actor, the scope and an expiry. If the arguments change, the request must be reviewed again as a new request. An expired or already decided approval cannot be decided again.
- **Requester is not approver**: the person who made a request cannot approve it. The server refuses with 409 `approval_self_decision`. A project admin can allow self-approval for one project, in the **Self-approval policy** card on the Tasks page. That change is audited. Self-decisions are always marked "self-decided".
- **API path family**: `/api/v1/projects/{project_id}/...` for approvals and jobs.

## Experiments

- **UI page**: **Experiments**.
- The list shows stored, frozen experiment runs: recorded time, run ID, dataset, techniques, splits, code version and who recorded it. Select **View** for the run detail.
- **Run detail**: the frozen config (dataset hash, index fingerprint, k values, coverage threshold, whether held-out splits are allowed, techniques), summaries, per-case results, the leakage report and usage per stage.
- A run that was recorded with uncommitted code is marked "Not reproducible". A results format the page does not know is shown as raw stored JSON.
- Runs are recorded with the command-line tooling. The page says which command applies.
- **API path family**: `/api/v1/projects/{project_id}/...` for experiment runs.

## Catalogue and Tech Scout

- **Catalogue page**: lists all catalogue entries. Filter by text, category, implementation status, catalogue status and phase. The page says: "Implemented is not validated; none is benchmarked unless an entry says so." The detail view shows the mechanism, acceptance criteria, production eligibility (a separate field from status), and paths to the implementation and evidence.
- **Scout page**: shows proposals in four tabs: Proposed, Deferred, Accepted and Rejected. Accept, defer or reject a proposal. Rejecting needs a reason. Accepting does not edit any file. Scout output stays `proposed` until a person accepts it. The page shows a catalogue patch to copy. Apply the patch through a reviewed pull request.
- **Current state**: the Scout page lists proposals by status (proposed, deferred, accepted, rejected). Scout output is proposed only: nothing changes the catalogue until a person accepts it, and accepting never edits files.
- **API path family**: `/api/v1/projects/{project_id}/...` for Scout proposals and runs, and the catalogue endpoints.

## Switching the UI between Arabic and English

- Use the **Switch language** control. It offers English and Arabic.
- The product UI is bilingual. The English and Arabic strings are in `apps/web/src/i18n/locales/`.

## Known limitations

- **Token in browser storage**: any cross-site scripting (XSS) flaw can read the token from `sessionStorage` (ADR-0030, D6, open item).
- **Rate limits are per process**: failed sign-in limits are counted per process, so N API workers allow N times the limit. A 60-second lockout per token prefix lets anyone who knows the prefix lock that token out (ADR-0030, D8, open items).
- **Proxy IPs**: `X-Forwarded-For` is not trusted, so rate limits behind a proxy see the proxy address (ADR-0030, open item).
- **Web sign-in**: OIDC login in the web UI is not available. The web UI uses pasted API tokens only (ADR-0030, RD6).
- **Token scope check**: a token's project IDs are not checked against existing projects. Tokens have no `last_used_at` field (ADR-0030, open items).
- **Actor on API runs**: runs started through the API do not yet pass an actor, so approvals for gated tools routed through the API are not complete (ADR-0030, RD7). The approvals API enforces requester is not approver.
- **Streamed assistant runs**: they need a single API process.
- **Dev mode**: sign-in is off. Use it only on a local, loopback-only machine.
