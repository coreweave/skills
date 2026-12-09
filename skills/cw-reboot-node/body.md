# Reboot a CKS node

Help the customer reboot one identified CKS node in their chosen mode, monitor an existing reboot, or cancel a pending safe reboot they own. Verify the resulting lifecycle and readiness state and report whether recovery or cancellation is complete, still pending, or unverified.

Use the [CoreWeave Reboot Nodes guide](https://docs.coreweave.com/products/cks/nodes/reboot) as the authority. These instructions were checked against that guide on December 8, 2026. Prefer `cwic` for requests and `kubectl` for inspection. See [alternate operations](references/alternate-operations.md) for a `kubectl` request, an explicitly requested immediate reboot, cancellation, or recovery after an uncertain submission.

## Required config

Use the directory the agent was invoked from as `<project-root>`. If `<project-root>/.skillconfig/config.md` exists, read only the relevant non-secret setup entries below. Fill missing or `_not set_` entries needed for this operation; monitoring and cancellation need only kubectl. Preserve unrelated settings and never store credentials. The checks are included here so installed copies do not depend on repository-only interview files.

| Key | Needed for | Check or missing-setup action |
| --- | --- | --- |
| `kubectl_client_version` | Node inspection and monitoring | Run `kubectl version --client --output=yaml` and record `clientVersion.gitVersion`. If unavailable, ask the user to set up kubectl before continuing. |
| `cwic_reboot_support` | A new request using cwic | Run `cwic node reboot --help` and record whether it succeeds. If unavailable, explain the documented kubectl alternative and let the user choose it or set up cwic. Skip this check when they already chose kubectl. |

Record only newly verified setup entries in the config file and summarize those entries. A saved entry is a setup hint, not evidence of current access or authorization: check the actual context and node on every run, and re-check a tool if it fails or the environment changed. This workflow does not require the separate `coreweave` CLI or creating a new API token.

## Prerequisites

- An existing CKS cluster and an exact node name.
- Working `kubectl` with authorized access to that cluster; `cwic` is preferred for requests but is optional when the user selects the kubectl method.
- Permission to inspect the node and, for a reboot, change its status. Cancellation additionally needs permission to change the Node itself; the alternate-operations reference lists the exact checks.

## Identify the operation

- Establish the intended cluster, the exact node name, and whether the user wants a new reboot, monitoring, or cancellation. Resolve an ambiguous target before changing anything. Process one identified node at a time.
- For a new standard reboot, explain the two modes and ask which the user wants before submitting a request. Honor an explicit mode choice already made by the user without asking them to choose again:
  - **Safe:** Use for planned maintenance when non-interruptible workloads should finish first. It waits for those workloads, then drains and reboots the node. It can remain pending indefinitely.
  - **Immediate:** Use for urgent maintenance when the user accepts interrupting active workloads. It skips the wait for non-interruptible workloads, but still waits for gracefully interruptible Pods to terminate or reach their termination grace period. It cannot be canceled once requested.

  Require explicit authorization for workload interruption before using immediate mode. Do not switch to it because a safe reboot is slow.
- Check authorization immediately before a mutation. Honor an explicit reboot request when the target, mode, and any workload interruption are already authorized; do not ask again. A request to explain, draft, or evaluate this skill does not authorize a live reboot. Cancellation and changes to taints need authorization for those actions.
- For applying staged Node Pool configuration, follow [Apply Node Pool Configuration Updates](https://docs.coreweave.com/products/cks/nodes/apply-updates). Do not substitute a standard reboot.
- If the task is investigation of a GPU fault, inspect the lifecycle state first. CoreWeave handles necessary GPU-fault reboots automatically; do not add a manual reboot to that investigation.

## Inspect before a new request

Use the user's existing authorized Kubernetes access. Run `kubectl config current-context` and establish that it is the intended cluster. `cwic` must use access configured for that same cluster. If the target cannot be established, ask for the correct context; do not guess. Do not read credential files or print token values. If setup is missing, use [the documented authentication setup](https://docs.coreweave.com/products/cks/nodes/manage#authenticate-cwic) with the user.

Use the tools established in Required config. If the user selects the kubectl request method, follow its permission checks in the alternate-operations reference.

Set a task-specific variable to the exact confirmed node name, then read its state:

```bash
REBOOT_NODE='exact-confirmed-node-name'
kubectl get node "$REBOOT_NODE" -o json
```

Inspect these fields in the returned Node:

| Field                                            | Decision                                                                     |
|--------------------------------------------------|------------------------------------------------------------------------------|
| `metadata.name`                                  | Must identify the requested node.                                            |
| `status.conditions`, type `PhaseState`, `reason` | Must be `production` before a new request.                                   |
| Condition `PendingPhaseState`, `reason`          | Must not name a pending target.                                              |
| Label `node.coreweave.cloud/pending-state`       | Must not name a pending target, even if the condition is clear.              |
| Condition `CWActive`, `status`                   | Describes activity. `True` does not itself block a safe reboot.              |
| Condition `Ready`, `status`                      | Describes Kubernetes readiness; it does not establish that the node is idle. |

If state is missing, unfamiliar, or inconsistent, inspect further rather than treating it as clear. If a transition is pending or the node is outside `production`, leave it unchanged and report that transition. For a monitoring request, continue monitoring instead of submitting another request.

On a GPU node, inspect `spec.taints`. The guide calls for changing a customer-applied `NoExecute` taint to `NoSchedule` before rebooting to allow post-reboot verification. Resolve the scheduling implications and authorization before changing the configuration that owns the taint. If ownership is unclear, ask; leave CoreWeave-managed taints unchanged. A standard reboot does not itself guarantee a new HPC Verification result.

> **Checkpoint:** Before changing a customer-owned taint, show the exact node or Node Pool configuration, the proposed change, and its scheduling effects. Proceed only with authorization for that change; permission to reboot alone is insufficient. Honor authorization already given for the same change.

## Submit one request in the chosen mode

Prepare a descriptive message with a request identifier, such as the user's change ticket or a unique operation identifier. Keep the cluster, node, request identifier, submission time, and mode in the operation record so the request can be identified later.

Re-read the node immediately before submission and confirm the same preflight conditions and authorization. Assign the message as a safely quoted argument; do not evaluate user-supplied text as shell code.

For **safe** mode:

> **Checkpoint:** Confirm the cluster, exact node, safe mode, and that the request can remain queued and reboot later. If the user already authorized that request, proceed without asking again; otherwise obtain their confirmation before submitting it. A mode answer supplies authorization only when it clearly applies to the identified reboot request.

```bash
REBOOT_MESSAGE='authorized-purpose-and-request-identifier'
cwic node reboot --safe --message "$REBOOT_MESSAGE" "$REBOOT_NODE"
```

Always include `--safe` for safe mode. The bare `cwic node reboot` command requests an immediate reboot; pressing Enter at its active-node prompt accepts the immediate option. Never use bare invocation as a safe-mode fallback.

For **immediate** mode, set `REBOOT_MESSAGE` as above and follow [Explicitly requested immediate reboot](references/alternate-operations.md#explicitly-requested-immediate-reboot), then continue with the recovery checks below.

If the command fails or its response is lost, inspect the node before considering another submission. A failed client command does not prove the request was rejected. Follow the uncertain-submission guidance in the reference rather than blindly retrying or overwriting an existing transition.

## Observe recovery

Inspect the same node with read-only polls. Use a finite observation window and report the window used; the guide supplies no universal reboot duration. Do not confuse the end of the observation window with cancellation of a pending request.

Track `PhaseState.reason`, `PendingPhaseState.reason`, the pending-state label, and `Ready.status`. Preserve the observations needed to distinguish a queued request, an in-progress reboot, and recovery. A single `production`/`Ready=True` observation immediately after submission may be the pre-reboot state; do not call that completion.

Report **complete** only when the reboot's progress and return to `production` are established, `Ready=True`, and available evidence shows workloads can resume or schedule as expected. If the transition was missed or workload recovery cannot be checked, state the unverified part explicitly. Do not create a test workload or change scheduling settings solely to manufacture that evidence without authorization.

Report **pending** if the safe request is still waiting. Inspect the node's conditions and, with suitable access, its Pods to explain the wait. Do not delete blocking workloads or switch to immediate mode to make progress.

If the node stays in a reboot state or fails to recover beyond the expected operational interval, collect `kubectl describe node "$REBOOT_NODE"` and the request record. Prepare the information for CoreWeave Support; do not send it without the user's instruction. Do not issue a second reboot or a reconfigure operation as recovery.

Keep HPC Verification separate: returning to `production` does not prove that a fresh test ran or passed. If the user requires fresh verification, follow [on-demand verification](https://docs.coreweave.com/platform/fleet-management/hpc-verification#verify-a-node-on-demand) as an additional authorized operation.

## Report the outcome

State the cluster and node, requested mode, request identifier and time, observed lifecycle and readiness, and whether the result is complete, pending, in progress, blocked, or unverified. Include workload recovery evidence or its limitation. For a pending request, say that it remains queued and can still reboot the node later. Include the next useful action without implying it has been performed.
