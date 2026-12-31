"""Synthetic complex resume for the gateway and download integration tests."""
PAIRS = [
    ("Engineered a high-throughput booking engine sustaining 5,000+ TPS under peak concurrent load, "
     "utilizing Redis Distributed Locks and atomic Lua scripts to prevent inventory oversubscription.",
     "Built a high-throughput booking engine that sustained 5,000+ TPS at peak concurrency. "
     "Used Redis distributed locks and atomic Lua scripts to prevent overselling tickets."),
    ("Engineered distributed job allocation queues and rate-limiting workflows, optimizing LLM token "
     "consumption and cutting document turnaround latency by 40%.",
     "Reduced document turnaround latency 40% by building distributed job assignment queues "
     "and rate-limiting workflows, optimizing LLM token consumption."),
    ("Instrumented distributed metrics pipeline via Micrometer, Prometheus, and Grafana, monitoring "
     "lock contention times, p99 latency spikes, and system health in real time.",
     "Instrumented a distributed metrics pipeline using Grafana, Micrometer and Prometheus. "
     "Monitored system health, p99 latency spikes and lock contention times in real time."),
    ("Implemented a Write-Through Caching layer in Redis, serving real-time notification feeds "
     "at <5ms latency and mitigating 80% of repetitive read loads from MongoDB.",
     "Built a write-through caching layer in Redis. Served real-time notification feeds at "
     "under 5 ms latency and mitigated 80% of repetitive read loads from MongoDB."),
]
COMPLEX_SUMMARY = ("Backend Developer with hands-on experience in Java, Spring Boot, PostgreSQL and Redis. "
           "Cut document turnaround latency by 40%. Monitored system health, p99 latency spikes "
           "and lock contention times in real time. Implemented a write-through caching layer in Redis.")
COMPLEX_JOB = """Java Backend Developer
Required: Java, Spring Boot, Redis, REST APIs, PostgreSQL.
Responsibilities: Build distributed booking services and monitor p99 latency.
Preferred: Kafka and AWS."""
COMPLEX_RESUME = f"""Example Candidate
candidate@example.org | https://github.com/example
Summary
Backend Developer.
Skills
Languages: Python, Java
Frameworks: Spring Boot
Data: PostgreSQL, Redis, Apache Kafka
Experience
Backend Developer | Example Labs | Jan 2024 - Dec 2025
- {PAIRS[2][0]}
- Assisted with testing Java services.
Projects
Career Catalyst | Python
- {PAIRS[1][0]}
FlashTix Ticket Booking | Java, Spring Boot, Redis, PostgreSQL
- {PAIRS[0][0]}
StreamFlow | Java, Apache Kafka, Redis
- {PAIRS[3][0]}
- Responsible for building REST APIs, reducing latency by 15%.
Education
Bachelor of Technology | Example College, Bengaluru, India | 2025"""
COMPLEX_MIXED = {"summary": COMPLEX_SUMMARY + " Certified AWS architect.",
         "edits": [{"id": i, "text": PAIRS[j][1]} for i, j in [(0, 2), (2, 1), (3, 0), (4, 3)]] + [
             {"id": 1, "text": "Led testing of Java 17 services."},
             {"id": 5, "text": "Built REST APIs, reducing latency by 70%"}]}
