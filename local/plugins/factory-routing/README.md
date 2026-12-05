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

1. Store both API keys in the macOS login Keychain for your macOS account.
   These commands prompt for each key without putting it in the command line:

   ```sh
   security add-generic-password -U -a "$(id -un)" -s dev.factory-routing.openai -w
   security add-generic-password -U -a "$(id -un)" -s dev.factory-routing.deepseek -w
   ```

2. From the installed plugin directory, run
   `/usr/bin/python3 -I -B provider-gateway.py model-config`. Add its output as
   one entry in Factory's personal Custom Models settings. Use the help
   command from the same package revision as the installed hook. The
   credential helper starts a private listener on `127.0.0.1:39261` and
   returns a local token to Factory. The listener reads the provider keys from
   Keychain when needed.

3. In `~/.factory/routing-profiles.json`, map each selected physical project
   directory to `codex-deepseek`. For example:

   ```json
   {
     "/Users/example/dev/routing-test": "codex-deepseek"
   }
   ```

   The choice applies to the exact directory Factory reports. Add a separate
   selection for a linked worktree if it has a different root. Directories
   without a selection use the baseline.

4. Select **Codex first · DeepSeek fallback** for the Mission orchestrator,
   worker, and validator or for the Workstream orchestrator and agent. The
   routing plugin pins its own specialists to the same model. Begin a new cloud
   session with **Use Codex-first cloud routing for this session.** followed by
   the assignment. This opts in the selected session. Ordinary follow-up
   assignments in that session use the same routing. Factory's
   [session lifecycle hooks](https://docs.factory.com/harness/hooks) clear the
   choice on close or resume. A 12-hour expiry covers abnormal shutdowns.
   Verify the native choices in the
   [Mission model controls](https://docs.factory.com/missions/running-app) or
   [Workstream model controls](https://docs.factory.com/workstreams/settings).
   Factory's hook payload includes the session identity but omits these
   per-actor settings. The hook checks the personal gateway entry and rejects
   project-level model overrides.

Every model request starts on OpenAI Codex. The loopback gateway automatically
tries DeepSeek V4.1 Flash after an eligible provider error, even when the
orchestrator's call fails. If both providers are unavailable, Factory receives
an explicit error. The gateway buffers the response until a terminal event
before making output or tool calls visible to Factory. It records provider
names and statuses in `~/.local/share/factory-routing/gateway/outcomes.jsonl`.
The [DeepSeek Responses API contract](https://api-docs.deepseek.com/guides/responses_api/)
defines the direct `/responses` endpoint, portable input and tool items, and
terminal stream events used for the fallback.

Verify healthy Codex routing and DeepSeek recovery using disposable Mission
and Workstream assignments. Check the gateway outcome and that Factory
receives the result and continues with its normal approval and validation
controls.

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
