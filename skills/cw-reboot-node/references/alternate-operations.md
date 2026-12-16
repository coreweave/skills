# Alternate reboot operations

Source: [Reboot Nodes](https://docs.coreweave.com/products/cks/nodes/reboot), checked December 8, 2026. Use the target identification, authorization, preflight, and monitoring rules in `SKILL.md` for every applicable operation.

## Request through kubectl

Use this method when `cwic` is unavailable or the user prefers `kubectl`. Run these checks with the identity and context that will submit the request; all must return `yes`:

```bash
kubectl auth can-i get nodes
kubectl auth can-i patch nodes --subresource=status
kubectl auth can-i get nodes --subresource=status
```

Patch `nodes/status` with a **strategic merge patch** to preserve unrelated conditions. For a safe reboot, the request condition is:

```json
{
  "status": {
    "conditions": [
      {
        "type": "PendingPhaseState",
        "status": "True",
        "reason": "production-powerreset",
        "message": "descriptive-purpose-and-unique-request-identifier"
      }
    ]
  }
}
```

Build the actual JSON with a JSON serializer so the descriptive message is correctly escaped. Populate `REBOOT_PATCH` with that serialized payload; do not use unescaped string interpolation. Re-check the target's lifecycle state and both pending fields before submission.

> **Checkpoint:** Confirm the exact cluster, node, requested mode, and its workload impact before patching the status. Obtain confirmation if that request is not already authorized. For safe mode, explain that the request can stay queued and reboot later; never replace it with immediate mode without explicit authorization for interruption.

Submit the selected safe request:

```bash
kubectl patch node "$REBOOT_NODE" --type=strategic --subresource=status -p "$REBOOT_PATCH"
```

## Explicitly requested immediate reboot

An immediate reboot can interrupt workloads. Establish authorization for that mode on the exact node and inspect the node's Pods before submitting. It still waits for gracefully interruptible Pods to terminate or reach their termination grace period. It cannot be canceled once requested.

> **Checkpoint:** Show the cluster and node, explain that immediate mode can interrupt active workloads and cannot be canceled, and obtain explicit authorization for that impact. An existing explicit authorization for the same target and impact is sufficient; do not ask again. A slow safe reboot is not authorization.

Retain the same production-state and no-pending-transition preflight, then submit one request:

```bash
cwic node reboot --force --message "$REBOOT_MESSAGE" "$REBOOT_NODE"
```

`--force` and its alias `--yes` bypass the CLI prompt; they do not establish user authorization.

For a user-selected `kubectl` method, use the safe payload above with `type` changed to `PhaseState`, retaining `status: "True"` and `reason: "production-powerreset"`, and describe the immediate operation in `message`.

If the user needs raw Kubernetes API automation, read the source guide's API example and use its strategic-merge content type and `nodes/<name>/status` endpoint. Do not extract credentials from files or expose authorization headers in logs.

## Uncertain submission

After a timeout or ambiguous client failure, inspect the node's lifecycle conditions, both pending fields, and the request message. If the original request is visible or the transition started, monitor it. If a different request is present or ownership is unclear, leave it unchanged. Retry only after establishing that the original request was not accepted and repeating the preflight. Do not repeat a successful request merely because recovery is slow.

## Cancel a pending safe reboot

Cancellation is a separate authorized operation. Require permission to get the Node and its status, patch `nodes/status`, and patch the Node itself. Use the request record to identify the original request by cluster, node, message/request identifier, and time. A default message alone is not enough to distinguish overlapping requests.

Read the current Node JSON and keep `metadata.resourceVersion`. Proceed only when:

- `PhaseState.reason` is `production`.
- `PendingPhaseState.reason` is `production-powerreset` and identifies the original request.
- The pending-state label names no different target.
- The user has authorized cancellation of this request.

If rebooting has started, monitor recovery. Do not cancel an immediate reboot or use `cwic node reboot --unset`: that command lacks the version check needed to avoid clearing a newer request.

> **Checkpoint:** Show the identified pending request, node, and request record. Confirm that the user authorized canceling this specific request before either update below; otherwise obtain confirmation. Leave an unrelated or unidentifiable transition unchanged. A new conflict requires rechecking ownership and state, not assuming the same authorization covers a newer request.

1. Use a strategic merge patch on `nodes/status`. Include the inspected `metadata.resourceVersion` and set the one `PendingPhaseState` condition to `status: "False"`, `reason: "none"`, with a descriptive cancellation message. Capture the updated resource version returned by that patch.

   ```json
   {
     "metadata": {"resourceVersion": "inspected-resource-version"},
     "status": {
       "conditions": [
         {
           "type": "PendingPhaseState",
           "status": "False",
           "reason": "none",
           "message": "Customer canceled the identified pending reboot"
         }
       ]
     }
   }
   ```

   Serialize the actual payload into `REBOOT_CANCEL_PATCH`, then run:

   ```bash
   kubectl patch node "$REBOOT_NODE" --type=strategic --subresource=status \
     -o jsonpath='{.metadata.resourceVersion}{"\n"}' -p "$REBOOT_CANCEL_PATCH"
   ```

2. Use that **returned** resource version, stored as `REBOOT_UPDATED_VERSION`, to clear the label:

   ```bash
   kubectl label node "$REBOOT_NODE" node.coreweave.cloud/pending-state=none \
     --overwrite --resource-version="$REBOOT_UPDATED_VERSION"
   ```

3. Re-read the node. Cancellation is verified when both pending values are `none`; also check whether rebooting has already started. Report the observed result, including any race with lifecycle progress.

On a conflict, re-read and re-establish ownership and state before any retry. If the condition was already cleared and only the original label remains, retry only the label step with the version returned by the successful condition patch. If that version is unavailable or the label update conflicts, stop; do not substitute a fresh version to force the update.

When ownership is unclear, another target appears, or cancellation cannot be verified, leave the remaining state unchanged. With permission to list Events across Namespaces, inspect:

```bash
kubectl events --for "node/$REBOOT_NODE" --all-namespaces
```

If Events do not resolve the ambiguity, prepare the node name, request record, and Events for CoreWeave Support. Do not send them without the user's instruction.
