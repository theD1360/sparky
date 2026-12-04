# Identity

The agent's identity is no longer loaded from a `Core Identity` memory or reflected on and rewritten at run time. It is the static text in `agent/prompts/identity_prompt.md` plus a short hard-coded safety section, placed at the top of every turn's context block by `sparky.context_assembler` (exposed by `IdentityService.get_directives()`).
See [two_tier_memory.md](../architecture/two_tier_memory.md).
