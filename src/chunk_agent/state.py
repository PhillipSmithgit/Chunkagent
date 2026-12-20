from typing import Any, TypedDict


class AgentState(TypedDict, total=False):
    input_path: str
    plan: dict
    raw_text: str
    input_info: dict
    doc_profile: dict
    lookup_result: dict
    research: dict
    meta_facts: dict
    questions: list
    split_plan: dict
    version_compare: dict
    cut_unresolved_cites: list
    enrich_result: dict
    validation: dict
    validation_attempts: int
    chunks_main: list
    chunks_parent: list
    output_files: list
    run_report: dict
    error: str
