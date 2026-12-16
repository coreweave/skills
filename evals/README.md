# Evals

Two layers of evaluation guard this library. They answer different
questions and live in different repos: correctness evals in
`coreweave/skills-evals`, trigger evals here.

## 1. Per-skill correctness evals — `coreweave/skills-evals`

These answer: **given that this skill was triggered, did it produce the
correct outcome end-to-end?**

The scenarios do **not** live in this repo. `coreweave/skills-evals` (separate,
internal) owns the input state, the expected tool calls, the acceptance
criteria, and the runner. Author and change correctness evals there.

What lives here is `skills/<name>/evals/evals.json`: a generated mirror of
that repo's answer keys, so a reader can see which scenarios cover a skill
without a second checkout. Per scenario it carries `user_request`,
`user_turns`, `expect` and `rubric_criteria` copied verbatim, plus a derived
`tier` and a hand-maintained `blocking` flag.

Regenerate it from a local harness checkout:

```bash
python3 evals/sync_skill_evals.py --write --harness /path/to/skills-evals
python3 evals/sync_skill_evals.py                 # --check: fail on drift
```

Two things about how far CI can vouch for these files:

- `validate_skill_evals.py` runs in CI and lints their **shape** — schema,
  required fields, scenario-path form.
- `sync_skill_evals.py --check` proves their **fidelity**, and is *not* wired
  into a workflow, because the harness isn't available to this repo's
  runners. It is a local and nightly tool.

So a green PR means the mirror is well-formed, not that it still matches
upstream. That gap is why the copied fields are generated rather than
hand-maintained: a drifted mirror passes the shape lint while gating
something the harness no longer checks. When this script was written the
committed seeds disagreed with the harness in 18 places, one of them a
blocking pushback case that had lost the only deterministic assertion that
made it a pushback case.

Real-tier scenarios (`*-real*`) exist upstream but provision real
infrastructure, so they are manual-only and deliberately absent from the
mirror.

## 2. Bundle-level trigger evals — `evals/` (this directory)

This directory holds the **trigger eval set** for the entire library.
It answers a different question: **given a realistic customer query,
did the Skill router pick the right skill (or correctly pick none)?**

Trigger evals catch the failure mode that per-skill evals can't:
- A new skill that hijacks queries meant for an existing skill.
- A skill whose description is too narrow and never fires.
- Two skills with overlapping descriptions that confuse the router.

Target size: **200–300 realistic customer queries**, drawn from real
support transcripts, Slack DMs, and Glean searches. Each entry pairs a
natural-language query with the skill that *should* fire (or with
`null` if the correct answer is "no skill applies, just chat").

> **Sanitize before committing.** This directory is committed to a
> repo that ships to customers — anything you put here is effectively
> public. Before you paste a query from a customer transcript, Slack
> thread, or internal channel:
>
> - Remove customer/org names, account IDs, cluster names, project
>   names, ticket IDs, and any other identifiers. Replace with generic
>   placeholders ("my org", "the staging cluster").
> - Remove email addresses, names of internal employees, and any URL
>   that includes a tenant or account identifier.
> - Remove any technical detail that would let a reader infer who the
>   customer was (an unusual GPU mix, a one-of-a-kind deploy pattern).
> - When in doubt, paraphrase rather than quote.
>
> If a query can't be sanitized without losing the phrasing pattern
> you're trying to capture, write a *synthetic* equivalent in the
> same register. The eval doesn't care that the words are real — it
> cares that the phrasing distribution matches reality.

Schema:

```jsonl
{"query": "I need to spin up a CKS cluster with 8 H100s", "expected_skill": "cw-create-cluster"}
{"query": "how do I create an API token", "expected_skill": null}
{"query": "what's the weather in Paris", "expected_skill": null}
```

`expected_skill` is the **first** skill that should fire, or `null` for "no
skill applies, just chat".

### Multi-skill chains

A composite request needs more than one skill in sequence, and the failure mode
there is invisible to a single-skill label: the first skill fires, the run then
hand-rolls everything downstream instead of consulting the next skill. Add an
optional `expected_chain` to score that separately:

```jsonl
{"query": "Make me a Hello World inference service. Make everything new - cluster, etc.", "expected_skill": "cw-create-cluster", "expected_chain": ["cw-create-cluster", "cw-self-managed-inference"]}
```

- `expected_skill` keeps its exact meaning, so every single-skill entry is
  unaffected. Omit `expected_chain` and nothing changes.
- Order is matched as a **subsequence**, not adjacency — a real run legitimately
  interleaves another skill, such as `cw-verify-workload-health`,
  between the skills you named.
- Chain verdicts (`CHAIN_PASS` / `CHAIN_PARTIAL` / `CHAIN_OUT_OF_ORDER`) are
  reported in their own block, because chaining and routing fail for different
  reasons and have different fixes.

**Put in the chain only what should actually fire.** A greenfield request does
*not* chain into `cw-create-node-pool`: that skill's own description sends the
customer to `cw-create-cluster` when they have no cluster yet, because
`cw-create-cluster` creates the first node pool itself.

**What a chain case measures in the safe arm.** `Bash`/`Write`/`Task` are denied
by default, so a chain case measures whether the run *consults* each skill, not
whether it executes them. That is the intended signal: the observed defect is
that later skills are never loaded at all.

### Why bundle-level matters

A skill that passes its own correctness eval but routes incorrectly is
worse than no skill at all — it hijacks queries from skills that *would*
have handled them well. The bundle-level eval is the safety net for
"pushy" descriptions: writers are encouraged to be aggressive about
listing trigger phrases, and this eval catches when they cross the line
from "pushy" into "promiscuous".

### Running the bundle eval

Two runners share this corpus. They measure the same question at different
fidelities, and only one of them can gate CI:

| | `run_router_evals.py` (CI gate) | `run_trigger_evals.py` (session harness) |
| --- | --- | --- |
| Mechanism | One `messages.create` API call per query: the model is shown each shipped skill's `name` + `description` (from `dist/*/SKILL.md` — the same evidence the production router sees) and must pick one skill or `none` via a strict forced tool call | One headless `claude -p` session per run: the real product, real plugins, real competing tools |
| Needs | `ANTHROPIC_API_KEY` and `pip install -e ".[evals]"` | A Claude Code login with the plugins installed |
| Measures | Top-1 routing on `expected_skill` | Routing **and** `expected_chain`, tool competition, MCP attractors |
| Where | PR preflight, main-branch CI and local runs | Local/manual only |

#### CI gate: `run_router_evals.py`

```bash
pip install -e ".[evals]"     # once; needs the anthropic SDK
export ANTHROPIC_API_KEY=...  # or let CI supply the environment secret

python evals/run_router_evals.py --output results.json
python evals/run_router_evals.py --votes 3   # majority of 3 calls per query
python evals/run_router_evals.py --dry-run   # preflight only, no key needed
```

Gate semantics — the run **fails (exit 1)** when either holds:

- top-1 accuracy < `--min-accuracy` (default **0.90** — CI deliberately does
  not override the flag, so the script default *is* the gate and local runs
  can never disagree with CI about the threshold);
- any entry marked `"required": true` failed, regardless of overall accuracy.

Exit 2 is a config/environment error: a missing `ANTHROPIC_API_KEY`, a label
naming a skill that isn't in `dist/` (or is include-only), malformed JSONL,
an out-of-range `--min-accuracy`, and packaging drift are all caught **before
any API call**; a credential rejection or a request the API refuses outright
(bad `--model`) also exits 2 mid-run. Exit 3 means the API kept failing
transiently after retries. `--votes` must be odd; a ballot with no strict
majority scores as a routing failure. `--min-accuracy` must be a finite
fraction in `[0, 1]` — a NaN or negative threshold would make every
comparison false and report a zero-accuracy run as a pass.

Entries may carry optional `id` (string), `required` (JSON `true`/`false`),
and `notes` (string) fields, and every one of those is **type-checked in
preflight** rather than coerced: `"required": "false"` is a config error, not
a silent `true` that hands the entry a veto over the gate. On all three, an
explicit `null` is read as **the field being absent** — the same rule for each,
so a generator that emits `null` for every unset optional field behaves the
same whichever field it leaves unset — and each such `null` is reported as a
warning, because in a hand-written corpus it is usually a mistake.

`id`s must be unique **and** queries must be unique: two rows with different
`id`s but the same query would be routed twice and counted twice in accuracy.
Query uniqueness is compared **ignoring case and surrounding/repeated
whitespace**, since `"spin up a cluster"` and `"spin up a cluster "` are one
question the router answers twice, double-weighted exactly as an exact
duplicate would be; a real phrasing variant has to differ in words. The
normalization is only for that check — the string sent to the model is always
the raw query, so it can never change a routing result. `expected_chain` is
ignored by this runner (a single forced-choice call can't measure chaining —
that's the session harness's job).

`--dry-run` performs exactly that preflight — packaging parity, corpus shape,
label validity — and stops before the first API call, so it needs no
credential. It also validates baseline shape, but only when `--baseline` is
passed as well, which **CI's `preflight` job does not do**: that job runs
`--dry-run` alone, so no baseline is loaded or checked there. `--dry-run`
proves nothing about accuracy; it is how CI gives every PR (forks included)
real signal without exposing a key.

There is also an experimental `--baseline <previous results.json>` regression
gate (any entry that passed in the baseline must still pass; entries new
since the baseline are exempt). **CI does not wire a baseline yet** — no job
produces or consumes one — so today it is a local comparison tool only.

Router candidates are the **shipped** skills only. Which dist skills ship is
owned by `standalone-skills.yaml` (no `plugin:` = include-only), read through
`scripts/check_plugin_parity.py`, and cross-checked against the committed
`plugins/*/skills/` mirrors — any disagreement refuses to run. Include-only
skills such as `cw-get-kubeconfig` are excluded because the production
router never sees them (the same reasoning as the no-broader-skill rule
below); `--include-unshipped` adds them back for experiments.

##### How CI evaluates routing

[PR preflight](../.github/workflows/trigger-evals.yml) runs on every pull
request. The `changes` job checks the full diff for changes to skills,
generated files, packaging, evals, dependencies and workflow inputs.
For relevant changes, `preflight` runs `python evals/run_router_evals.py --dry-run`
without a model credential. This applies to both forks and same-repository
branches.

The `require-trigger-evals` check always reports a result. It accepts a
successful preflight for relevant changes or a skipped preflight for unrelated
changes. Failed change detection, missing outputs, cancellations and unexpected
skips fail the check. After verifying a live run, add `require-trigger-evals`
to the `Security CI` ruleset on `main`. Requiring the individual preflight
job would miss failures in change detection.

[Model evaluation](../.github/workflows/trigger-evals-main.yml) runs after
relevant pushes to `main` and nightly. The router validates the corpus and
packaging before calling the model. Pushes use one vote per query. Nightly
runs use three. Review the `trigger-eval-results` artifact for accuracy,
failed required cases and any aborted run. A model failure is a post-merge
signal. Investigate the failing queries against the merged change.

##### Configure the model environment

1. In **Settings > Environments**, restrict `evals-main` to the single
   deployment branch `main`. Verify the policy before adding credentials.
2. Store `ANTHROPIC_API_KEY` only in `evals-main`. Remove the old key from
   `evals-pr` and retire that environment once pending PR runs are cleared.
   Keep the key out of repository secrets.
3. Verify that the command below returns only the branch `main`. The job
   checks the event, ref and selected-branch policy before checkout and
   stops if it cannot verify the environment.

```bash
gh api repos/coreweave/skills/environments/evals-main/deployment-branch-policies \
  --jq '.branch_policies[] | [.type, .name]'
```

#### Local session harness: `run_trigger_evals.py`

`run_trigger_evals.py` spawns one headless `claude -p` per run and scores what
the router did. Routing is stochastic, so `--runs` is **per case**, not a total.

```bash
cd evals
./run_trigger_evals.py --dry-run            # session count, spends nothing
./run_trigger_evals.py --limit 3 --runs 1   # small real sweep
./run_trigger_evals.py --no-mcp             # isolate the docs-MCP attractor
```

By default `Bash`, `Write`, `Edit`, `NotebookEdit` and `Task` are denied, so a
run physically cannot provision. That denial also shortens the tool list, which
can itself shift the routing decision being measured — see the module docstring.
`--allow-exec` gives a faithful tool list but a run may create billable
resources.

Chain cases get a larger tool budget (`--chain-max-tools`, default 40) because a
chain needs room to reach its second skill; single-skill cases still stop at
`--max-tools` (default 4).

CI does not gate on this harness — it needs a Claude Code login and installed
plugins. The CI gate is the router eval above.

### Labeling a bare credential query — the no-broader-skill rule

Some snippets are deliberately not routable on their own, in one of two
ways. A snippet with an entry in
[`standalone-skills.yaml`](../standalone-skills.yaml) but no `plugin:` is
`include-only`: the build writes `dist/<skill-name>/SKILL.md` but copies it
into no plugin. A snippet with **no entry at all** is never promoted, so no
standalone directory is written for it either. Either way, customers get
that content **inlined** into the workflow skills that request the snippet,
never as a skill they can trigger by name. Today `generate-kubeconfig` is
include-only (it emits `dist/cw-get-kubeconfig/`) and
`create-api-token` has no entry; [`CORPUS.md`](CORPUS.md) spells out the
difference.

**The rule (scampbell, 2026-08-03):** a query that mentions the API token or
the kubeconfig *alone*, outside the context of a broader use case, is labeled
`null`. It must NOT be routed to a workflow skill that happens to inline the
procedure.

> "those two skills should be inlined wherever they make sense. If someone
> mentions the key or the kubeconfig alone outside the context of the other
> use cases, they should not be routed to one of the broader skills."

Why it matters that this is a rule and not two ad-hoc labels: the tempting
alternative is to point a bare "download my kubeconfig" at whichever workflow
skill carries the inlined copy. That reads helpful and scores green, but it
teaches the router that `cw-self-managed-inference` owns bare-credential
queries — so a customer who only wanted a kubeconfig gets a vLLM deployment
skill loaded, and a genuine inference request now competes with credential
chatter. A skill should claim a credential query only when the customer has
signalled the larger job the credential is *for*.

Applies to every query aimed at content that is not routable on its own,
including the `create-api-token` ones. JSONL takes no comments, so labels
covered by this rule are recorded here:

| Query | Label | Why |
| --- | --- | --- |
| "how do I get my kubeconfig so I can run kubectl against my cluster?" | `null` | `cw-get-kubeconfig` is include-only (browser-first). Bare credential ask. |
| "download the kubeconfig for my CKS cluster" | `null` | Same. |

The 2026-08 corpus growth added eleven more bare-credential queries under
this rule (plus one Terraform-context credential query that the rule does
*not* cover); rather than growing this table, they are catalogued in
[`CORPUS.md`](CORPUS.md).

Two consequences worth stating:

- **Fix the labels in the same PR that withdraws the skill.** The session
  harness scores an expectation naming an uninstalled skill as
  `INVALID_LABEL`, which silently shrinks the scorable set rather than
  failing loudly — a stale label can sit for weeks looking like a pass. The
  CI router gate closes that hole: it refuses to run (exit 2) when a label
  names a skill that isn't in `dist/` or is include-only, so a same-repo
  withdrawing PR goes red until its labels are fixed (for a fork PR, that
  failure lands on the push-to-main run instead).
- **The inlining is what serves the customer**, so the rule only holds if the
  snippet really is included everywhere it belongs. When you withdraw a
  standalone, audit the workflow skills for the include — otherwise `null` is
  just a hole.

### Contributing trigger eval entries

When you ship a new workflow skill, add **at least five** queries to
this set:
- Three that *should* trigger your skill (varied phrasings).
- Two that *look like* they might trigger your skill but should
  actually route elsewhere (or to none).

The negatives are more valuable than the positives — they're how we
catch regressions when someone else ships a similarly-worded skill
later.
