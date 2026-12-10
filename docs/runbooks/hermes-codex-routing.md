# Hermes Codex fleet

Skills owns the source for `hermes-codex@1`. It defines seven named Hermes agents
and seven delegation options. The options are model and reasoning-effort pairs
shared across the roles that use them.

| Named profile | Responsibilities | Default model and effort |
| --- | --- | --- |
| `codex-orchestrator` | Coordination and evidence | GPT-6.2 Sol medium |
| `codex-classifier` | Ambiguous task classification | GPT-6 Luna low |
| `codex-engineer` | Implementation, maintenance, and tooling | GPT-6.2 Sol medium |
| `codex-reviewer` | Independent technical review | GPT-6.2 Sol medium |
| `codex-architect` | Ambiguous requirements and architecture | GPT-6.2 Astra high |
| `codex-designer` | Interaction design and user-facing acceptance | GPT-6.1 Terra medium |
| `codex-delivery` | Release preparation and evidence handoff | GPT-6.2 Sol medium |

The engineer and reviewer also use Sol low and high. The designer can use Terra
high for complex design. Terra 6.1 is the model offered by the Hermes Codex
catalog used during qualification of the earlier setup. Check the target
account's catalog again before activating the consolidated fleet.

## Source ownership

- [Shared definitions](../../local/tools/product-routing/definitions/) contain
  provider-independent role charters, provider/model deployments, versioned
  profiles and fleets, and the intent router. The same role and deployment
  records can bind to a different harness through its own profile.
- [Hermes renderer](../../local/tools/product-routing/adapters/hermes/render.py)
  combines the published catalog with the
  [Hermes runtime instructions](../../local/tools/product-routing/adapters/hermes/runtime-instructions.md).
  It outputs the native profile settings and instructions as JSON. It needs no
  local Hermes installation, provider credentials, or network access.
- Hermes owns `delegate_task` execution. The official advanced-delegation
  plugin provides the `model_map` backend and its `option` argument. A model
  route carries provider, model, and effort. The orchestrator supplies the role
  charter in the child context. The seven named profiles can also be launched
  directly, each at its default effort.

Model routes and profile routes are distinct backend modes. Child tool access
follows the parent. The review charter directs the reviewer to leave the exact
candidate untouched. This is a workflow constraint. Use repository-owned
authority and evidence for protected review, merge, signing, and release.

## Preview the reviewed source

From a Skills checkout at the approved revision, run:

```sh
bash local/tools/product-routing/install.sh --check
python3 -I -B local/tools/product-routing/adapters/hermes/render.py
```

The JSON bundle identifies the fleet, router and orchestrator and contains each
profile's `config.yaml`, `profile.yaml`, and `SOUL.md`. YAML accepts the JSON
serialization of the two structured files. The renderer only prints to stdout
and does not change a machine's Hermes settings or existing agents.

## Migration after source approval

1. Inspect the existing named agents and their sessions. The earlier
   `codex-orchestration` fleet used profile routes and separate agents per
   effort tier. Preserve its configuration and any session history for rollback.
2. Stage the generated profile content. The earlier setup already used the
   `codex-classifier` ID. Check every generated target for a collision before
   applying. Keep account keys, machine settings, and session data out of the
   source bundle. Use the existing Hermes Codex login.
3. Enable the official advanced-delegation plugin for `codex-orchestrator`.
   Check the seven deployment options with
   `hermes -p codex-orchestrator delegation config --show` in a new session.
   Verify that the default Hermes profile is still available.
4. Run a synthetic delegation with light coding and heavy review in separate
   tasks. Check the route's observed model and effort and that each child
   receives the intended role charter. Also verify all four models, using
   the linked account that will run the fleet.
5. Switch to the new orchestrator only after those checks pass. Retire the
   superseded profiles after confirming their sessions are idle and preserved.
   To roll back, reopen the earlier orchestrator and restore any profile
   configuration superseded during migration.

A failed model option should be reported to the operator without approving a
substitution. The generated options have empty provider fallback chains. Tasks
that omit `option` can still run on the native parent route, so the orchestrator
must set it explicitly and inspect returned route metadata.
