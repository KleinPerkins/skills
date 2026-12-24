# Product routing definitions

These JSON assets define reusable responsibilities, fleet membership, router rules
and initial preference values. Edit them as trusted owner configuration and validate
the composed catalog before admission. No definition grants product acceptance,
repository review, merge, signing, installation or stable-release authority.

`roles.json` is independent of models, providers and harnesses. `fleets.json` and
`routers.json` select versioned profiles and role slots. `defaults.json` names the
initial pair for an explicit opt-in; existing v1 routing remains the default until
that selection is activated. The Factory-specific migration reader reads the seven real
v1 droids and composes these definitions with exact model and tool bindings.

New `openai-codex-*@1` deployments use the upstream model ID and a typed
`reasoning_effort` setting. A consuming harness binds that deployment through
its own profile without changing the role or model record. Factory v1
deployments carry the native IDs required by their historical droid templates.
`reasoning-tiers.json` supplies the shared mapping from task tiers to effort
values. The Hermes renderer combines it with the selected deployment's
supported values and the role's default.

The `hermes-codex@1` fleet binds seven Hermes profiles to the shared roles
and deployments. The `product-consolidated@1` router maps multiple related
intents into the engineering, architecture, and design slots. That router
can be paired with another fleet that exposes the same slots. Profile
references that name a Hermes target stay scoped to the Hermes adapter.

For the additional lifecycle profiles, the Factory installer generates five native
droids from their versioned profiles and charters. The orchestrator prepares a
bounded plan and joins evidence. Delivery prepares evidence for the repository's
approved release procedure. Independent technical review and user-facing acceptance
have separate charters and slots. The product manager retains acceptance intent and product tradeoffs.

`../tests/fixtures/portability-fixture.json` is a simulated second provider/harness/environment with
typed enum, integer and boolean settings. Its `fixture-only` adapter is not a live
integration. `../tests/fixtures/lifecycle-example.json` is a representative product requirement and
evidence handoff packet. It proves fixture routing and responsibility continuity;
it does not establish that a product, user interface, merge or release was exercised.

Factory's empty tool list still permits returning a response. The intrinsic
`respond` permission represents that operation. The adapter maps the portable
`read`, `edit`, and `execute` actions to specific native tools and checks the
complete v1 tool list when migrating a droid. Legacy `@model:...@` values
remain symbolic model identities until the existing installer renders them from
the host-verified LM Studio registrations. Rendered local custom IDs are retained
only in the operator's private catalog, and Factory admission verifies the actual
provider/model/tool combination before dispatch.

The standalone `deepseek-reviewer@1` profile binds `technical-review@1` to
DeepSeek V4 Pro and the portable protected review protocol. It has no fleet
membership. The [Hermes service binding](../../../../docs/runbooks/hermes-protected-review.md)
uses only the broker packet and returns evidence to the repository's signer.
