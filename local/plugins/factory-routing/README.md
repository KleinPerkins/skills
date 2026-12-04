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
it can recover through Factory's normal validator retry.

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
