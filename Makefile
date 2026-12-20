IMAGE ?= aiobserve-otel-lab:0.1.0
KIND_CLUSTER ?= aiobserve-lab
NAMESPACE ?= aiobserve-demo

.PHONY: build kind-load deploy status port-forward burst logs validate cleanup

build:
	docker build -t $(IMAGE) .

kind-load:
	kind load docker-image $(IMAGE) --name $(KIND_CLUSTER)

deploy:
	kubectl apply -k deploy/kubernetes

status:
	kubectl -n $(NAMESPACE) get pods,services

port-forward:
	kubectl -n $(NAMESPACE) port-forward service/gateway 8080:8080

burst:
	kubectl -n $(NAMESPACE) delete job traffic-burst-manual --ignore-not-found
	kubectl -n $(NAMESPACE) create job --from=cronjob/traffic-burst traffic-burst-manual
	kubectl -n $(NAMESPACE) logs -f job/traffic-burst-manual

logs:
	kubectl -n $(NAMESPACE) logs deployment/gateway --tail=100

validate:
	python3 -m compileall -q app
	kubectl kustomize deploy/kubernetes >/dev/null

cleanup:
	kubectl delete namespace $(NAMESPACE)

