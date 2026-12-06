# Factory routing

This local Skills package provides a Factory plugin for Missions and Workstreams running on
a Mac with linked ChatGPT models and the selected LM Studio models. Configure
providers separately in Factory. Use the existing provider registration and
model identifiers. No provider credentials or settings ship with the package.

The prompt hook routes an assignment automatically inside the selected mode.
A Mission uses native planning, feature handoffs and milestone validation. A
Workstream orchestrator spawns a regular local Workstream agent. The immediate
caller uses Factory's Task tool directly for the pinned droids and returns their
results through the selected mode. Factory retains normal plan approval and its
model and permission controls.

A Task hook gives each native validation worker one active call to its built-in
scrutiny and user-testing assistants. When Factory proposes multiple calls together,
the hook defers the additional calls. The worker receives the running task’s
report, then retries a deferred call on its own. A missing completion keeps the
slot closed for that worker. Report the failure to the Mission orchestrator so
it can recover through Factory's normal validator retry. In a project with a
portable selection, the slot releases after the matching child reports a
result or an explicit error.

Run `bash bootstrap.sh --install-factory-routing <verified-main-sha>` from the reviewed Skills
primary checkout. Use the full protected-main commit SHA verified after merge. The bootstrap exports the package from that Git object. The standard Skills bootstrap skips this Factory plugin.
The installer uses Factory's user-scope marketplace and plugin commands.
Re-run the same command to verify the existing registration.

For rollback, preserve the previous marketplace path before installation. Remove
the `model-routing@factory-routing` user registration and the `factory-routing`
marketplace through the Factory CLI, add the previous marketplace path, then
install the same plugin ID with `--scope user`. This restores the former plugin
source and keeps the configured providers.

See the [routing procedure](model-routing/skills/route-work/SKILL.md) for model
assignments and failure handling. Validate with ordinary assignments in a disposable native Mission and a Local
Workstream. Check actual child models and results at each handoff.

## Project routing preferences

The [product-routing tool](../../tools/product-routing/README.md) owns the catalog and assignment history. Factory supplies native droids, verifies the configured model and tool permissions, and reports child completion. The plugin cache is a generated release artifact. The hooks and the route-work skill read the same active selection.

From the installed plugin's `model-routing` root (Factory's `DROID_PLUGIN_ROOT` inside a hook), use:

```sh
python3 -I -B product_route.py migrate-v1 --output /absolute/private/catalog.json
python3 -I -B product_route.py select /absolute/project/path --fleet factory-baseline@1 --router product-balanced@1
python3 -I -B product_route.py select /absolute/project/path --fleet factory-codex@1
python3 -I -B product_route.py select /absolute/project/path --fleet factory-local-first@1
python3 -I -B product_route.py select /absolute/project/path --router product-simple@1
```

`migrate-v1` reads the seven existing native model bindings. Use `--plugin-root` to import a retained v1 installation. A rendered catalog that contains machine-specific model IDs requires `--output`. Export and select catalogs from a directory owned by you and accessible only to your account. Selection reads private regular files. Exports create a new catalog file. Use `select … --catalog <file> --fleet <ref> --router <ref>` to admit one. Selection is opt-in per physical project directory. Projects using v1 can continue without a selection.

The baseline keeps its linked ChatGPT and LM Studio assignments.
Selecting `factory-codex@1` uses linked Luna, Terra, Sol and Astra for all portable role slots,
including coding and review. Selecting `factory-local-first@1` keeps the local
implementation, review, delivery, maintenance and tooling profiles. It uses
DeepSeek V4.1 Flash for classification and DeepSeek V4 Pro for its other cloud slots.
Configure the two DeepSeek custom models in Factory before selecting that fleet.
Keep the display name `DeepSeek V4.1 Flash` and upstream model `deepseek-flash`.
Set its Factory provider to `anthropic`, its base URL to `https://api.deepseek.com/anthropic`,
and `extraArgs.thinking.type` to `enabled`. This uses the existing DeepSeek credential.
Keep V4 Pro on `generic-chat-completion-api` at the existing direct DeepSeek endpoint.
Set the Flash binding before installing a new routing release on a host that already
has Flash configured. Hosts without Flash can install and use the other fleets.
The adapter also checks the configured endpoint and protocol before dispatch, at child tool calls,
and when it receives a result.
The Codex and local-first fleets keep their published provider choices and concurrency limits
when selected from a private catalog.
The selected fleet applies to portable role assignments. Factory's native session
and Mission defaults are configured separately.

An existing selection retains its saved catalog. To use the revised fleet definitions
in an already-selected project, export the current installed catalog with `migrate-v1 --output`
and pass it as `--catalog` when selecting the fleet and router.

An operator can change a fleet, router or supported setting in a private catalog.
The Factory adapter checks each selected role charter against its installed release.
Changing a role's decision rights or instructions goes through a reviewed catalog update.
The opt-in adapter validates the Factory-signed desktop Droid executable and its qualified version (1.28.0) before dispatch. The signature identifies the executable. Local routing assumes cooperation by processes running under the operator’s login. A process with that access can imitate hook events and session files, including matching parent and Task records. Those records carry routing and progress only. Protected review, merge, signing, and release require evidence issued or checked by the repository’s own process.

Factory includes skill loading and task-list tools in native droids. The plugin checks
each routed child's tool call against its pinned role, including calls through Script.
In Script mode it translates a single permitted native call with literal arguments
into a fixed wrapper. ApplyPatch also accepts a single static multiline input.
General scripts and background waits are refused. Native
tool-mode compatibility must be qualified on the installed Factory version.
Linked editing roles keep the v1 tool names. Their model inventory may supply
ApplyPatch or the Create and Edit pair.
The adapter records Factory's reported root and child relationships for local matching.
Factory launches regular Workstream agents and Mission workers with a parent session ID.
Their normal prompt admits the regular session once its transcript agrees with the launch.
Some native Workstream launches also include a call ID. For these, the adapter
matches the full ID to a `SpawnAgent` call in the local parent transcript before
admitting the regular session. Task dispatch IDs still require a Task assignment.
As described in `route-work`, these agents call native Task directly for specialist work.
Each call is a new assignment owned by the calling session and tied to its Task-call ID.
Factory's Task children skip the regular prompt hook. For a portable Task, the adapter
matches the child to the recorded parent, Task-call ID, and selected profile before
admitting tools or accepting a result.
The Task result lookup excludes regular Workstream agents and Mission workers.
The checks compare a call with that local record and, for routed children, the parent's
assignment. A routing hook can rewrite an existing Task input or refuse a call. Factory retains
permission decisions and execution, including checks on paths and commands. The adapter
applies the role's tool list and selects the destination for model inference. The repository
supplies evidence for protected operations.
Before dispatch, the adapter matches the original Task ID in the parent's local transcript and
records the selected target and assignment marker for that ID. A child is matched using its
parent and Task IDs. Display titles remain labels. The lookup keeps the matched ID and discards
the Task input.
The adapter checks the child's recorded model and provider before allowing a tool and again before accepting its returned result. This also covers children that only return text.
Factory owns its built-in scrutiny and user-testing workers. In a selected project the adapter records each requested validator, binds the dispatch to one child of that parent, and releases the existing serial slot using the original call. The parent retains ownership of the Mission gate.
Factory reports startup and child-stop hook errors as warnings. A missing origin blocks a routed tool call. A missing or mismatched completion leaves the assignment open for reconciliation.
A stop report records `product-routing-progress/v1` with source `factory-hook` and releases local
routing capacity. The adapter does not store the report text as evidence. Use these records
for routing and progress. Require repository-owned evidence and procedures for protected
review, merge, signing, and release.
An unrecognized session must resume or receive its normal Factory prompt before its tools can run.
The parent orchestrator keeps its own tools. [Factory subagents](https://docs.factory.com/harness/subagents)
and [Factory hooks](https://docs.factory.com/harness/hooks) describe the two native interfaces.

Inspect what a worker used with the bundled CLI, `python3 -I -B product-routing/runtime/routing.py inspect <assignment>`. Unfinished assignments keep their model, role, fleet and router across a preference change. A queued identical Task resumes its original selection. A launch acknowledgement retains the reservation until Factory reports that the child stopped.
