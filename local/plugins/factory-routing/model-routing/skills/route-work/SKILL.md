---
name: route-work
description: Route approved Factory Mission or Workstream assignments through the active product fleet or the pinned v1 droids.
---

# Route work

Use the selected Factory mode for the entire assignment, including Mission planning. Run on this Mac with **Local** as the execution machine, **GPT-6.2 Sol** as the orchestrator. Use the active portable fleet for specialist assignments, or the pinned routing table below when the project has no portable selection. The orchestrator coordinates the plan, dependencies, acceptance evidence and operator decisions. Dispatch only for an explicit operator request to do the work. For questions, status checks, discussions, quoted or hypothetical requests, runtime notifications and ambiguous intent, respond without dispatch. The routing hook only adds context.

1. Break the request into bounded packets with a role, deliverable, acceptance checks, dependencies, eligible destinations and the exact input revision where relevant. Keep project policies and writer ownership in force. Before sending edits, establish a separate worktree or other project-approved writer isolation.
2. For shareable assignments, use `routing-classifier` as the request to native Task. The active fleet chooses the classifier model. Baseline uses GPT-6 Luna. Send only generic role and complexity signals. In a Mission the orchestrator does this during native planning. In a Workstream the regular local agent handles classification after the orchestrator spawns it. Keep file contents, diffs, paths, credentials and identifiers out of the classifier input. Check the result against the table. If the classifier is unavailable, report it and use the table for eligible work.
3. In a Mission, prepare the native plan without asking the operator to select a mode again. Keep Factory's normal plan approval and existing Mission defaults. Start implementation, review and other Mission features only after that approval. Put the selected specialist, deliverable and exact acceptance criteria in each feature handoff. The Mission worker calls native Task directly for that specialist and returns the result through the feature handoff. In a Workstream, the orchestrator starts a regular Workstream agent on this Mac. That agent calls Task directly and relays its results to the orchestrator. Use Task with the named droid so its pinned model takes precedence over the complexity tier.
4. Run one LM Studio packet at a time within this run. Wait for the local droid's report before dispatching another. Check for existing local work before dispatch so separate runs also respect the host's one active local prediction. If the local server is busy, queue or split the packet. Use only observed availability and context information. Budget up to 131,072 total tokens, normally at most 100,000 rendered input tokens and 98,304 for Flint.
5. Collect the exact candidate and checks from the implementer. Start a separate `routing-local-review` Task after implementation finishes. Give the reviewer the same criteria and the exact candidate, and have it independently reproduce decisive permitted checks. Deliver the verdict to the orchestrator. For Mission validation, retain Factory's normal gates and selected validator. Pass the recorded exact-candidate review and test evidence into the milestone. A validator can reuse evidence that satisfies its checks and must submit its native completion handoff. Repository review, approval and merge rules still apply.

| Packet | Droid | Model |
| --- | --- | --- |
| Routing and complexity classification | `routing-classifier` | GPT-6 Luna |
| Bounded routine coding | `routing-local-simple-code` | Qwen3-Coder-30B |
| Difficult coding or debugging with settled acceptance criteria | `routing-local-complex-code` | Qwen3.6-35B-A3B |
| Design, mock-ups, and screenshot inspection | `routing-design` | GPT-5.6 Terra |
| Architecture and ambiguous cross-system diagnosis | `routing-architecture` | GPT-6.2 Astra |
| Independent candidate review | `routing-local-review` | Muse-Glimmer-30B |
| General tool work when explicitly assigned to Flint | `routing-local-flint` | Recursive Flint |

If a requested local model is unavailable, report the model and the failure. Wait, split the work if that resolves the blocker, or ask the operator whether to authorize a separate cloud session. Use the active fleet and surface provider failures to the operator. Pause the review when its local model is unavailable. Report the selected droid, actual model when observable, and any routing failure or approved substitution.

These routes use a cloud orchestrator and classifier. Keep on-device-only assignments out of this route. Start them directly in a separate Factory session with the local LM Studio model selected before entering the task. Follow the operator’s sync and tool policy.

## Codex v2 assignments

When the routing context selects `factory-codex@2`, send the classifier only generic signals
and the eligible intents from that context. Use its intent and complexity as a proposal.
Begin the specialist Task prompt with `Product intent: <intent> <light|medium|heavy>` on its
own line. Use the usual request droid for each intent. Request `routing-local-simple-code`
for implementation, `routing-local-review` for review, and `codex-tooling` for tooling.
The hook replaces those request names with the selected linked GPT profile.

Choose the coding and review tiers independently. Light covers mechanical, low-consequence
work with an exact check. Medium covers standard changes with settled criteria and is the
default. Heavy covers difficult implementation under an agreed design or review of
consequential behavior such as recovery, permissions, and data integrity. Route an unresolved
system contract or ownership decision to architecture. Return the settled design to
implementation. For requirements, use medium to refine settled intent and heavy for
conflicting interpretations or consequential tradeoffs. For interaction design, use heavy
when the flow spans complex states, screens, or accessibility requirements.

Report the dispatched profile, model, and requested reasoning effort. Report observed effort
only if Factory provides it. Surface an unavailable model or unsupported effort.

## Portable fleet execution

For work with an active portable fleet, use the product-routing context emitted
by the hook. Submit one native Task for the authorized specialist and wait for its report. The
hook applies the scoped fleet and role charter. Select a cloud-enabled fleet only for work approved for its configured providers. If the operator selected the Codex fleet, implementation and review use linked ChatGPT. If the operator selected the local-first fleet, its cloud roles use DeepSeek and its local roles use LM Studio. For planning, requirements, user
acceptance, delivery, or maintenance, request the matching `product-orchestration`,
`product-requirements`, `product-acceptance`, `product-delivery`, or
`product-maintenance` droid. Stay within the selected droid's data destination
and tool permissions. A missing child result leaves the reservation open. Verify
the child's execution has stopped before recovering that assignment. Use Factory
reports for routing and progress. Follow the repository's own process and evidence
for protected review, merge, signing, and release.
