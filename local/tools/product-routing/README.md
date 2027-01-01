# Product routing

Product routing turns an authorized work packet into a versioned assignment. The product manager owns requirements, priorities, acceptance intent and material tradeoffs. A selected role owns its evidence and handoff. Repository owners retain review, merge and release authority.

## Ownership and placement

| Information | Authoritative home | Consumers |
| --- | --- | --- |
| Reusable role charters, profiles, deployments, harness and environment definitions, fleets, routing policies and suggested defaults | Versioned JSON under this tool’s `definitions/` | Any adapter, the CLI, CI |
| Catalog validation, preference changes, allocation and assignment history | This tool’s `runtime/` | Adapter code and the standalone CLI |
| Translation to native model IDs, tool permissions, invocation and completion events | The implementing adapter. Factory uses `local/plugins/factory-routing/model-routing/` and Hermes uses `adapters/hermes/`. | The harness’s native entry points |
| Machine-specific model IDs and provider credentials | Existing provider or harness configuration. A migration reads model identities and declared tools | The matching adapter |
| An operator-maintained catalog | An explicitly selected private JSON file, conventionally under `~/.config/product-routing/` | The admission command |
| Active fleet/router per scope and the configuration pinned to each assignment | A private SQLite database under `$XDG_STATE_HOME/product-routing/`, defaulting to `~/.local/state/product-routing/` | All local clients using the same state directory |
| Skill instructions and hooks | Their individual harness package | Native entry, checks and result delivery |
| Product-specific requirements, platform skills, release procedures and approvals | The product repository and its release owner | Passed by reference with the assignment |

Skills already owns the v1 implementation and can ship a matching adapter and core in one reviewed revision. The `local/tools` shelf makes the core available to personal clients. Downstream distribution has its own owner in Ecosystem Orchestrator. Its enrollment registry answers where a capability may be distributed. This catalog answers which profiles may handle an assignment. Each has its own writer.

The core has no Factory import and launches no agents. A second harness can import the same resolver and consume the same private state. The Factory installation packages a read-only projection from the same Skills commit. Changing a hook, adding a skill, or upgrading a plugin cache does not update scoped preferences. A standalone capability repository becomes worthwhile when a second shipping adapter needs independent releases. The versioned catalog and CLI form the extraction boundary.

For example, changing which profile handles independent review is a catalog or scoped selection change. Adding a Factory event that invokes review belongs in the adapter. A CLI, skill, or future discovery entry point can list the same roles and inspect the same selection without maintaining another model table. An adapter owns admission into its namespaced scope so it can check the actual runtime.

The [Hermes Codex fleet](../../../docs/runbooks/hermes-codex-routing.md) demonstrates
seven named profiles and task-level effort selection from the same catalog.
The renderer uses the role and deployment records and derives native model
options, profile settings, and delegation instructions. Hermes owns dispatch
and its native assignment state. This adapter renders an offline bundle for
review and staging.

## Operator workflow

Use `python3 -I -B runtime/routing.py --help` from this tool. Start with a catalog produced by the chosen adapter. The Factory readback and activation commands are documented with that plugin. The generic `validate` command checks declarations, foreign keys, capability and permission bounds, setting types and defaults. Each executing adapter must verify its own advertised targets and supported settings before dispatch.

```sh
python3 -I -B runtime/routing.py validate catalog.json
python3 -I -B runtime/routing.py select demo --catalog catalog.json --fleet factory-baseline@1 --router product-balanced@1
python3 -I -B runtime/routing.py selection demo
python3 -I -B runtime/routing.py begin demo task.json --assignment keyboard-restart-review
```

A task JSON object supplies intent, complexity, required capabilities, and the permitted actions. An exact complexity rule takes precedence over an `any` rule. The first eligible member of the slot is primary. Remaining members form its ordered fallback list. A busy eligible member queues. An empty candidate set blocks before dispatch.

The operator can select a different fleet, a different router, or both in one change. Pass `--expected-revision` for an optimistic concurrency check. To admit changed definition bytes, supply the catalog and both references together. An assignment keeps its original selection, definitions, resolved settings and resource limit. A retry after a confirmed recoverable failure stays in that snapshot. At a safe checkpoint an explicit `handoff` links the earlier assignment to a successor under the current selection. Use `finish` after receiving the required evidence, or `abandon` after confirming the previous run has stopped. A missing result retains the reservation until reconciled.

Assignment status and harness stop reports are routing progress. A reported stop adds a
`product-routing-progress/v1` record and releases the reservation. Repository-owned procedures
supply the evidence and authority for protected review, merge, signing and release.

The on-device provider resource has a single slot shared across routing scopes. Each fleet can impose a tighter aggregate limit. Participation is cooperative for harnesses using this store. The Factory baseline retains its native validation and existing checks for other local work.
