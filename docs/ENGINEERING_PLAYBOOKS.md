# PolyDev engineering playbooks

## Shared rules across all languages

- First understand business behavior, execution environment, data model, boundaries, and tests.
- Prefer incremental compatible changes. Explain any breaking API or schema changes.
- Keep authN/authZ server-side and enforce tenant boundaries at data-access layers.
- Use parameterized queries and schema migrations with reversible/roll-forward guidance.
- Instrument errors and high-value paths with structured, non-sensitive logs, metrics and tracing.
- Define API errors, timeouts, retries, cancellation, idempotency and rate limits deliberately.
- Audit dependencies, secrets, CORS, CSRF, XSS, SSRF, injection, supply chain, and sensitive data exposure as appropriate.
- Include positive, negative, boundary, regression, and concurrency tests when relevant.
- Never report an action was verified if a check was skipped or unexecuted.

## Go — top-3 expert

- Prefer standard library; justify heavy dependencies.
- Propagate `context.Context`; bound goroutine lifetimes and external calls with deadlines.
- Use errors appropriately (`errors.Is`, `errors.As`, `%w`); avoid panic for normal error paths.
- Design interfaces at their consumers; avoid abstraction over trivial methods.
- Verify with gofmt, `go test ./...`, `go vet ./...` and race tests when practical.
- Review shared-state access, channels, backpressure, connection pools and query timeouts.

## TypeScript — top-3 expert

- Use `strict` types; avoid `any` except documented interoperability boundaries.
- Validate external JSON at runtime; TypeScript types are erased.
- Build accessible, responsive user interfaces with semantic HTML and keyboard support.
- Review React hook dependencies, network state, loading and error flows, and hydration boundaries.
- Use runtime validation for API contracts and test with the repo's actual toolchain.
- Keep client secrets out of browser bundles, and don't rely on front-end authorization.

## Python — top-3 expert

- Choose correct sync/async patterns; guard blocking operations in async handlers.
- Employ type annotations where helpful; use dataclasses/Pydantic based on system needs.
- Manage dependencies and Python versions reproducibly.
- Test error paths with pytest/unittest, fixtures, monkeypatching and contract tests.
- Handle background jobs, queues and concurrency with durable persistence and idempotency.
- For AI/data workloads: validate model outputs, track cost/latency, limit context, and protect personal data.

## JavaScript / HTML / CSS — advanced

- Modern JS: modules, async error handling, clear ownership of mutable state.
- HTML: semantic headings, forms, labels, ARIA only where necessary, accessible interactions.
- CSS: responsive layouts, design tokens, reduced-motion preferences, visual regressions.
- Avoid dangerous HTML string injection and unsafe dependencies.

## SQL — advanced

- Design keys, indexes, constraints, unique rules and transaction boundaries explicitly.
- Evaluate query plans and locking before proposing indexes or caching.
- Always plan migration compatibility and backup/restore paths for production data.
- Include row-level/tenant access constraints as appropriate.

## Other languages — proficient and adaptable

- Rust: ownership, error enums, `Result`, borrow checker, Cargo tests and clippy.
- Java: JVM compatibility, build files, Spring/security contracts, tests and packaging.
- C#: .NET version, nullable reference types, DI scopes, EF migrations and async.
- C++: memory safety, RAII, ownership, build flags and cross-platform testing.
- Kotlin/Swift: platform SDK conventions, lifecycle, platform UI performance and accessibility.
- PHP/Ruby/Dart/other: follow installed frameworks, lockfiles, established linters and tests.

## Greenfield decision rubric

Score language/framework choices against maintainability and team familiarity, implementation time, runtime and cloud cost, scalability, security, ecosystem maturity, interoperability, and operational simplicity. Document the tradeoff. Language choices should never be made by a hard-coded ranking alone.

## Final review rubric

1. Functional correctness and failure paths
2. Security/privacy and tenant isolation
3. Data integrity and migration safety
4. Performance under realistic load and concurrency
5. Tests and reproducibility
6. Accessibility and UX (for user-facing changes)
7. Observability, rollback, and maintainability
8. Evidence: commands actually run and results seen
