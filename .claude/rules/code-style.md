---
description: General code-quality rules
---
# Code Style

## General Principles

- Prefer simple, readable, and explicit code over clever or overly abstract solutions.
- Follow the conventions and idioms of the language and framework already used by the project.
- Do not introduce abstractions unless they solve an existing, concrete problem.
- Prefer composition over inheritance when it results in simpler and more maintainable code.
- Keep each class, function, and module focused on a clear responsibility.
- Keep public APIs small and intentional.
- Avoid unnecessary indirection. Code should be easy to follow from the entry point to the final operation.
- Do not optimize prematurely. Prefer clear code unless performance is a demonstrated concern.

## Naming

- Use descriptive names that communicate intent.
- Avoid abbreviations unless they are universally understood within the project or domain.
- Avoid generic names such as `data`, `info`, `manager`, `helper`, or `utils` when a more specific name is possible.
- Boolean names should clearly express a condition, such as `is_active`, `has_permission`, or `can_execute`.
- Follow the naming conventions of the language and existing project.

## Functions

- Functions should perform one clear operation.
- Prefer small functions with a clear purpose over large functions containing multiple responsibilities.
- Avoid functions with excessive parameters. If a function requires many related parameters, consider a dedicated object or data structure.
- Prefer early returns when they reduce nesting and improve readability.
- Avoid deeply nested conditionals.
- Do not create helper functions solely to reduce line count. Extract code when it improves clarity, reuse, or separation of responsibility.

## Classes

- Classes should have a clear responsibility and cohesive behavior.
- Avoid classes that become general-purpose "manager", "helper", or "utility" containers.
- Keep mutable state limited and intentional.
- Prefer exposing behavior through methods rather than exposing internal state.
- Avoid inheritance when composition provides a simpler design.

## Duplication

- Avoid unnecessary duplication of logic.
- Do not blindly extract every repeated line into a shared abstraction.
- Extract duplicated logic when it represents the same concept or behavior.
- Similar-looking code does not necessarily require the same abstraction if the underlying responsibilities are different.

## Error Handling

- Handle errors explicitly at the appropriate level.
- Never silently ignore exceptions or failures.
- Do not catch an exception unless the code can meaningfully handle it.
- Preserve useful error context when propagating errors.
- Validate inputs at system boundaries and before operations that have meaningful failure conditions.
- Do not use exceptions as normal control flow when the language provides a clearer alternative.

## Comments

- Write comments to explain why something is done, not what the code obviously does.
- Do not add comments that merely restate the implementation.
- Document non-obvious constraints, workarounds, assumptions, and important design decisions.
- Keep comments synchronized with the code.
- Prefer improving the code itself over adding comments to explain unnecessarily complicated code.

## Abstractions

- Do not introduce abstractions speculatively.
- Prefer the simplest implementation that solves the current requirement.
- Introduce an abstraction when it reduces meaningful duplication, isolates a real variation, or clearly improves maintainability.
- Avoid generic frameworks, wrappers, factories, or interfaces that have only one concrete implementation unless the project architecture requires them.

## State and Mutability

- Keep mutable state as local and limited as possible.
- Prefer immutable values when practical.
- Avoid hidden state changes.
- Make side effects explicit.
- Avoid global mutable state unless it is an intentional architectural decision.

## Dependencies

- Prefer existing project dependencies and utilities when they already solve the problem.
- Do not introduce a new dependency for trivial functionality.
- Avoid coupling unrelated modules through unnecessary dependencies.
- Keep dependency direction consistent with the project's architecture.

## Code Quality

- Remove dead code rather than commenting it out.
- Do not leave unused variables, imports, parameters, or unreachable code.
- Avoid magic numbers and strings when a named constant improves clarity.
- Avoid premature micro-optimizations that make the code harder to understand.
- Prefer explicit behavior over implicit behavior when the latter could surprise future maintainers.

## Framework-Specific Rules

- Follow the established patterns and idioms of the framework.
- Do not apply generic design patterns when the framework already provides a simpler native solution.
- Prefer existing project patterns over introducing a new architectural style for an isolated feature.

## Comments and Language

- Use the language already established by the project for identifiers and comments.
- Do not mix naming conventions or languages within the same subsystem without a clear reason.