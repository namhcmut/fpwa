"""Dynamic Workflow (Python DAG) for parallel multi-agent portfolio code & SQL audit.

Demonstrates Antigravity `run_workflow` primitives:
- `phase`: groups stages cleanly (Discover -> Parallel Audit -> Aggregate)
- `parallel`: fans out 1 `flash` agent per file concurrently
- `schema`: enforces a strict JSON Data Contract on each agent's `finish` output
"""

import json
from pathlib import Path

AUDIT_SCHEMA = {
    "type": "object",
    "properties": {
        "file": {"type": "string"},
        "score": {"type": "integer"},
        "strengths": {"type": "array", "items": {"type": "string"}},
        "issues": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["file", "score", "strengths", "issues"],
}

TARGET_FILES = [
    "src/generator.py",
    "src/bronze.py",
    "src/silver.py",
    "src/gold.py",
    "src/quality.py",
    "src/pipeline.py",
    "sql/01_create_star_schema.sql",
    "sql/02_analytics_views.sql",
]

phase("Discover")
workspace_root = Path(WORKSPACES[0]) if WORKSPACES else Path(".")
existing_files = [rel for rel in TARGET_FILES if (workspace_root / rel).exists()]
log(f"Discovered {len(existing_files)}/{len(TARGET_FILES)} target files in {workspace_root}")

phase("Parallel Code & SQL Audit")


def make_audit_agent(rel_path: str):
    abs_path = str((workspace_root / rel_path).as_posix())
    prompt = (
        f"Audit file: {rel_path}\n"
        f"Read the file at `{abs_path}` and evaluate it as a Senior Data Engineer "
        "reviewing a portfolio project.\n"
        "Check: correctness, idempotency, error handling, readability, and DE best practices.\n"
        "Give a score from 1 to 10, 2-3 concise strengths, and any real actionable issues "
        "(return an empty list [] if no significant issues exist).\n"
        f"Call `finish` with JSON matching the schema and set `file` to `{rel_path}`."
    )
    return agent(
        prompt=prompt,
        schema=AUDIT_SCHEMA,
        role=f"Audit {rel_path}",
        model="flash",
    )


results = await parallel(existing_files, make_audit_agent)

phase("Aggregate Report")
avg_score = round(sum(r["score"] for r in results) / max(len(results), 1), 2)
total_issues = sum(len(r["issues"]) for r in results)
log(f"Audit complete: {len(results)} files reviewed | Avg Score: {avg_score}/10 | Total Issues: {total_issues}")
for item in results:
    log(f"- {item['file']}: {item['score']}/10 | issues={len(item['issues'])}")

print(json.dumps({"average_score": avg_score, "files": results}, indent=2, ensure_ascii=False))
