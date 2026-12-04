# Level 2: inside a service (design)

Level 2 is C4's **Component** diagram for one service. Level 1 is C4's Container diagram.

- **The service's boundary** frames its components.
- **Outside the boundary**, from level 1: who calls the service (left) and what it uses (right).
- **Each level 1 arrow lands on the component whose code carries it.** A gateway route lands on the component that serves its path; an env var lands on the component that reads it.

Decisions are taken one at a time and recorded here before any code.

## Decisions

### 1. A component is a feature (decided 2026-12-04)

A component is **one job with one way in**: a FastAPI router or a Django app, named after the domain (`orders`, `payments`).

- **Endpoints belong to their component.** They're a list on its card and in its panel, not boxes of their own.
- **Not an aggregate.** A component holds zero, one or several aggregates. Aggregates, ports, adapters and layers (api, domain, infra) are level 3.
- **Rejected: layer components** (`api/`, `domain/`, `infra/`). Every feature would be spread across 3 boxes, level 3 would repeat level 2, and it fights Django's structure (apps are features).

## Open questions

2. How to recognise a component in code Common Ground didn't generate.
3. Where endpoints, callers and uses land, exactly.
4. How drilling in and out works.
5. What you can edit at level 2.
6. Where level 2 stops and level 3 starts.
