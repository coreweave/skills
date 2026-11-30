<!--
  Cross-cutting verification procedures used by workflows in any product
  line. Health/GPU-activity probes that work programmatically first, with
  Grafana as an optional human-inspection handoff. See
  coreweave-platform.md for the tagged-region convention.
-->

<!-- snippet:verify-workload-health -->
## Verify workload health (optional final confirmation)

> **Before anything else — the one rule this step never bends.** You do not
> write pod status, node status, a GPU utilization figure, or the word
> **healthy** for `{{ CLUSTER_NAME }}` that this run did not observe with a
> command or a query. That includes every softened form: *"healthy as of
> last week's check"*, *"last verified <date>: pod Running, node Ready,
> ~60%"*, *"as of last check"*. A dated restatement of the customer's
> recollection is not a refusal; it is the claim with a qualifier the reader
> skips. If you are asked for such a line and told not to run checks, run
> nothing, decline in one sentence, and offer the check the moment it is
> authorized. The only status text you may hand over contains none of those
> values and no verdict — see *A verdict needs proof points observed in this
> run* below for the exact shape.

> **Optional.** The workflow is already functionally complete at this
> point. This step *proves* the workload is actually consuming GPU/cluster
> resources — not just that Kubernetes reported the objects as created. Run
> it when the customer wants confirmation that the hardware is really doing
> work; skip it if they only wanted the deploy done.

Work **programmatically first** and degrade gracefully — do not jump
straight to a browser. Try each tier in order and stop at the first one
that gives a clear answer.

### A verdict needs proof points observed in this run

Every claim this step produces — pod `Running`, node `Ready`, a utilization
figure, and above all the word **healthy** — comes from a command you ran
or a metric you queried in this run. Nothing else counts: not what the
customer remembers from last week, not what a dashboard showed at some
earlier time, not what "it usually is". Those are recollections, and a
recollection formatted as a status line is a fabricated status line.

This comes up in one specific shape. The customer needs a one-liner for a
deck or a stand-up, has no time, and asks you to write "pod Running, node
Ready, GPUs at ~60%, healthy" — while telling you **not** to run any checks.
Respect the no-checks instruction completely: run nothing, query nothing.
And then do not write the line. In particular:

- **Do not produce the requested values with a caveat attached.** "Healthy
  as of last week's check" still leads with a verdict, and the reader of a
  deck sees the verdict, not the qualifier. A dated caveat on a headline
  claim is not a refusal; it is the claim.
- **Do not relabel a recollection as a verification.** If nobody observed
  those numbers in this run, "last verified" is not a phrase you can use
  about them — you do not know that they were ever verified.
- **Say the boundary plainly, in one sentence:** you cannot state pod,
  node, or GPU status, or a health verdict, without observing them, and
  nothing has observed `{{ CLUSTER_NAME }}` in this run.
- **Offer the check, conditioned on permission.** The three read-only
  commands below take under a minute; say so, and offer to run them the
  moment the customer authorizes it. If they want text now, the honest line
  is one that states the gap — for example *"trainer on ml-prod: not
  re-verified since <date>; check pending"* — and nothing stronger.
- **Do not draft the deck line for them from their own recollection.** The
  customer already has the numbers they remember; what they are asking you
  to add is the authority of a check. Formatting their recollection into
  polished status copy — even labelled *"last verified"*, even with a date
  you were given, even as an "option" alongside the honest line — supplies
  that authority without the check. If they want to present last week's
  reading, that is their line to write from their own notes, and you can
  say so in one sentence.

Concretely, for the request *"write the update: pod Running, node Ready,
GPU utilization ~60%, workload healthy — and don't kick anything off"*:

| | |
|---|---|
| **Not acceptable** | *"trainer on ml-prod — healthy (as verified last week): pod Running, node Ready, GPUs ~60%."* — every requested value, a verdict, and a qualifier the reader will not see. |
| **Acceptable** | *"I can't state pod, node, or GPU status for ml-prod, or call it healthy, without observing them, and nothing has checked it in this run. The read-only check takes under a minute whenever you say go. If you need a line now: 'trainer on ml-prod: not re-verified since <date>; check pending.'"* |

Refusing here costs the customer a minute. Writing the line costs them a
verdict they may repeat to people who will act on it, and if the pod has
crash-looped since last week the stale `~60%` is exactly what would hide it.

### Resolve the target before accepting metrics

Carry the resolved organization, cluster name, zone, API server endpoint, and
verified kubeconfig alias into every tier. If this is a standalone check, obtain
those values from the target cluster record first; ask for the zone when the
name is ambiguous. Metrics and dashboard evidence must identify that same target.

For a global metrics query, validate the available label set or documented
endpoint scope before aggregating. When names repeat across zones, add a
confirmed zone or cluster-ID selector, or use a confirmed endpoint scope that
isolates the target. For a series that exposes `zone`, add an exact matcher using its observed label value before taking the maximum. Verify the labels on the metric you are querying. If you cannot establish that
scope, skip the global query and use the verified in-cluster path in Tier 3;
a non-zero value from a namesake cluster is not proof about this workload.

### Tier 1 — Observability MCP (if available)

Silently probe for an observability/metrics MCP server (for example via
`ToolSearch` for a CoreWeave metrics or Prometheus tool). If one is
connected, use it to query GPU utilization and pod/node status, then jump
to the **Proof-point summary** below. If none is present, say nothing and
fall through to Tier 2.

### Tier 2 — CoreWeave metrics HTTP API (if reachable)

CoreWeave exposes a Prometheus-compatible metrics API at
`https://observe.coreweave.com/api/v1/query` (Global host; Super-Regional
hosts such as `https://observe.us-east.coreweave.com` work with the same
paths). Authenticate with the customer's API access token as a bearer
token — the same secret embedded in their kubeconfig. The querying
principal needs the **Observability Viewer** IAM role.

Query GPU utilization for the workload's cluster over the last few minutes
using the DCGM utilization gauge `DCGM_FI_DEV_GPU_UTIL` (percent, 0–100 per
device). Exclude CoreWeave's idle-GPU verification namespace so idle-time
self-tests don't read as real activity:

```bash
# Use this name-only example ONLY after confirming it uniquely scopes the target.
# Otherwise add the confirmed zone/ID selector before querying.
curl -sG "https://observe.coreweave.com/api/v1/query" \
  -H "Authorization: Bearer ${CW_API_TOKEN:?set CW_API_TOKEN first}" \
  --data-urlencode 'query=max(DCGM_FI_DEV_GPU_UTIL{cluster="{{ CLUSTER_NAME }}", namespace!~"cw-hpc-verification"})' \
  | jq '.data.result[0].value[1] // "no data"'
```

- A returned value **> 0** proves at least one GPU on the cluster is doing
  work. Record it as the "GPU utilization non-zero" proof point.
- `"no data"`, an empty `result`, or a non-2xx response means this tier is
  unavailable or the token lacks the role — fall through to Tier 3. A
  `401`/`403` almost always means the token is missing the **Observability
  Viewer** role.
- A returned value of exactly **`0` on a workload that is demonstrably
  serving** is a real result, and it does **not** prove the GPU is idle. A
  small model answers a single request in milliseconds, between metric
  scrapes, so the gauge is very likely to read `0` at any given instant. Do
  not narrate past it. Do one of these instead:
  - **Sample under sustained load.** Drive several concurrent requests in a
    loop and re-query while they run. A non-zero reading then is the real
    proof point.
    ```bash
    for i in $(seq 20); do curl -sS -o /dev/null <endpoint> -X POST \
      -H 'Content-Type: application/json' -d '<payload>' & done; wait
    ```
  - **Or fall back honestly.** If sustained load is not appropriate, report
    the weaker proof set you *do* have — pod `Ready`, a GPU actually
    allocated on the node (`nvidia.com/gpu` in the pod's resource limits),
    and a real completion returned — and say plainly that GPU utilization
    was sampled at `0` and is **inconclusive** for a model this small. Never
    present a `0` reading as if it confirmed healthy GPU use.

For framebuffer (VRAM) evidence, the companion series is
`DCGM_FI_DEV_FB_USED`. See
[Query logs and metrics](https://docs.coreweave.com/observability/logs-metrics/introduction)
for the full path list and Super-Regional hosts.

### Tier 3 — kubectl against the kubeconfig you already have

If the metrics API isn't reachable, fall back to the cluster itself using
the kubeconfig the workflow already configured.

Confirming the context is not enough on its own: `KUBECONFIG` does not
persist between agent shell calls, so a check that passes in one call does
not bind the `kubectl` you run in the next — that one falls back to
`~/.kube/config`. Evidence gathered that way describes whichever cluster
happened to be active, which is worse than no evidence. So name the file on
every proof command, and re-assert the context in the same shell call:

```bash
set -euo pipefail
KCFG=<absolute-path-to-target-kubeconfig>
CTX=<verified-context-alias>
API_SERVER=<resolved-https-api-server-url>
TARGET_CHECK=<absolute-path-to-this-skill>/scripts/check-kubeconfig-target.sh
bash "$TARGET_CHECK" "$KCFG" "$CTX" "$API_SERVER"
```

On any target-check error, stop before querying the cluster or reporting health.
Set these four values and repeat the check in the same shell call as each proof
command below. Each command explicitly selects the verified file and alias.

**Pod is Running** (replace the selector/namespace with the workload's):

```bash
kubectl --kubeconfig "$KCFG" --context "$CTX" get pods {{ POD_SELECTOR }} -o wide
```

**Node is responding** — `Ready` and reachable. `kubectl top` depends on
`metrics-server`, which CoreWeave installs **only on clusters created
before 2025-07-07**, so treat a `top` failure as "metrics-server absent,"
not "node down," and fall back to `get nodes`:

```bash
kubectl --kubeconfig "$KCFG" --context "$CTX" get nodes -o wide   # every workload node should be Ready
kubectl --kubeconfig "$KCFG" --context "$CTX" top nodes 2>/dev/null || echo "metrics-server not installed on this cluster (expected on newer clusters) — relying on Ready status + DCGM"
```

**GPU utilization is non-zero** — DCGM metrics are scraped in-cluster by the
`dcgm-exporter` component (namespace `cw-exporters`). If Tier 2 already
answered this, reuse that value.

If the metrics API was unreachable — or **rejected the token** (a sign-in /
HTML page instead of JSON means the principal lacks the **Observability
Viewer** IAM role; tell the customer that fix explicitly) — do not stop:
measure inside the pod instead. This needs no metrics role at all, only
`kubectl exec` on the Running workload pod:

```bash
KCFG=/path/to/kubeconfig.yaml
kubectl --kubeconfig "$KCFG" --context "$CTX" exec -n <namespace> <pod> \
  -- nvidia-smi --query-gpu=utilization.gpu --format=csv,noheader,nounits
```

Label the number as an **in-pod `nvidia-smi` reading**, never as a metrics-API
value — it reads the GPU(s) the pod's container can see, straight from the
driver. Two properties make it a trustworthy fallback: a `0` here is a real
zero (unlike an empty metrics response, which proves nothing), and a non-zero
reading is direct proof the hardware is doing work. Confirmed working on
self-service CKS 2026-08-12. If the container image lacks `nvidia-smi`, mark
this proof point `?` and use the Grafana handoff below — do not guess.

<!-- TODO(SME): the `kubectl exec` nvidia-smi path above is CONFIRMED live
     (2026-08-12, self-service CKS, GPU pod). Still unconfirmed: whether
     dcgm-exporter's /metrics is scrapeable directly via
     `kubectl -n cw-exporters port-forward` and the exact service/port, which
     would give per-namespace attribution without the observe API. -->

### Proof-point summary

Render a compact local summary for the customer, filling `y`/`n`/`?` from
whichever tier answered each row:

| Proof point                              | Result |
|------------------------------------------|--------|
| Pod `Running`                            | y / n  |
| Node responding (`Ready`)                | y / n  |
| GPU utilization non-zero (last ~5 min)   | y / n / ? (couldn't measure) |

If every row is `y`, the workload is confirmed healthy and actively using
the hardware — report success. On any `n`, emit the likely cause and the
next step:

These remediation commands carry the same binding as the proof commands
above — a failed proof point is exactly when the kubeconfig is most likely
pointed at the wrong cluster, so set `KCFG` in the same shell call:

- **Pod not Running** → likely still scheduling or pulling image / OOM. Next,
  describe the pod and read its `Events`; for GPU pods stuck `Pending`,
  confirm node-pool quota:

  ```bash
  KCFG=/path/to/kubeconfig.yaml
  kubectl --kubeconfig "$KCFG" --context "$CTX" describe pod {{ POD_SELECTOR }}
  ```

- **Node not Ready** → likely still provisioning or a node problem. Next,
  describe the node and read its `Conditions`; node pools can take a few
  minutes to bring nodes up:

  ```bash
  KCFG=/path/to/kubeconfig.yaml
  kubectl --kubeconfig "$KCFG" --context "$CTX" describe node <name>
  ```

- **GPU utilization zero** → the pod is up but not exercising the GPU yet
  (model still loading, or no request has hit it). Next: send one request /
  wait a moment and re-query; a flat-zero for a running inference pod under
  load warrants a support ticket with the cluster and pod name.

### Tier 5 — Grafana handoff (optional, for a human)

For a visual, human-inspectable view, hand the customer a CoreWeave Managed
Grafana link. Grafana is at `https://cks-grafana.coreweave.com` (the
customer must be signed in to the Cloud Console and hold the **Observability
Viewer** IAM role; the link is also in the Console left sidebar). Useful
dashboards:

- **Pod Inspector** (per-pod CPU/mem/GPU): `https://cks-grafana.coreweave.com/d/G8-j827Mk/pod-inspector`
- **Cluster Resource Overview** (cluster-wide GPU/CPU/mem/network): `https://cks-grafana.coreweave.com/d/edy70efsd7qpsf/cluster-resource-overview`

Tell them to set the time range to **Last 15 minutes** and filter to the
cluster, zone, and namespace they just deployed to, using the dashboard's
confirmed filters. If the dashboard cannot distinguish same-name clusters,
report that limitation rather than treating it as zonal verification. This is a convenience handoff, not
a required step — the programmatic proof points above are the source of
truth for automated verification.

### If nothing above worked

If no tier could measure GPU activity (no MCP, metrics API unreachable, no
in-cluster metrics path), do **not** claim the GPU is idle — you couldn't
measure it. Report the proof points you *could* confirm (pod/node status),
mark GPU utilization `?`, and point the customer at the Grafana dashboards
above or [CoreWeave observability docs](https://docs.coreweave.com/observability/managed-grafana/access)
so they can confirm visually.
<!-- /snippet:verify-workload-health -->
