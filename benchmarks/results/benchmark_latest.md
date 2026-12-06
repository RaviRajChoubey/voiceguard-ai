# VoiceGuard AI — Empirical Benchmark Report

- **Timestamp (UTC)**: 2026-12-05T18:52:37.523666+00:00
- **OS / Platform**: Windows-11-10.0.26300-SP0
- **Python**: 3.14.5
- **Logical CPUs**: 12
- **System RAM**: 15.68 GB
- **Assumptions**: Synthetic benchmark generated via data/synthetic/generator.py (seed=42), fallback deterministic+semantic mode.

| Mode | Calls | Workers | Total Time (s) | Throughput (calls/s) | Projected 24h Capacity | p50 (ms) | p95 (ms) | p99 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| engine_single_process | 1,000 | 1 | 0.4246 | 2,355.37 | 203,503,558 | 0.3629 | 0.6569 | 0.9875 |
| engine_single_process | 10,000 | 1 | 4.1995 | 2,381.24 | 205,738,989 | 0.3619 | 0.6407 | 1.7206 |
| engine_single_process | 100,000 | 1 | 66.1745 | 1,511.16 | 130,563,926 | 0.5443 | 1.2154 | 2.3096 |
| end_to_end_sqlite_wal_transactional | 1,000 | 1 | 20.1684 | 49.58 | 4,283,930 | 14.9339 | 43.5674 | 68.9781 |
