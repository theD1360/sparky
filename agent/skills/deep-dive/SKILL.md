---
name: deep-dive
description: Explore what Sparky's knowledge graph knows about a topic, concept or entity and report what is known and what is missing. Use when the user asks what you know about something, wants everything on a subject, or asks you to look into a concept in depth.
license: MIT
---

# Deep dive into a topic

Find out what the knowledge graph holds about the topic the user named, then report it
honestly, including what it does not contain.

## Steps

1. Call `search_knowledge` with natural-language queries for the topic. Try a few
   phrasings: the name itself, a description of it, and the questions someone would ask
   about it.
2. Call `get_knowledge_node` for each promising result to read its full details.
3. Follow the neighbors listed on each result to find related concepts, and read the
   ones that matter for the topic.
4. Summarize what is known, grouped by theme, and say which parts rest on thin
   evidence.
5. List the gaps: questions the graph cannot answer. Offer to search the web or the
   user's documents for them.

## Rules

- The knowledge graph is compiled in the background and is read-only: you cannot write
  to it directly.
- Items marked as proposals are unverified hypotheses. Say so when you mention one.
- If a search returns nothing, say that plainly instead of filling the gap from general
  knowledge without labelling it as such.
