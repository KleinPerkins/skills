# Factory routing

This local Skills package provides a Factory plugin for Missions and Workstreams running on
a Mac. The default profile uses linked ChatGPT and LM Studio. An opt-in
profile uses the operator's own OpenAI and DeepSeek accounts for cloud inference.
Provider credentials belong in Factory's personal configuration.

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

## OpenAI and DeepSeek profile

1. Add the six [custom model definitions](model-routing/codex-deepseek.json) in
   Factory Settings → Custom Models. Use the objects under `models` and keep their
   IDs. Factory supports environment references and credential helpers. Supply
   your own credentials with a Factory-supported method on this Mac.
2. In `~/.factory/routing-profiles.json`, map each selected project directory's
   physical absolute path to `codex-deepseek`. Example for a disposable project:

   ```json
   {
     "/Users/example/dev/routing-test": "codex-deepseek"
   }
   ```

   The choice applies to the exact directory Factory reports for the session.
   Add a separate selection for a linked worktree if it has a different root.
   A directory with no selection uses the baseline. Change a selection between
   runs.
3. Before launching a cloud assignment, set the native actors for that Mission
   or Workstream. In a Mission select **OpenAI API · GPT-6.2 Sol** for Orchestrator
   and Validator, and **OpenAI API · GPT-5.3-Codex** for Worker. In a Workstream
   select **OpenAI API · GPT-6.2 Sol** for the orchestrator and agent. Factory's
   prompt hook supplies specialist routing context. The native model selectors
   control the actors that Factory starts outside the plugin.

The cloud profile uses OpenAI GPT-6 Luna for classification, DeepSeek V4.1 Flash
for routine coding and tooling, GPT-5.3-Codex for difficult coding,
GPT-6.1 Terra for visual design, and GPT-6.2 Astra for architecture and independent
review. After selecting the profile, submit an ordinary assignment. The prompt
hook checks the custom model IDs, provider types and direct endpoint bindings in
personal settings before letting the assignment proceed. Verify the actual actor
and specialist model IDs in a disposable Mission and Workstream before using the
profile on project code.

## Installation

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
