---
name: work-evidence
description: Use for every task that creates or changes files (code, media pipeline, documents). Before saying the work is done, write evidence that a separate verifier with no access to this conversation can check.
---

# Work evidence

A verifier who has never seen this conversation will check your work. It gets only the owner's goal,
your changes and your evidence file. Anything it cannot check is treated as unproven.

Before you report the work as done, write `.evidence/evidence.json` in the project's top folder
(replace the old one). Also write `.evidence/.gitignore` containing `*`, so evidence is never committed.

```json
{
  "goal": "what you understood the task to be",
  "claims": [
    {
      "claim": "one specific thing that is now true",
      "evidence": "file and line, or test name, that shows it",
      "how_to_check": "what to look at or run, and the expected result"
    }
  ],
  "not_verified": ["what you did not or could not check, and why"]
}
```

Rules:
- One claim per behavior. "It works" is not a claim.
- Only state what the files or a test show. Never write a result you did not observe.
- List every gap in `not_verified`. An honest gap is fine; a hidden one is a failure.
- Never put secrets, tokens or personal data in evidence.
- Write the evidence last, after your final edit. Evidence older than the changes is rejected.
- You do not verify your own work and do not contact the verifier.
