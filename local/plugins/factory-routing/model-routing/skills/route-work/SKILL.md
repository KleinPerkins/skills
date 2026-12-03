---
name: route-work
description: Route approved Factory Mission or Workstream assignments to the pinned Codex and LM Studio droids. Use for delegated Factory Workstream assignments and requests for local-first implementation and review.
---

# Route work

Start hybrid runs in Factory Desktop on this Mac with **Local** as the execution machine and **GPT-6.2 Sol** as the orchestrator. LM Studio must be reachable here. The orchestrator coordinates the plan, dependencies, acceptance evidence, and operator decisions.

1. Break the request into bounded packets with a role, deliverable, acceptance checks, dependencies, eligible destinations, and the exact input revision where relevant. Keep project policies and writer ownership in force. Before sending edits, establish a separate worktree or other project-approved writer isolation.
2. For shareable Workstream assignments, call the `routing-classifier` droid (GPT-6 Luna) via Task with the generic role and complexity signals only. Keep file contents, diffs, paths, credentials, and other private material out of the classifier input. Check its result against the routing table. If the classifier is unavailable, report it and use the table for eligible work.
3. Use Task with the named droid, complexity, and the full eligible packet. The droid's pinned model has precedence over the complexity tier. In a Workstream, the orchestrator spawns a regular local Workstream agent. That agent calls Task directly and relays specialist results. Use the native Task tool rather than attempting the call through Script. In a Mission, carry this routing workflow and the eligibility rules into the feature handoff so workers use Task for the specialist work. Task-launched droids report to their caller. The caller gathers results and initiates any follow-up or independent review.
4. Run one LM Studio packet at a time within this run. Wait for the local droid's report before dispatching another. Check for existing local work before dispatch so separate runs also respect the host's one active local prediction. If the local server is busy, queue or split the packet. Use only observed availability and context information. Budget up to 131,072 total tokens, normally at most 100,000 rendered input tokens and 98,304 for Flint. Budget for instructions, tool schemas, history, media, and reserved output.
5. For implementation, collect the exact candidate and checks from the implementer. Start a fresh `routing-local-review` Task with the original criteria and that candidate. Have the reviewer independently reproduce decisive permitted checks. Track and return the review result. Repository review, approval, and merge rules still apply.

| Packet | Droid | Model |
| --- | --- | --- |
| Routing and complexity classification | `routing-classifier` | GPT-6 Luna |
| Bounded routine coding | `routing-local-simple-code` | Qwen3-Coder-30B |
| Difficult coding or debugging with settled acceptance criteria | `routing-local-complex-code` | Qwen3.6-35B-A3B |
| Design, mock-ups, and screenshot inspection | `routing-design` | GPT-5.6 Terra |
| Architecture and ambiguous cross-system diagnosis | `routing-architecture` | GPT-6.2 Astra |
| Independent candidate review | `routing-local-review` | Muse-Glimmer-30B |
| General tool work when explicitly assigned to Flint | `routing-local-flint` | Recursive Flint |

If a requested local model is unavailable, report the model and the failure. Wait, split the work if that resolves the blocker, or ask the operator whether to authorize a separate cloud session. The package supplies no cloud coding droid or fallback. The operator opens and assigns any such session explicitly. Pause the review when its local model is unavailable. Report the selected droid, actual model when observable, and any routing failure or approved substitution.

This Workstream route uses a cloud orchestrator and classifier. Keep on-device-only assignments out of this route. Start them directly in a separate Factory session with the local LM Studio model selected before entering the task. Follow the operator’s sync and tool policy.
