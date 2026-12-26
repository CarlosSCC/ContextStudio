# Contributing


## FOR HUMANS using AI To avoid Context-rot

To onboard a fresh LLM session with zero prior chat history—just like a new human collaborator—you should leverage the (exact Context Map and Milestone structure)  AGENTS.md and docs/ROADMAP.md.
Avoid pasting all 9 documentation files into the chat at once; dumping everything creates "context rot" and dilutes the model's attention. Instead, onboard the fresh session using Progressive Disclosure (Root Rules + Current Milestone + Scoped Rule).


### Option A: Using an IDE / CLI Coding Agent (Claude Code, Cursor, Windsurf, Cline)

Because these tools have filesystem access and automatically look for AGENTS.md (or CLAUDE.md) at the repository root, your onboarding prompt is just one short directive:
    
    Example - implementation of Milestone 1:

    "Read AGENTS.md, docs/Project_Context.md, docs/API_AND_MCP_SPEC.md, and .rules/01-architecture.md. Then implement Milestone 1 from docs/ROADMAP.md. Before finishing, run make check and verify every Definition of Done item passes."


### Option B: Using a Web Chat LLM (Gemini, ChatGPT, Claude Web)

When working in a browser chat without direct repo access, upload or attach only the 4 files relevant to the current milestone instead of the whole repo:

1. Always attach these 3 core files (your permanent baseline context):
	• AGENTS.md
	• docs/Project_Context.md
	• docs/ROADMAP.md

2. Attach ONLY the 1–2 scoped files needed for that specific milestone:
	• For Milestone 1 (Infra & Config): docs/API_AND_MCP_SPEC.md + .rules/01-architecture.md + .rules/04-testing-and-security.md
	• For Milestone 2 (Ports & Adapters): docs/API_AND_MCP_SPEC.md + .rules/01-architecture.md + .rules/02-python-async.md
	• For Milestone 3 (Core & REST API): docs/API_AND_MCP_SPEC.md + .rules/02-python-async.md + .rules/04-testing-and-security.md
	• For Milestone 4 (HTMX Dashboard): docs/API_AND_MCP_SPEC.md + .rules/03-htmx-ui.md
	• For Milestone 5 (MCP Server): docs/API_AND_MCP_SPEC.md + .rules/02-python-async.md

Then use this exact kickoff prompt:
"You are joining the ContextStudio repository as a Senior Software Engineer. Review the attached specification and rule files, then generate the code for Milestone [X] from docs/ROADMAP.md strictly adhering to all architectural invariants, type annotations, and Definition of Done criteria."


### One Golden Rule for Multi-Session Development

One chat session = One Milestone.
Once a milestone is built, verified with make check, and committed to Git (git commit -m "feat: complete milestone 1"), close that session and start a clean chat for Milestone 2. Starting each milestone with a fresh context window prevents old debugging traces from polluting the next phase.

