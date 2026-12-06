# ADR 0005: Fleet language policy for host services

- **Status:** Proposed — decision recorded, existing services are not migrated
- **Date:** 2026-12-06
- **Decision owners:** Steffen Uhlig
- **Related:** [ADR 0003](0003-keypad-pin-entry.md), [ADR 0004](0004-shop-bridge-topic-scope.md)

## 1. Context

The fleet runs a growing set of host services: `shop-alarm`, the keypad reader, the GPIO sensor bridge, the health and watchdog helpers, and small MQTT glue. Each language choice has so far been recorded inside the feature ADR or the repository README that introduced the service. That puts a fleet-wide rule in a feature document: ADR 0003 had to restate the policy to justify Go for the keypad reader, and the next service would have to restate it again.

The choices themselves are not new. The fleet already uses Go for the services with real logic, shell for small glue, and Ansible roles for deployment. This ADR gives the rule one home so feature ADRs can refer to it.

## 2. Decision

- **Go** for non-trivial host services.
- **Rust** for complex or critical systems, where the extra build and review cost is justified.
- **Shell** for everything under roughly 100 lines.

"Non-trivial" means the service needs more than argument parsing, a few commands and a loop. Binary protocol parsing, concurrent I/O, persistent state, retries, structured logging or a test suite all make a service non-trivial. "Roughly 100 lines" is a judgement call, not a hard gate: a shell script that grows past it, or needs structured error handling, should move to Go.

The rule is about the language of a service, not about Ansible modules, one-off operator scripts, or tools that already work in another language. A new service follows the rule unless its ADR records why not.

## 3. Why these three

- Go is the default for host services. The standard library covers HTTP, TLS, JSON, signals and time; static binaries cross-compile to the ARM Pis without a runtime; the language is small enough to review quickly. It is not the best fit for every problem, which is what the Rust exception is for.
- Rust is for complex or critical systems where Go's runtime, garbage collector or error handling is the wrong trade-off: hard real-time paths, tight memory budgets, or code where a whole class of bugs must be excluded by the type system. It costs more to build and review, so it needs a reason beyond preference.
- Shell is for glue: a handful of commands, a loop, a check. It is already on every host and needs no build. It stops being the right tool when the script needs parsing, state or tests.

## 4. Consequences

### Positive

- A reviewer can predict the language of a new service before reading its ADR.
- Feature ADRs stay about the feature; the language rule lives here.
- Go's static binaries keep deployment simple on the Pis: no interpreter, no shared runtime, one artifact per architecture.
- The Rust exception stays available for the cases that need it without making Rust the default.

### Negative

- A single rule will occasionally be the wrong fit; the ADR exception exists so that is a recorded decision, not a silent drift.
- Go is not the best choice for every small script, and the 100-line boundary is fuzzy.
- Existing services are not migrated. A service that predates this ADR stays in its current language unless there is a reason to rewrite it.

### Risks

- The rule is applied mechanically, for example by line count, instead of by the actual complexity of the service.
- A service that starts as a shell script grows into a host service without anyone revisiting the language.
- Rust's build cost is underestimated for a small service that does not need it.

## 5. Scope

This ADR applies to new host services. It does not require migrating working services, and it does not cover firmware, Ansible modules, Home Assistant packages or one-off operator scripts. A service that changes language keeps its feature ADR as the record of why.

## 6. References

- [ADR 0003: Keypad PIN entry for the workshop alarm](0003-keypad-pin-entry.md)
