# AIObserve OpenTelemetry Kubernetes Lab

A self-contained, deliberately instrumented microservices workload for testing
AIObserve application observability in Kubernetes.

## What it generates

- Distributed traces across `gateway -> checkout -> inventory/payment/orders`
- HTTP server and client spans with W3C trace-context propagation
- Redis and PostgreSQL client spans
- Application counters, histograms, and observable gauges
- OTLP logs correlated with `trace_id` and `span_id`
- Process/runtime metrics from every Python service
- Controlled errors, timeouts, latency, database failures, and traffic bursts
- Kubernetes resource attributes for pod, namespace, and node

## Architecture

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

Every application service exports OTLP/HTTP directly to the AIObserve Collector.

## Prerequisites

- Docker
- kubectl
- A Kubernetes cluster such as kind
- AIObserve OpenTelemetry Collector reachable from the cluster

The default Collector endpoint is:

```text
http://aiobserve-otel-collector.observability.svc.cluster.local:4318
```

Change `OTEL_EXPORTER_OTLP_ENDPOINT` in
`deploy/kubernetes/00-config.yaml` if your service name or namespace differs.

## Build and deploy on kind

```bash
docker build -t aiobserve-otel-lab:0.1.0 .
kind load docker-image aiobserve-otel-lab:0.1.0 --name aiobserve-lab
kubectl apply -k deploy/kubernetes
kubectl -n aiobserve-demo rollout status deployment/gateway --timeout=180s
kubectl -n aiobserve-demo get pods
```

For a registry-backed cluster, build and push the image, then replace
`aiobserve-otel-lab:0.1.0` in `deploy/kubernetes/10-apps.yaml`.

## Access the API

```bash
kubectl -n aiobserve-demo port-forward service/gateway 8080:8080
```

In another terminal:

```bash
curl http://localhost:8080/
curl http://localhost:8080/api/products
curl -X POST 'http://localhost:8080/api/orders?scenario=normal'
```

The in-cluster load generator starts producing mixed traffic automatically.

## Fault scenarios

Run any scenario through the gateway:

```bash
curl -X POST 'http://localhost:8080/api/orders?scenario=slow'
curl -X POST 'http://localhost:8080/api/orders?scenario=payment_error'
curl -X POST 'http://localhost:8080/api/orders?scenario=inventory_error'
curl -X POST 'http://localhost:8080/api/orders?scenario=db_error'
curl -X POST 'http://localhost:8080/api/orders?scenario=timeout'
curl -X POST 'http://localhost:8080/api/orders?scenario=random'
```

| Scenario | Expected signal |
| --- | --- |
| `normal` | Successful end-to-end trace and order metrics |
| `slow` | High latency in payment and inventory spans |
| `payment_error` | HTTP 503, error span, correlated error log |
| `inventory_error` | HTTP 409 and failed inventory dependency |
| `db_error` | PostgreSQL error and failed orders span |
| `timeout` | Client timeout/cancellation path |
| `random` | Weighted mixture used by the load generator |

## Generate a short traffic burst

```bash
kubectl -n aiobserve-demo create job --from=cronjob/traffic-burst traffic-burst-manual
kubectl -n aiobserve-demo logs -f job/traffic-burst-manual
```

## Useful checks

```bash
kubectl -n observability get service aiobserve-otel-collector
kubectl -n aiobserve-demo get pods
kubectl -n aiobserve-demo logs deployment/gateway --tail=50
kubectl -n aiobserve-demo logs deployment/load-generator --tail=50
kubectl -n observability logs deployment/aiobserve-otel-collector --tail=100
```

If the applications report OTLP export errors, confirm that the Collector has
an OTLP HTTP receiver bound to `0.0.0.0:4318` and that trace, metric, and log
pipelines all include the `otlp` receiver.

## AIObserve validation checklist

1. Six named services appear: five application roles plus `load-generator`.
2. The service map shows the complete dependency graph.
3. A `POST /api/orders` trace contains HTTP, Redis, and PostgreSQL spans.
4. Error scenarios mark the correct service and span as failed.
5. Logs can be filtered by the trace ID shown on a trace.
6. HTTP request rate, duration, and error metrics are visible.
7. Custom `demo.*` metrics are visible and tagged by scenario.
8. Kubernetes pod, namespace, and node attributes are attached.
9. Runtime CPU, memory, GC, and thread metrics arrive.
10. Restarting or scaling a deployment produces topology changes.

## Cleanup

```bash
kubectl delete namespace aiobserve-demo
```

