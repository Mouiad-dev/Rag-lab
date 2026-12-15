# Rag-lab v1.2 Calm design files

Style: Calm (deep green, soft grey background, white rounded cards) with a little dashboard feel.
All numbers in these files are made-up examples.

| File | Page |
|---|---|
| 00-page-map.dc.html | List of the pages v1.2 needs |
| 01-sign-in.dc.html | Sign in with username and password |
| 02-ask-live-flow-top.dc.html | Ask page with the live pipeline strip at the top (chosen default) and the source sheet |
| 02b-ask-live-flow-bottom-alt.dc.html | Same page, live flow as a bottom bar (alternative) |
| 02c-ask-live-flow-side-alt.dc.html | Same page, live flow as a side panel (alternative) |
| 03-rag-flow.dc.html | How your files are used (the RAG flow, as lines and stops) |
| 04-cost.dc.html | Cost details: before and after, per step |
| 05-cost-history.dc.html | Cost history: per day, monthly cap, recent questions |
| 06-accuracy.dc.html | Accuracy: faithfulness, sources, "I don't know", search scores |
| 07-controls.dc.html | Your controls: 17 switches in 6 groups |
| 08-for-dev-keys.dc.html | For dev: keys and providers, n8n-style credentials |

Format: these are HTML mockups from a design tool.
- `{{name}}` is filled from `renderVals()` in the `<script type="text/x-dc">` block at the end.
- `<sc-for>` repeats a block, `<sc-if>` shows a block when true.
- The `Component` class holds mock state (for example the timer that fakes the live flow).
- `support.js` is the design tool's runtime and is not included; open the files as text.

Pages with no mockup (Files, Inbox, Users) use the same cards, pills and table style.
