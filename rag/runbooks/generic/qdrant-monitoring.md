# Qdrant: мониторинг и телеметрия

_Источник: https://qdrant.tech/documentation/ops-monitoring/ — официальная документация проекта (лицензия документации не подтверждена; код Qdrant — Apache-2.0). Текст оригинала на английском._

## Monitoring & Telemetry

These pages cover how to observe and measure a running Qdrant deployment using its built-in metrics endpoints and external monitoring tools.

## Monitoring & Telemetry

[Monitoring & Telemetry](https://qdrant.tech/documentation/ops-monitoring/monitoring/index.md) describes the Prometheus/OpenMetrics-compatible `/metrics` endpoint, the available metrics, and how to connect Qdrant to a Prometheus and Grafana monitoring stack.

## Memory Usage

[Memory Usage](https://qdrant.tech/documentation/ops-monitoring/memory-usage/index.md) explains how to inspect a collection's disk space, RAM, and OS page cache usage across the cluster, broken down by component. Use it to plan capacity and diagnose memory pressure.

## Slow Request Log

[Slow Request Log](https://qdrant.tech/documentation/ops-monitoring/slow-request-log/index.md) describes Qdrant's built-in in-memory log of the slowest unique requests since startup. Use it to identify which queries are responsible for high latency.

For a step-by-step Managed Cloud setup, see [Scrape Metrics with Prometheus and Grafana](https://qdrant.tech/documentation/cloud/cluster-monitoring-prometheus/index.md).

## Monitoring with Grafana and Prometheus

[Monitoring with Grafana and Prometheus](https://qdrant.tech/documentation/ops-monitoring/hybrid-cloud-prometheus/index.md) is a step-by-step tutorial for setting up Prometheus and Grafana monitoring for Qdrant running in a Hybrid Cloud or Private Cloud environment.

## Monitoring with Datadog

[Monitoring with Datadog](https://qdrant.tech/documentation/ops-monitoring/hybrid-cloud-datadog/index.md) is a step-by-step tutorial for setting up Datadog to monitor Qdrant running in a Hybrid Cloud or Private Cloud environment.
