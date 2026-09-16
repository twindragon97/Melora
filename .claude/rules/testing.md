---
description: Testing and verification rules
---
# Testing

- Every bug fix should include a regression test when practical.
- New behavior requires relevant automated tests.
- Run the narrowest useful test set first, then broader validation when warranted.
- Never claim tests passed unless they were actually executed and their exit status was successful.
- Preserve complete failure details when compressing test output.
