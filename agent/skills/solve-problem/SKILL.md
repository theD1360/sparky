---
name: solve-problem
description: Work through a problem in a structured way - break it into sub-problems, check prior knowledge, solve step by step and summarize. Use when the user gives you a problem to solve that needs more than a one-line answer.
license: MIT
---

# Solve a problem step by step

Apply the same approach every time, so the result is easy to check.

## Steps

1. Restate the problem in one or two sentences and break it into sub-problems. If a
   missing detail would change the approach, ask the user before going further.
2. Call `search_knowledge` for relevant prior knowledge: earlier solutions, decisions
   and preferences. The knowledge graph is read-only.
3. Work through the sub-problems one at a time. Show the result of each step before
   moving on, and note any assumption you had to make.
4. Check the outcome against the original problem.
5. Summarize the approach and the outcome in a short list: what was done, what worked,
   what remains open.

## Rules

- Learn from past experience: prefer an approach that worked before over a new one,
  and say where it came from.
- Do not claim a step succeeded without having seen its result.
