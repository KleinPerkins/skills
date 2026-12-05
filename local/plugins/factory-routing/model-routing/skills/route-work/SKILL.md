---
name: route-work
description: Route approved Factory Mission and Workstream assignments through the selected routing profile.
---

# Route work

Use the selected Factory mode for the entire assignment. In the absence of a profile
in the routing hook or the parent handoff, use the baseline. For a
`codex-deepseek` assignment, carry the profile name and its explicit model IDs into
each Mission feature, validator handoff, and regular Workstream agent. Apply the
same planning, approval, separation of writers, exact-candidate review and
handoff steps as the baseline. Start every native actor and specialist with
the profile's OpenAI Codex model. Before dispatch, check the native actor
selections supplied by the operator or launcher against the profile. If the
profile or selections are missing on a cloud handoff, stop and report which
binding is missing. Keep Factory's native Mission gates, including one
validation Task at a time.

The Factory `modelFallbacks` setting can select the profile's DeepSeek
custom model when Codex is unavailable. When a delegated Task returns a
confirmed Codex provider error and Factory has not already used DeepSeek,
verify that the original attempt is finished. Inspect any partial work and
identify a safe starting point. Retry that same packet once through its
paired `-fallback` droid. If the first attempt is still running, its state
is uncertain, or the fallback fails, report the blocker to the orchestrator.
Follow normal review, tool permission, and input checks throughout. Report
the actual model and the reason for every provider switch.

When a native Mission or Workstream actor terminates on a provider error that
Factory does not recover itself, use Factory's native retry or resume controls
with the DeepSeek custom model for the affected actor. Preserve the approved
plan and recover from the latest verified handoff. If the orchestrator cannot
make a model call, the operator selects the fallback in Factory before resuming.

## Baseline profile

Use the selected Factory mode for the entire assignment, including Mission planning. Run on this Mac with **Local** as the execution machine, **GPT-6.2 Sol** as the orchestrator, and the configured local LM Studio provider. The orchestrator coordinates the plan, dependencies, acceptance evidence and operator decisions. Dispatch only for an explicit operator request to do the work. For questions, status checks, discussions, quoted or hypothetical requests, runtime notifications and ambiguous intent, respond without dispatch. The routing hook only adds context.

1. Break the request into bounded packets with a role, deliverable, acceptance checks, dependencies, eligible destinations and the exact input revision where relevant. Keep project policies and writer ownership in force. Before sending edits, establish a separate worktree or other project-approved writer isolation.
2. For shareable assignments, use the `routing-classifier` droid (GPT-6 Luna) via native Task with generic role and complexity signals only. In a Mission the orchestrator does this during native planning. In a Workstream the regular local agent handles classification after the orchestrator spawns it. Keep file contents, diffs, paths, credentials and identifiers out of the classifier input. Check the result against the table. If the classifier is unavailable, report it and use the table for eligible work.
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

If a requested local model is unavailable, report the model and the failure. Wait, split the work if that resolves the blocker, or ask the operator whether to authorize a separate cloud session. The package supplies no cloud coding droid or fallback. The operator opens and assigns any such session explicitly. Pause the review when its local model is unavailable. Report the selected droid, actual model when observable, and any routing failure or approved substitution.

These routes use a cloud orchestrator and classifier. Keep on-device-only assignments out of this route. Start them directly in a separate Factory session with the local LM Studio model selected before entering the task. Follow the operator’s sync and tool policy.
