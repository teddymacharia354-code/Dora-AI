# Database deletion impact with embedded Relate

A standalone synthetic example for the Dora Infrastructure Intelligence submission. It shows how connected evidence distinguishes directly affected services, indirect impact, and inferred dependencies. It requires Python and the Relate wheel. It uses no cloud credentials, no Dora deployment, and no external model.

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python demo.py
.venv/bin/python demo.py --read-only
```

Run the report-format test with `python -m unittest discover -p test_demo.py`. This test uses a stubbed connection.

The first run creates the local `demo-graph` directory. The second opens the same directory read-only and reports the persisted dependency paths. Expected results include the directly affected Order service, the two-hop Storefront dependency, and the inferred Fulfilment worker dependency. The report identifies the proposed delete and leaves its decision with a human. The example does not execute infrastructure changes.

```mermaid
flowchart LR
    Storefront -->|confirmed| Service[Order service]
    Service -->|confirmed| Database[Orders database]
    Worker[Fulfilment worker] -. inferred .-> Database
```

This directory contains an independent example of the DII approach. It does not include private Dora application code or data. The production integration reuses Dora's existing authentication, provider connections, plan reviews, and human approval system. The demo itself was prepared with AI coding assistance and should be reviewed and tested before publication.
