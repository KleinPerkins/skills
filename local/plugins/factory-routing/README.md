# Factory routing

This local Skills package provides a Factory plugin for Workstreams running on
a Mac with linked ChatGPT models and the selected LM Studio models. Configure
providers separately in Factory. Use the existing provider registration and
model identifiers. No provider credentials or settings ship with the package.

The plugin supplies a prompt hook for Workstream routing. A Workstream
orchestrator sends the assignment to a regular local Workstream agent. That
agent calls Factory's Task tool directly, then relays the classifier, specialist
and reviewer results. The hook supplies context and does not perform tool calls.
Factory retains its normal authorization and model-selection controls.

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
assignments and failure handling. Validate Workstream behavior on an existing
disposable Workstream and a new one before depending on automatic routing.
