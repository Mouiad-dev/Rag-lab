# ADR-0035: Run event stage metrics

Date: 2026-12-15
Status: proposed

## Context

Run events need to describe the lifecycle and measurements of each stage while retaining compatibility with stored v1.1 events. The run event schema is additive, while other contract families continue to use their existing versions.

## Decision

- **D1 Run event version.** Run events get their own contract version 1.2. Other contracts stay at 1.1.
- **D2 Stage phases.** Stage events carry `started`, `finished` or `failed` phases. A v1.1 stage event with no phase reads as `started`.
- **D3 Exclusive metrics.** Metrics belong to the stage that performed the work. A nested stage's time and usage are not counted again in the outer stage.
- **D4 Cost.** `cost_usd` is a decimal string. `"0"` means no money was spent and the UI shows Free; `null` means unknown. Costs are never guessed.
- **D5 User stops.** Internal stage names stay on the server. The single map to the five user stops (Understand, Search, Pick, Answer, Check) lives in `apps/web/src/ask/stops.ts`.
- **D6 Stored rows.** Stored rows have no version column, so replay stamps version 1.2. This is valid because the change is additive.
- **D7 Understanding stage.** `understanding` is the query embedding, runs inside `retrieving`, and only appears on paths that embed the question.

## Consequences

Consumers can distinguish stage lifecycle updates and read per-stage metrics while continuing to validate v1.1 stage events. New metrics are available for producers to emit in a later task.
