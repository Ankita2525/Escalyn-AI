# Analytics: definitions

Dashboard → **Analytics** (admin and manager only). Computed on request from this
organization's own rows: no stored counters, estimates, sample data or savings figures.
Every query filters by tenant, in addition to row-level security. All data is **sandbox** data.

    GET /api/v1/analytics?window=24h|7d|30d|all      (default 7d)
    GET /api/v1/analytics/evaluations                (10 latest published harness runs)

**Window:** selects records *created* in the period and shows their *current* state, so a
numerator cannot exceed its denominator. Old numbers can change later. Days are UTC.
An empty denominator shows "No data", never 0%.

## Conversations
Test conversations from the chat playground are included.

| Metric | Definition |
|---|---|
| Started | conversations created in the window |
| With a customer message (**N**) | at least one customer message; denominator of every rate |
| Open, owned by AI / by a person | of N, not resolved, by current owner |
| Escalated | of N, had at least one handoff (any reason) ÷ N |
| Resolved | of N, current status resolved ÷ N |
| Resolved without a person | resolved, no handoff and no staff reply ÷ N. **Not** a correctness or satisfaction measure |

## Actions, approvals, recovery
| Metric | Definition |
|---|---|
| Completed | succeeded ÷ (succeeded + failed) |
| Failed | failed ÷ (succeeded + failed) |
| Not performed | state rejected (declined, expired or withdrawn before sending) |
| Still open | all other states, including unknown outcome |
| Approvals requested | actions that ever awaited manager approval |
| Approved / rejected by staff / closed without decision / waiting | how each left that state (staff = a user rejected it) |
| Ever uncertain | actions that were ever `unknown_outcome` |
| Recovered | of those, now succeeded or failed ÷ ever uncertain |

## AI turns
Counts come from `agent_runs` and `trace_events`: outcomes, supervisor routing intents
(multi-agent turns only), and turns in which each agent ran. Per provider, model and mode:
turns, model calls, tokens and latency. Mock rows are marked **Simulated** and never merged
with real ones. Token totals cover only turns where usage was reported. Latency is the server's
turn time (not browser time): median needs 5 samples, 95th percentile 20.
**Copilot model calls are not included.** No cost figure is computed.

## Evaluation results
Shown separately, unaffected by the window, and never counted as activity. A run appears only
after `make evaluate ARGS="--publish <tenant-slug>"`. Only summaries are stored (table
`eval_runs`; the API role can read, not write).

## Limitations
Aggregated on each request with no pagination or caching; not load tested. The page does not
refresh itself (use **Refresh**). No export.
