# Protected PR review with DeepSeek V4 Pro

Codex, Factory AI and Claude Code use one command on the machine running
the repository's broker. For public Skills, run from a clean PR checkout with
the current main and PR head available locally. Use the client from an
approved, immutable Skills release. Replace the example PR number.

```sh
python3 -I -B "$SKILLS_RELEASE/local/tools/product-routing/adapters/hermes/deepseek_review.py" request --pr 123
```

The client checks the repository and candidate. It sends only the PR number
and route name to the Skills broker. The broker fetches the PR itself, freezes
the diff, policies, protected context and prior findings, and invokes the
reviewer under its service account. A complete report without blocking
findings or unresolved blockers can satisfy the review requirement. The
broker signs and publishes the record. The client verifies the protected
record, exact route and current revisions before reporting a pass. The
existing [Reviewer App process](signed-pull-request-review.md) still requires
CI and owns approval and merge.

A fail requires addressing the findings and requesting a fresh review.
Incomplete coverage or an unavailable route cannot authorize delivery.
A valid prior pass from a different route can short-circuit the broker.
In that case this client refuses to credit DeepSeek. Use a fresh candidate
for qualification. Never delete existing reviews.

## Source and runtime

[Product routing](../../local/tools/product-routing/definitions/) owns
`deepseek-reviewer@1`, the `technical-review@1` role and the
`deepseek-v4-pro@1` deployment. The harness is the portable no-tool review
protocol. The [Hermes binding](../../local/tools/product-routing/adapters/hermes/deepseek_review.py)
renders the profile and uses Hermes' provider client for a single direct
DeepSeek V4 Pro request at high effort. Each invocation gets a new private
Hermes home with the named profile. It loads no chat history or tools.
The protected rubric narrows the ordinary role to supplied evidence.
The optional P3 assessment runs separately using the same provider.

The durable profile is defined by the protected release. A desktop profile,
a Factory event and a caller-supplied report confer no review authority.
Existing fleets and default routing remain unchanged.

## Service enrollment

1. Qualify the change through an existing authorized reviewer before using
   the new route. Verify the merged commit, CI and source identity. Install
   an immutable export of that Skills revision including the product-routing
   tool and its matching scripts. Never load the candidate checkout in the
   broker service.
2. Use a separately provisioned Hermes runtime with a dedicated Python
   environment. Pin and verify the interpreter, Hermes source, dependencies,
   and release as a unit. The broker resolves executable symlinks, so use a
   copied venv interpreter and verify it runs inside that environment.
   Provision all code and dependencies under protected ownership, excluding
   author-writable paths, symlinks to user installations and user plugins.
   The development test used Hermes commit
   `0d1146454c1f98757ec420f14ab480c29dc8367e`.
3. Provision a private service-owned file containing only the DeepSeek API
   key with mode 0600. Keep it outside Git. Confirm policy permits sending
   the frozen public PR evidence to DeepSeek. Never import a desktop .env
   or share the broker signing key with callers.
4. Inspect the generated native profile using the same interpreter and
   script with `render`. Add the following route to the existing private
   broker configuration, substituting the actual protected paths. Preserve
   existing routes and check the broker's total timeout budget. The example
   is scoped to public Skills. Other repositories require their own explicit
   enrollment, compatible rubric and broker client.

```json
{
  "name": "deepseek-reviewer-v1",
  "kind": "agent",
  "repository_id": 1461925043,
  "timeout": 600,
  "argv": [
    "/protected/venv/bin/python3", "-I", "-B",
    "/protected/skills/local/tools/product-routing/adapters/hermes/deepseek_review.py",
    "agent", "--hermes-source", "/protected/hermes-agent",
    "--key-file", "/private/service/deepseek.key"
  ]
}
```

5. Validate the configuration with the deployed runner and the service
   identity. Reload only an idle broker through its authorized administrator.
   Verify the service accepts connections, its installed scripts match
   protected main and the new route is available.
6. On an authorized test PR, demonstrate a signed blocker, its resolution
   on a changed head and a fresh signed pass. Verify refusal of a substituted
   model, unavailable provider, altered report and stale head. Confirm a P3
   assessment uses a fresh invocation. Verify the signed route and CI on
   the accepted revision, App approval, squash and main checks. Exercise
   each caller on a fresh candidate so a cached pass cannot mask a failure.

To roll back, restore the previous private route configuration while idle,
reload the broker, verify the previous route and preserve signed history.
Never change tag protections, enrollment keys or App checks to recover a
failed review.
