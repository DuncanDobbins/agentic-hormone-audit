# Workflow Diagram

```mermaid
flowchart LR
    A[Locked source PDF] --> B[Fresh PDF Reviewer A]
    A --> C[Fresh PDF Reviewer B when required]
    B --> D[Locked evidence candidates]
    C --> D
    D --> E[Authoritative scale verification when required]
    E --> F[Deterministic SPRITE and range math]
    D --> F
    F --> G[Independent fresh-context arbiter]
    G --> H[YES / NO / UNRESOLVED]
    H --> I[Versioned evidence packet]
```

Codex agents recover and adjudicate evidence. Deterministic code is the only arithmetic authority. The method is: Codex-orchestrated evidence extraction and adjudication with deterministic statistical verification.
