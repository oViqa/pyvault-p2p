---
name: performance-benchmark
description: Use after buffer, disk or relay changes to measure peak RSS, time and throughput of real PyVault processes.
---
1. Generate fixtures incrementally (bounded os.urandom calls) under benchmarks/fixtures/ (gitignored), after checking free disk space.
2. Launch the service, the sender and the receiver as separate processes, and sample each process's RSS with an external psutil monitor (10 ms). Record ru_maxrss / peak_wset when available.
3. Report the OS, CPU, Python and dependency versions, commit, transport, bytes, elapsed time, MiB/s and peak RSS in bytes and MiB. Never subtract the baseline.
4. Pass: peak < 50 000 000 B for each headless peer, and no growth with file size.
