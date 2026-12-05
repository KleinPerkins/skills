# Signed pull request review for public Skills

The public Skills repository (GitHub ID 1461925043) loads its signed review
policy from protected main. Its existing CI shards and Reviewer App controls
continue to govern delivery.

After activation, Factory or another authoring agent opens the pull request
as a draft and requests review from the dedicated broker. GitHub permissions
govern draft creation. The broker loads the exact head, base, policy, diff, and
integration files named by protected main. Author processes can request an
enrolled reviewer route. They cannot supply a report, change the context list,
or publish a protected review tag.

Dev's common rubric governs review. A complete review with zero P0, P1, or P2
findings permits the author to mark the pull request ready. The Reviewer App
verifies the signed record, current revision, repository controls, and required
CI before approval and native squash. If a GitHub check blocks squash,
repeat App admission when the block clears so the App checks the current
signed review and exact CI again.

For a passing review with P3 findings, the broker requests a separate fresh
assessment against the exact candidate. It signs only follow-up actions that
identify a confirmed gap, a change to make, and a check that distinguishes
current behavior from the fix. A missing or unusable assessment does not block
readiness or merge. The protected, serialized workflow files only confirmed
actions from the App-approved signed record with a line link in the merged
code. Historical findings without this assessment are retained in their review
records. They do not create issues.

The hosted follow-up job reads GitHub's merge, App approval, protected policy,
and signed review references. A local installer or product routing change is
outside that job's execution path. Regression tests for this workflow exercise
the signed approval, the issue write decision, and the recovery from a malformed
assessment response.

## Activation evidence

- Verify the public Skills identity in Dev's protected delivery policy.
- Use an isolated signer identity and a GitHub publishing App installed only
  on public Skills. Restrict the App's writing role to the protected review
  tag namespace in the broker. The separate Reviewer App owns merge.
- Read back the tag ruleset and record its revision and the signer's public key
  in the protected enrollment. Configure integration context from protected
  source, including the bootstrap, Factory installer and droid definitions
  needed for the pending routing change.
- Verify the merged activation and main CI before using it for product work.
  Leave an incomplete or failing review in draft. A readable report from a
  previous policy, unrelated head, or local Factory event has no merge authority.
