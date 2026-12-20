<p align="center">
  <img src="assets/banner.jpg" alt="AIObserve OTEL Lab" width="100%">
</p>

<h1 align="center">AIObserve OpenTelemetry Kubernetes Lab</h1>

<p align="center">
  Generate. Observe. Debug.
</p>

# AIObserve OpenTelemetry Kubernetes Lab

![AIObserve OTEL Lab](assets/banner.jpg)

![Python](https://img.shields.io/badge/Python-Services-3776AB?logo=python&logoColor=white) ![OpenTelemetry](https://img.shields.io/badge/OpenTelemetry-OTLP-425CC7?logo=opentelemetry) ![Kubernetes](https://img.shields.io/badge/Kubernetes-kind-326CE5?logo=kubernetes&logoColor=white) ![Docker](https://img.shields.io/badge/Docker-Containerized-2496ED?logo=docker&logoColor=white) ![Release](https://img.shields.io/badge/Release-v0.1.0-0D9488)

A self-contained, instrumented microservices workload for testing **AIObserve application observability** in Kubernetes.

The lab simulates an order-processing system, continuously generates realistic application traffic, and supports controlled failures so you can explore distributed traces, metrics, correlated logs, and service maps without affecting production workloads.

## Contents

- [What it generates](#what-it-generates)
- [Architecture](#architecture)
- [Prerequisites](#prerequisites)
- [Quick start](#quick-start)
- [Fault scenarios](#fault-scenarios)
- [Traffic burst](#traffic-burst)
- [Validate in AIObserve](#validate-in-aiobserve)
- [Troubleshooting](#troubleshooting)
- [Cleanup](#cleanup)

## What it generates

| Signal | Telemetry |
| --- | --- |
| **Traces** | Distributed gateway, checkout, inventory, payment and orders traces; HTTP server/client spans; W3C trace-context propagation; Redis and PostgreSQL client spans |
| **Metrics** | Application counters, histograms, observable gauges, and custom `demo.*` metrics tagged by scenario |
| **Logs** | OTLP logs correlated with `trace_id` and `span_id` |
| **Runtime** | Process/runtime metrics from every Python service, including CPU, memory, GC and threads |
| **Infrastructure** | Kubernetes pod, namespace and node resource attributes |
| **Faults and load** | Normal requests, controlled latency, payment/inventory/database failures, timeouts, mixed traffic and bursts |

## Architecture

### Application dependencies

```mermaid
flowchart TD
    L[load-generator] --> G[gateway]
    G --> C[checkout]
    G --> I[inventory]
    C --> I
    C --> P[payment]
    C --> O[orders]
    I --> R[(Redis)]
    O --> D[(PostgreSQL)]
```

| Component | Purpose |
| --- | --- |
| `gateway` | Entry point for product and order requests |
| `checkout` | Coordinates order processing |
| `inventory` | Handles inventory operations and Redis access |
| `payment` | Simulates payment processing and payment failures |
| `orders` | Handles order persistence using PostgreSQL |
| `load-generator` | Automatically generates mixed traffic |
| Redis / PostgreSQL | Data-store dependencies that provide additional client spans |

### Telemetry flow

```mermaid
flowchart LR
    subgraph LAB[aiobserve-demo namespace]
        A[Instrumented Python services]
    end
    subgraph OBS[observability namespace]
        C[aiobserve-otel-collector]
    end
    A -->|OTLP HTTP - port 4318| C
    C -->|Traces, metrics and logs| B[AIObserve ingestion]
    B --> UI[Service maps, traces, metrics and logs]
```

All application services export OTLP/HTTP directly to the AIObserve Collector. The Collector collects and forwards telemetry to the AIObserve backend. Application traffic and telemetry traffic are separate flows.

## Prerequisites

- Docker (Docker Desktop or Colima on macOS).
- `kubectl` with Kustomize support.
- A Kubernetes cluster, such as [kind](https://kind.sigs.k8s.io/), with sufficient resources.
- A running AIObserve instance and an OpenTelemetry Collector reachable from the cluster.
- A valid AIObserve ingestion credential for a test tenant, configured securely in the Collector.

For local kind, install kind separately. Run all commands from the root of the project.

## Quick start

### Step 1 — Prepare a Kubernetes cluster

If you already have a dedicated lab cluster, skip creation.

For macOS with Colima (optional):

```bash
colima start
docker context use colima
docker info
```

Create a dedicated kind cluster if one does not already exist:

```bash
kind get clusters
kind create cluster --name aiobserve-lab
```

Use a dedicated kubeconfig so you do not accidentally deploy to a production cluster:

```bash
kind get kubeconfig --name aiobserve-lab > aiobserve-lab.kubeconfig
chmod 600 aiobserve-lab.kubeconfig
export KUBECONFIG="$PWD/aiobserve-lab.kubeconfig"

kubectl config current-context
kubectl get nodes
```

**Expected:** context is `kind-aiobserve-lab` and nodes are `Ready`. For an existing non-kind cluster, explicitly select and verify your lab kubeconfig instead. Set the same `KUBECONFIG` in any new terminal used for Kubernetes commands.

### Step 2 — Verify the AIObserve Collector

The default OTLP endpoint is:

```text
http://aiobserve-otel-collector.observability.svc.cluster.local:4318
```

Check that the service exists and has ready endpoints:

```bash
kubectl -n observability get service aiobserve-otel-collector
kubectl -n observability get endpointslices \
  -l kubernetes.io/service-name=aiobserve-otel-collector
```

**Expected:** the Collector service exposes port `4318` and has usable endpoints. If missing, install/configure the AIObserve Collector separately before continuing.

If you use a different service name, namespace or endpoint, update `OTEL_EXPORTER_OTLP_ENDPOINT` in:

```text
deploy/kubernetes/00-config.yaml
```

The Collector itself needs an OTLP HTTP receiver bound to `0.0.0.0:4318` and trace, metric and log pipelines containing the `otlp` receiver and an AIObserve exporter. For a local Colima/kind lab, the previously used Collector exporter base URL was `http://host.lima.internal:3000/api/otel`. For a remote AIObserve installation, use your reachable AIObserve application's HTTPS URL followed by `/api/otel`, not the InsForge dashboard URL. Confirm the exact backend ingestion routes and authentication configuration for your version.

Keep real ingestion credentials in a Kubernetes Secret or another approved secret store, never in committed YAML.

### Step 3 — Build the Docker image

```bash
docker build -t aiobserve-otel-lab:0.1.0 .
```

**Expected:** successful image build. Verify the image:

```bash
docker image inspect aiobserve-otel-lab:0.1.0 --format '{{.Id}}'
```

### Step 4 — Make the image available to Kubernetes

**Option A: local kind cluster (recommended for development)**

```bash
kind load docker-image aiobserve-otel-lab:0.1.0 --name aiobserve-lab
```

Confirm that the manifest references the exact same image tag and uses an image pull policy compatible with locally loaded images, such as `IfNotPresent`.

**Option B: registry-backed cluster (EKS or another Kubernetes environment)**

```bash
export IMAGE="YOUR_REGISTRY/YOUR_NAMESPACE/aiobserve-otel-lab:0.1.0"
docker tag aiobserve-otel-lab:0.1.0 "$IMAGE"
docker push "$IMAGE"
```

Replace the image references `aiobserve-otel-lab:0.1.0` in `deploy/kubernetes/10-apps.yaml` with the pushed image. Check all rendered manifests, including the traffic-burst workload, for remaining old image references. Ensure your cluster has the required registry pull credentials.

### Step 5 — Deploy the lab

```bash
kubectl apply -k deploy/kubernetes
kubectl -n aiobserve-demo rollout status deployment/gateway --timeout=180s
kubectl -n aiobserve-demo get pods
kubectl -n aiobserve-demo get deployments,svc,cronjobs
```

**Expected:** gateway rollout succeeds, application and dependency pods become ready, and the load generator starts sending traffic automatically.

For an existing deployment, review the manifests and ensure the namespace is dedicated to this lab before applying changes.

### Step 6 — Access the gateway

Keep this command running:

```bash
kubectl -n aiobserve-demo port-forward service/gateway 8080:8080
```

Open another terminal:

```bash
curl -i http://localhost:8080/
curl -i http://localhost:8080/api/products
curl -i -X POST 'http://localhost:8080/api/orders?scenario=normal'
```

**Expected:** the gateway is reachable and the normal order request succeeds. The background load generator also sends mixed traffic, so you should see continuous activity in AIObserve after export and processing.

## Fault scenarios

Use these requests to reproduce observable application problems on demand. Keep the port-forward running.

```bash
curl -i -X POST 'http://localhost:8080/api/orders?scenario=normal'
curl -i -X POST 'http://localhost:8080/api/orders?scenario=slow'
curl -i -X POST 'http://localhost:8080/api/orders?scenario=payment_error'
curl -i -X POST 'http://localhost:8080/api/orders?scenario=inventory_error'
curl -i -X POST 'http://localhost:8080/api/orders?scenario=db_error'
curl -i --max-time 30 -X POST 'http://localhost:8080/api/orders?scenario=timeout'
curl -i -X POST 'http://localhost:8080/api/orders?scenario=random'
```

| Scenario | Expected signal |
| --- | --- |
| `normal` | Successful end-to-end trace and order metrics |
| `slow` | High latency in payment and inventory spans |
| `payment_error` | HTTP 503, error span and correlated error log |
| `inventory_error` | HTTP 409 and failed inventory dependency |
| `db_error` | PostgreSQL error and failed orders span |
| `timeout` | Client timeout/cancellation path |
| `random` | Weighted mixture used by the load generator |

> A deliberately generated 409/503 or timeout is an expected result for the corresponding failure scenario. The curl time limit is a client-side safety bound for manual timeout testing.

## Traffic burst

The in-cluster load generator runs automatically. To trigger an additional short burst, create a one-off job from the existing CronJob:

```bash
kubectl -n aiobserve-demo create job --from=cronjob/traffic-burst traffic-burst-manual
kubectl -n aiobserve-demo logs -f job/traffic-burst-manual
```

If the job already exists, use a new unique job name or remove the old completed job before creating another. Monitor resource usage in the isolated lab during the burst.

## Validate in AIObserve

Open AIObserve, select the lab tenant and a recent time range. Confirm each of the following:

- [ ] Six named services appear: five application roles and `load-generator`.
- [ ] The service map shows the dependency graph.
- [ ] A normal `POST /api/orders` trace contains HTTP, Redis and PostgreSQL spans.
- [ ] Fault scenarios mark the correct services and spans as failed.
- [ ] Logs can be filtered by the trace ID shown on a trace.
- [ ] HTTP request rate, duration and error metrics are visible.
- [ ] Custom `demo.*` metrics are visible and tagged by scenario.
- [ ] Kubernetes pod, namespace and node attributes are attached.
- [ ] Runtime CPU, memory, GC and thread metrics arrive.
- [ ] Restarting or scaling a deployment produces topology changes, where observable.

**Suggested demo workflow:** inspect a normal order, trigger `payment_error`, inspect the failing span, correlate its trace ID with logs, then trigger `slow` and compare latency. Allow time for batch export, ingestion and service-map processing.

A successful API response does not by itself prove that all telemetry arrived. Validate traces, metrics and logs independently.

## Troubleshooting

### Useful commands

```bash
kubectl -n observability get service aiobserve-otel-collector
kubectl -n aiobserve-demo get pods
kubectl -n aiobserve-demo get events --sort-by=.lastTimestamp
kubectl -n aiobserve-demo logs deployment/gateway --tail=50
kubectl -n aiobserve-demo logs deployment/load-generator --tail=50
kubectl -n observability logs deployment/aiobserve-otel-collector --tail=100
```

If the Collector uses a different deployment name or workload type, inspect its pods and read the appropriate pod logs.

| Symptom | What to check |
| --- | --- |
| `ImagePullBackOff` | Image tag, local kind import, pull policy or registry access |
| `CrashLoopBackOff` | Pod events, container logs, missing configuration, datastore readiness and resource limits |
| Gateway unreachable | Gateway rollout, service endpoints and local port-forward |
| OTLP connection refused | Collector service, endpoints, port 4318, receiver bind address and network policies |
| OTLP 401/403 | AIObserve ingestion credentials and tenant authorization |
| OTLP 503 | AIObserve availability and server-side ingestion authentication; investigate backend permission errors without exposing privileged keys |
| No traces, logs or metrics | OTLP receiver, signal-specific pipelines and exporter configuration |
| Missing service-map dependencies | Service names, W3C context propagation, successful downstream traces, time range and processing delay |

## Cleanup

Stop the port-forward with `Ctrl+C`. Check that the Kubernetes context targets your lab and remove the resources defined in its manifests:

```bash
kubectl config current-context
kubectl delete -k deploy/kubernetes
```

If you explicitly want to remove the entire **dedicated** demo namespace, including manually created jobs, use the following only after confirming it holds no other workloads or data you need:

```bash
kubectl delete namespace aiobserve-demo
```

Keep the shared Collector and the AIObserve backend running. To remove the full local kind cluster, use `kind delete cluster --name aiobserve-lab` only when the cluster is no longer required.

## Repository layout

Key deployment files and the suggested documentation location:

```text
aiobserve-otel-lab/
├── assets/
│    └── banner.jpg
├── README.md
├── Dockerfile
├── deploy/
│   └── kubernetes/
│       ├── 00-config.yaml        # OTLP endpoint and app configuration
│       ├── 10-apps.yaml          # Application image references
│       └── ...                   # Other deployment resources
└── docs/                        # Optional: architecture presentation
```

The diagram lists key paths only; existing Python source files and other manifests remain part of the repository.

### Publishing safely

Exclude actual credentials, `.env` files, kubeconfigs, API keys, database dumps, private endpoints and tenant identifiers from the repository **and** its history. Choose a license before publishing the source for public reuse.

## Use cases and roadmap

Use this lab for AIObserve demos, SRE training, OpenTelemetry integration tests, incident simulation and troubleshooting. It is intended as a functional lab, not a production workload or performance benchmark.

Potential future work: automated signal-ingestion smoke tests, CI validation of the Kubernetes manifests and configurable traffic profiles.

## Resources

- [OpenTelemetry](https://opentelemetry.io/)
- [OpenTelemetry Collector](https://opentelemetry.io/docs/collector/)
- [Kubernetes](https://kubernetes.io/)
- [kind](https://kind.sigs.k8s.io/)
- [Kustomize](https://kustomize.io/)
