# RB-002: Anycast Failover (< 30 s) and Atlas PSC / FCM / Cloud Monitoring Degraded Modes

- **Owner**: Site Reliability & Network Engineering
- **Severity**: P1 (Regional Edge / Auxiliary Plane Degradation)
- **Components**: `COMP-003`, `COMP-006`, `COMP-008`, `COMP-012`
- **Requirements**: `REQ-004`, `REQ-006`, `REQ-012`, `REQ-013`, `REQ-014`

## Scope & Graceful Degradation Matrix

| Sub-System | Failure Mode | Automatic Fallback Behavior | Core Trading Impact |
|---|---|---|---|
| **AWS Global Accelerator** | `us-east-1` NLB/Envoy unhealthy | Health probes (`10 s` interval x `2` thresholds = `20 s < 30 s` RTO) shift Anycast traffic to `us-west-2` failover (`10.27.0.0/16`) | Zero client DNS re-resolution required |
| **MongoDB Atlas (PSC)** | `10.16.200.0/24` PSC unreachable | Desktop enters degraded local-workspace mode; zero public-internet fallback allowed | Order routing and Spanner ledger stay online |
| **FCM Push Wakeups** | Push delivery delayed/unavailable | Mobile reconnects via `mobile-delta-gw` and replays `(last_seen_seq, head]` via `ResumeFromSeq` | `0` missed fills (`RPO = 0`) |
| **Private Prometheus** | `system-auth` Prometheus pod down | GCP Cloud Monitoring fallback policies (`order_api_5xx_fallback`, `prometheus_pod_down_fallback`) alert SRE | Alerting continuity preserved |

## Failover & Degraded Mode Topology

```mermaid
flowchart TD
  GA["AWS Global Accelerator Anycast Edge"]
  E1["us-east-1 NLB/Envoy (Primary)"]
  E2["us-west-2 NLB/Envoy (Failover < 30s)"]
  PSC["Atlas PSC 10.16.200.0/24 Degraded Mode"]
  FCM["Mobile ResumeFromSeq Fallback (RPO = 0)"]
  MON["GCP Cloud Monitoring Fallback Alerts"]

  GA --> |"10s Probe x 2 Fail"| E2
  GA --> |"Healthy Primary"| E1
  PSC --> |"Pause Presets Only, Spanner Stays Online"| E1
  FCM --> |"Replay (last_seen_seq, head)"| E1
  MON --> |"Prometheus Down Alert Continuity"| E1
```

## Triage & Verification Commands (Multi-Line + Single-Line Twins)

- **Verify Global Accelerator Endpoint Health (Multi-Line)**:
```bash
aws globalaccelerator list-endpoint-groups \
  --listener-arn arn:aws:globalaccelerator::123456789012:accelerator/example-id/listener/example-listener \
  --query "EndpointGroups[*].EndpointDescriptions[*].[EndpointId,HealthState]"
```

- **Verify Global Accelerator Endpoint Health (Single-Line)**:
```bash
aws globalaccelerator list-endpoint-groups --listener-arn arn:aws:globalaccelerator::123456789012:accelerator/example-id/listener/example-listener --query "EndpointGroups[*].EndpointDescriptions[*].[EndpointId,HealthState]"
```

- **Verify Atlas PSC Forwarding Rule & Firewall (Multi-Line)**:
```bash
gcloud compute forwarding-rules list \
  --filter="name~'atlas-psc'" \
  --format="table(name,region,IPAddress,target)"
```

- **Verify Atlas PSC Forwarding Rule & Firewall (Single-Line)**:
```bash
gcloud compute forwarding-rules list --filter="name~'atlas-psc'" --format="table(name,region,IPAddress,target)"
```

- **Verify Cloud Monitoring Fallback Policies & Local Tests (Multi-Line)**:
```bash
python -X utf8 -m unittest -v \
  tests/test_cidr_bgp.py \
  tests/test_atlas_psc.py \
  tests/test_prometheus_alerts.py
```

- **Verify Cloud Monitoring Fallback Policies & Local Tests (Single-Line)**:
```bash
python -X utf8 -m unittest -v tests/test_cidr_bgp.py tests/test_atlas_psc.py tests/test_prometheus_alerts.py
```

## Recovery Rules

- Never open `0.0.0.0/0` or `mongodbatlas_project_ip_access_list` during PSC outages; trading continues with Cloud Spanner authoritative while Atlas workspace saves pause gracefully.
- Confirm both `us-east-1` and `us-west-2` endpoint groups return `HEALTHY` before closing edge failover incidents.
