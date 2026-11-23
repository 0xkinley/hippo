# OpenAI migration record for Milestone 1

The requested scope covers Ask question drafts and Know title/abstract screening, extraction and optional wording of computed gaps. The researcher selected an OpenAI project and confirmed the local key destination through secure setup. The dashboard actions initiate the requests. OpenML catalog matching and uploaded data processing stay local.

| Decision | Implementation and rationale |
| --- | --- |
| Model and endpoint | Default to `gpt-4.1-mini` on the HTTPS Responses endpoint. These workloads extract short structured records. The environment setting `EVOLAB_OPENAI_MODEL` selects another compatible model. Record the model returned by the service. |
| Structured output | Use strict schema output, then validate the parsed fields against application rules, source passage identifiers and PubMed metadata. Incomplete answers, refusals, invalid output and connectivity failures surface in the UI. |
| State and privacy | Send a single independent request per task with `store: false`. The app keeps its own checkpoints and does not request extended cache retention or server-side conversation history. The project owner controls organization-level retention and residency. |
| Transport and processing tier | Use the standard HTTPS API with no redirects, provider tools or tier override. Progress and stop/resume are owned by the local job. Each paper needs a complete validated answer before it is recorded. |
| Caching | Schema and extraction instructions are reusable across papers. There is no retained response chain, cached document upload or explicit cache retention. |
| Streaming, WebSocket, reasoning and verbosity | The standard request returns one complete JSON object. No partial text is displayed. The selected model has no reasoning-effort control. Output fields and collection bounds govern what can be saved. |
| Multi-turn state, assistant phases, compaction and tool execution | Every request is independent and needs only the question or one paper. The service receives neither tool permissions nor previous chat turns. |
| Other model integrations | Earlier prediction, feature-generation, legacy standalone literature and publishing workflows keep their existing provider and data boundaries. No instruction file migration was necessary. |
| Verification | The lifecycle API, serialized Responses requests, failures, durable jobs, corrected evidence and gap map are covered by offline tests. The live run and review findings are recorded in `docs/reviews/milestone-1.md`. |

The standard-library client introduces no new dependency. The local backend reads the key from the process environment or the ignored project env file. It never sends it to the browser. Validation failures and API errors preserve the last saved work.
