
# Add a node pool to an existing CKS cluster

You are helping a CoreWeave customer add a **node pool** (GPU or CPU compute) to a
CKS cluster that **already exists and is Running**. This is "Phase 2" of the
[CoreWeave reference architecture](https://github.com/coreweave/reference-architecture)
workflow, run on its own against a cluster you did not necessarily create in this
Terraform state.

> **Scope check.** If the customer does **not** yet have a cluster, stop and use the
> `cw-create-cluster` skill instead — it creates the VPC, cluster, and first node
> pool in one flow. This skill is only for adding compute to an existing cluster.

---

## Before you start

Confirm these prerequisites:

- The customer has a **running CKS cluster** (status **Running** in the Console).
- They have the **CKS Admin** role (or are an org administrator).
- They have a **CoreWeave API access token**. If they need one, walk them through the shared atomic below:

  {{include:create-api-token}}

- **Terraform >= 1.2** and **kubectl** are installed locally. Check with
  `terraform version` and `kubectl version --client`.
- They have available **node-type quota** for the instance types they want.
- They have a **downloaded kubeconfig** for the target cluster. Node pools are
  applied through the Terraform **Kubernetes provider**, which reads this same file
  — so the context selected in it decides which cluster receives the pool. This is
  the one step an agent cannot do autonomously today: there is no programmatic way
  to fetch an existing cluster's kubeconfig. If they need one, walk them through the
  shared atomic below (get the token first — it is embedded in the kubeconfig):

{{include:generate-kubeconfig}}

**The Cloud Console is at `console.coreweave.com`** (not `cloud.coreweave.com`).

---

## Step 1 — Confirm the target cluster and check node-type quota

Node pools are created as Kubernetes CRDs *on* a cluster, so the cluster must be
**Running** first. Confirm the cluster name and that it is healthy (Console →
Compute → Clusters → [cluster name]).

CoreWeave has no quota API or Terraform data source that can be read *before* a
pool exists. But quota is **not** invisible: once a NodePool is created, the
CRD's own status carries an explicit, machine-readable verdict. That status is
authoritative — trust it over anything a person reports from the Console.

### The authoritative check — the NodePool's `Quota` condition

```bash
# Bind the file and the context: nothing exported in an earlier shell call is
# still in effect, and an unbound kubectl reads ~/.kube/config.
KCFG=<the kubeconfig path verified above>
kubectl --kubeconfig "$KCFG" --context <existing-cluster-name> \
  get nodepool <pool-name> -o jsonpath='{range .status.conditions[?(@.type=="Quota")]}{.status} {.message}{"\n"}{end}'
```

Two outcomes matter:

| Output | Meaning | What to do |
|---|---|---|
| `True nodePool is under quota for instance type …` | The org holds quota for this type in this zone. | Proceed; wait for nodes. |
| `False quota limit is 0 for instance type …` (reason `NotSet`) | The org has **no quota at all** for this type here. | **Stop waiting.** No node will ever arrive. |

`reason: NotSet` is a hard zero, not a queue. Distinguish it from the `Capacity`
condition's `QueuedAwaitingCapacity`, which *does* resolve on its own — that one
means "you have quota, the zone is busy." Confusing the two costs a long wait
for a node that was never coming.

> **Zone availability is not org quota.** A zone page listing an instance type
> means CoreWeave offers it there, not that this org may provision one. In
> US-EAST-04A, for example, `gd-1xgh200` is the only single-GPU type on offer
> and is the obvious pick for a small model — and an org can hold exactly zero
> quota for it. Only the `Quota` condition answers the org-specific question.

### Check quota BEFORE committing to a type

`spec.instanceType` is **immutable** on an existing NodePool. Changing it fails
with `Invalid value: "…": InstanceType cannot be changed`, so a wrong first
guess means destroying the pool and recreating it, not editing it.

While `status.currentNodes` is `0` no node has been billed, so destroying an
empty pool costs nothing — that is what makes the probe cheap. Prove that
before you destroy anything, rather than assuming it:

> **Checkpoint:** This is a `terraform destroy`, and the name you bind to
> `POOL` is what decides which pool disappears — a stale or mistyped name
> destroys a pool that may be billing nodes right now. So read the count for
> the exact pool you are about to target, binding the file and the context in
> the same call:
>
> ```bash
> KCFG=<the kubeconfig path verified above>
> POOL=<the pool you are about to target>
> kubectl --kubeconfig "${KCFG:?bind the kubeconfig first}" --context <existing-cluster-name> \
>   get nodepool "${POOL:?name the pool you are targeting}" \
>   -o jsonpath='{.status.currentNodes}{"\n"}'
> ```
>
> Tell the customer the pool name and the count **verbatim** — "about to
> destroy node pool `<POOL>` on cluster `<existing-cluster-name>`,
> `currentNodes: <n>`" — and get confirmation before running the destroy. If
> the count is anything but `0`, or either command errors, **STOP — do not run
> the destroy.** A non-zero count means nodes are billing and this is no longer
> the cheap probe: say so and ask the customer what they actually want removed.
> Then bind `POOL` to that same value in the destroy below, which re-reads the
> count for whatever `POOL` names — so the pool you cleared here is the pool
> that actually goes.

```bash
set -euo pipefail
KCFG=<the kubeconfig path verified above>
POOL=<the same pool you cleared at the checkpoint>
# Enforced re-assertion, in the SAME call as the destroy: the gate above ran in
# an earlier call, the pool may have picked up a node since, and nothing exported
# there is still in effect. `set -e` stops here on a non-zero count or on a read
# error, and the destroy targets the pool this assertion just cleared — not a
# name retyped from memory.
test "$(kubectl --kubeconfig "${KCFG:?bind the kubeconfig first}" --context <existing-cluster-name> \
  get nodepool "${POOL:?name the pool you are targeting}" -o jsonpath='{.status.currentNodes}')" = "0"
terraform destroy -auto-approve -target="module.nodepool[\"$POOL\"].kubernetes_manifest.nodepool[0]"
```

If the customer does not know which types their org holds, applying an empty
pool, reading the `Quota` condition, and destroying it is a legitimate and
inexpensive way to find out. Say what you are doing and why, rather than
silently cycling through types.

### Asking the customer, as a supplement

The Console's **Administration → Quotas** page is still useful for the whole
picture (how many of each type, across zones), and worth asking for when the
cluster does not exist yet:

> "Before we add the node pool, can you check **console.coreweave.com →
> Administration → Quotas** and tell me which GPU/CPU instance types you have
> quota for in the cluster's zone, and how many?"

Treat the answer as a starting hypothesis, not a verdict. If the customer says
they have quota and the `Quota` condition says `NotSet`, the condition is right.

---

## Step 2 — Gather node pool configuration

Collect for each node pool the customer wants:

| Field | Required | Default | Notes |
|-------|----------|---------|-------|
| **Pool name** | Yes | — | e.g., `gpu-pool`, `cpu-pool` |
| **Instance type** | Yes | — | e.g., `gd-8xh100ib-i128`, `cpu-4`. Must match quota. |
| **Node count** | Yes | — | Target number of nodes |
| **Autoscaling** | No | `false` | If true, also collect min and max nodes. Record the **max** — the confirmation gate sizes an autoscaling pool at its ceiling, not its initial target, because that is what can be billed without passing the gate again. |

Cross-reference requested instance types against the quota from Step 1. Warn if the
customer is requesting more nodes than their quota allows.

---

## Step 3 — Configure Terraform for a node-pool-only apply

{{include:fetch-pinned-ref-arch}}

Only after `PINNED OK`, work from the Terraform directory:

```bash
cd /tmp/claude/cw-ref-arch/terraform
```

### Write terraform.tfvars

The reference architecture's `main.tf` instantiates the `network` (VPC) and `cks`
(cluster) modules **unconditionally** — only `create_nodepool` and `create_dfs_pvc`
are gated. So you must still supply valid values for the required cluster/VPC
variables even though you are not creating them, plus the kubeconfig path and the
node pool config. See `references/nodepool-reference.md` for the full variable
reference and example tfvars (single pool and multi-pool `nodepools` map).

```hcl
# Required even for a node-pool-only apply (the modules are evaluated):
zone               = "US-EAST-04A"
vpc_name           = "<existing-vpc-name>"
cluster_name       = "<existing-cluster-name>"
kubernetes_version = "v1.35"
vpc_prefixes       = [...]   # no default; reuse the reference-architecture values
host_prefixes      = [...]   # no default; reuse the reference-architecture values

# Node pool:
cks_kubeconfig_path = "/path/to/downloaded/kubeconfig"
create_nodepool     = true
create_dfs_pvc      = false
```

### Set the API token

Never write the token to tfvars — set it as an environment variable:

```bash
export TF_VAR_coreweave_api_token="<TOKEN>"
```

> **Checkpoint:** Show the generated `terraform.tfvars` to the customer and confirm
> before proceeding. (The cost gate comes at the plan checkpoint in Step 4, where
> the quantities are read from the plan itself.)

---

## Step 4 — Apply the node pool (targeted)

Because the cluster and VPC already exist (and you have no spare cluster quota to
recreate them), apply **only** the node pool module so Terraform does not try to
create a new VPC + cluster:

```bash
terraform init
terraform plan -target=module.nodepool
```

> **Checkpoint:** Show the plan. It should show only node pool creation (as
> `kubernetes_manifest` resources) — **no** `coreweave_networking_vpc` or
> `coreweave_cks_cluster`. Then gate the apply on all three of the following, and
> never proceed on a mismatch or an unverifiable context — fail closed, not open:
>
> 1. **Context check — check the file Terraform will use, not the ambient one.**
>    The Kubernetes provider is wired to `config_path = var.cks_kubeconfig_path`,
>    so a bare `kubectl config current-context` proves nothing about this apply:
>    the ambient context and the provider's file are independent, and
>    `KUBECONFIG` does not survive between agent shell calls. Read the path out
>    of `terraform.tfvars` and check *that* file, in one shell call:
>
>    ```bash
>    CKS_KCFG=$(awk -F'"' '/^[[:space:]]*cks_kubeconfig_path[[:space:]]*=/{print $2}' terraform.tfvars)
>    echo "provider kubeconfig: ${CKS_KCFG:?cks_kubeconfig_path is not set in terraform.tfvars}"
>    kubectl --kubeconfig "$CKS_KCFG" config current-context
>    ```
>
>    Include the resolved name verbatim in the confirmation, e.g. "About to
>    apply to cluster: `<resolved-context>` (from `<path>`) — expected:
>    `<existing-cluster-name>`". If it does not match exactly, or either command
>    errors, **STOP — do not run the apply.** Fix `cks_kubeconfig_path`, or run
>    `kubectl --kubeconfig "$CKS_KCFG" config use-context <existing-cluster-name>`,
>    then re-run the check and proceed only after it prints the target cluster
>    exactly. Do not `use-context` on the ambient kubeconfig and treat that as
>    fixed — it is not the file Terraform reads.
> 2. **Cost.** State what this apply bills, with the quantities read from the
>    plan: "This creates N × `<instance-type>` GPU nodes — billed while running
>    regardless of load — and/or M × `<instance-type>` CPU nodes." GPU nodes are
>    sold whole: an `8x` SKU bills all 8 GPUs even if the workload uses one. For
>    a pool with `autoscaling = true`, state its `nodepool_max_nodes` ceiling
>    alongside `nodepool_target_nodes` — "starts at N, can reach MAX without
>    returning here" — since it can scale to that ceiling and bill for it
>    without passing this gate again.
{{include:size-scaled-confirmation}}

Then apply — assertion and apply in **one** shell call, because the gate above
ran in a call of its own:

```bash
set -euo pipefail
CKS_KCFG=$(awk -F'"' '/^[[:space:]]*cks_kubeconfig_path[[:space:]]*=/{print $2}' terraform.tfvars)
EXPECT=<existing-cluster-name>
# Enforced re-assertion, in the SAME call as the apply: the gate above ran in an
# earlier call, and anything could have re-pointed that file since. `set -e`
# stops here on a mismatch, so the apply cannot run unguarded.
test -f "${CKS_KCFG:?cks_kubeconfig_path is not set in terraform.tfvars}"
test "$(kubectl --kubeconfig "$CKS_KCFG" config current-context)" = "$EXPECT"
terraform apply -target=module.nodepool -auto-approve
```

> A `-target`ed apply does **not** import the existing cluster into Terraform state.
> Keep using `-target=module.nodepool` for follow-up changes against this cluster — a
> plain `terraform apply` would try to create a new VPC + cluster.

> **Upstream enhancement request — [coreweave/reference-architecture](https://github.com/coreweave/reference-architecture).** Two changes would make "node pool only, against an existing cluster" a first-class, agent-drivable path: (1) `create_cluster` / `create_vpc` toggles that gate the `network` and `cks` modules, mirroring the existing `create_nodepool` / `create_dfs_pvc` flags; and (2) a kubeconfig data source (e.g. `data "coreweave_cks_cluster"`) or a `coreweave` CLI step that fetches an existing cluster's kubeconfig without a manual Console download. Until both land, the targeted apply above is the only option.

---

## Step 5 — Verify node delivery

A successful Terraform apply confirms that the NodePool resource was accepted.
Check whether it acquired the requested nodes before reporting completion.
Repeat this check for each pool you created, using the same kubeconfig as
Terraform and the verified cluster context in the same shell call:

```bash
set -euo pipefail
CKS_KCFG=$(awk -F'"' '/^[[:space:]]*cks_kubeconfig_path[[:space:]]*=/{print $2}' terraform.tfvars)
EXPECT="<existing-cluster-name>"
POOL="<created-pool-name>"
test "$(kubectl --kubeconfig "${CKS_KCFG:?cks_kubeconfig_path is not set}" config current-context)" = "$EXPECT"
kubectl --kubeconfig "$CKS_KCFG" --context "$EXPECT" get nodepool "$POOL" -o json
kubectl --kubeconfig "$CKS_KCFG" --context "$EXPECT" get nodes \
  -l "compute.coreweave.com/node-pool=$POOL" -o wide
```

If the context check or a read fails, report that verification is incomplete.
Do not use another cluster's output or substitute the Terraform result for
observed status. Read and explain these fields from the NodePool JSON:

| Field | What it tells the customer |
|---|---|
| `spec.targetNodes` | The requested count, which the autoscaler can change. |
| `status.currentNodes` | Nodes that have joined the cluster for this pool; this count alone does not prove they are `Ready` or schedulable. |
| `status.queuedNodes` | Nodes requested but waiting to be assigned capacity. |
| `status.inProgress` | Nodes assigned but still booting or registering. |
| `status.conditions` | Read `type`, `status`, `reason`, and `message`, especially for `Validated`, `Capacity`, `Quota`, and `AtTarget`. Capacity and quota are conditions, not standalone status fields. Their status is `True`, `False`, or `Unknown`; the table columns show reasons such as `Under` or `NotSet`. |

Use the [Node Pool status guide](https://docs.coreweave.com/products/cks/nodes/nodepool-status)
to interpret the observation:

- **Delivering:** nodes normally move from queued to in progress to current.
  Booting a new node can take up to 15 minutes. If delivery is progressing,
  recheck at 30-second intervals for up to two minutes in this interaction;
  report the latest counts if it is still pending. This observation window is
  not a provisioning deadline.
- **Waiting for capacity:** `QueuedAwaitingCapacity`, `Partial`, or
  `NoneAvailable` means capacity is limiting delivery. Check the quota
  condition too. CKS retries as capacity becomes available; do not promise
  an arrival time or recreate the pool to clear the queue.
- **Quota blocked:** `NotSet` means no quota is configured; direct the customer
  to [support](https://docs.coreweave.com/support) to request quota. `Over`
  means no quota headroom remains for this request; explain that they can
  reduce the request within quota or request more quota. Report the condition's
  reason and message. Do not
  keep waiting as though this were boot time. `Under` alone does not prove
  the whole target can be delivered: quota can cap a request to the remaining
  headroom. Investigate a short queue using the guide's quota guidance.
- **Configuration rejected or status unavailable:** explain `Validated`
  failures from their reason and message. Treat missing counts or conditions,
  status `Unknown`, or reason `InternalError` as unverified; retry the check
  rather than inferring invalid configuration, exhausted quota, or success.
  For unexplained shortfalls, read
  `kubectl describe nodepool "$POOL"` with the same explicit kubeconfig and
  context to inspect conditions and events.
- **At target:** a fully delivered pool has `CURRENT` equal to `TARGET`, with
  `QUEUED` and `INPROGRESS` at zero and healthy validation, capacity, and quota
  conditions. Verify the matching Nodes' `Ready` status and schedulability
  separately before claiming usable compute. An intentional target of zero
  is valid; do not require a node or call it ready compute.

After verification, use **Report the result** below, including when delivery
is complete or blocked. Do not declare success from apply alone.

Remind the customer:

- **Do NOT install the NVIDIA GPU Operator** — CoreWeave manages it on CKS. Manual
  installation causes conflicts and breakage.
- Node creation is asynchronous; use the observed status above to explain
  progress and blockers.

### (Optional) Confirm the new nodes are actually doing work

Once the checks above confirm the pool's nodes are `Ready` and schedulable,
this optional step goes one step further and checks whether the GPUs are actually
being **utilized** by a workload — useful when the customer has (or is about
to run) a workload on the new pool and wants confirmation the hardware is
live. Skip it if they only wanted the capacity added. Nodes with no workload
scheduled yet will correctly report zero GPU utilization — that is expected,
not a failure.

Use the node pool's namespace/workload as the pod selector (or omit the pod
row if no workload is running on the new nodes yet).

{{include:verify-workload-health}}

---

## Report the result

Start the final response with this status block for each created pool. Fill in
every line from this run's observations; unavailable counts or readiness stay
unverified. Keep the delivery sequence and full-delivery definition in the
customer-facing response even when the pool is already delivered or blocked.

> **Pool:** `<pool>` on `<cluster>` — <creation and delivery outcome>.
>
> **Counts:** target <n>; queued <n>; in progress <n>; current <n>.
>
> **Delivery:** Nodes normally move from queued (awaiting capacity) → in progress
> (booting or registering) → current (joined). Full delivery means current equals
> target, with queued and in progress both zero. <Explain where this pool's
> observed counts place it in that progression.>
>
> **Conditions:** Capacity <observed status/reason and message meaning, or not
> reported>; Quota <observed status/reason and message meaning, or not reported>.
> <Explain any relevant validation or target condition and the actual blocker.>
>
> **Readiness:** <Separate evidence that matching Nodes are Ready and schedulable,
> or that no Nodes exist or readiness remains unverified.>
>
> **Next:** <Action for the observed state; include the scoped recheck command if
> pending or unverified>. [Node Pool status guide](https://docs.coreweave.com/products/cks/nodes/nodepool-status).

Use the returned JSON for condition statuses: a missing condition is **not
reported**, not an observed `Unknown` status. Creation, delivery, and usable
compute are separate facts; counts alone do not establish readiness. Keep any
setup recap and relevant operational reminders after this block.

---

## Common mistakes

**Creating the node pool on the wrong cluster.** Multi-cluster kubeconfigs are
common — but the ambient context is not what Terraform reads. The Kubernetes
provider uses `config_path = var.cks_kubeconfig_path`, so switching the ambient
context fixes nothing. Point `cks_kubeconfig_path` at the right file and verify
that file with `kubectl --kubeconfig "$CKS_KCFG" config current-context` — fail
closed, per the Step 4 checkpoint: never apply on a mismatched or unreadable
context.

**Running before the cluster is Running.** Node pools are Kubernetes CRDs; if the
cluster isn't ready the Kubernetes provider can't connect and Terraform fails.

**Forgetting `-target=module.nodepool`.** A plain `terraform apply` tries to create a
new VPC + cluster (the modules aren't gated) and fails without cluster quota.

**Forgetting the API token.** If `TF_VAR_coreweave_api_token` isn't set,
`terraform apply -auto-approve` fails.

**Requesting instance types without quota.** Terraform accepts the config but the
node pool never provisions nodes. Cross-reference against quota from Step 1.

---

## References

- `references/nodepool-reference.md` — Node pool variables, single-pool and
  multi-pool (`nodepools` map) example tfvars, and verification guidance.
- [Node Pool status](https://docs.coreweave.com/products/cks/nodes/nodepool-status) — Counts, conditions, events, and capacity or quota diagnosis.
- [Reference architecture repo](https://github.com/coreweave/reference-architecture)
- [CoreWeave Terraform provider](https://registry.terraform.io/providers/coreweave/coreweave/latest/docs)
- [CKS documentation](https://docs.coreweave.com/products/cks/clusters/introduction)
