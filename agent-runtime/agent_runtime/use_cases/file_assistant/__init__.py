from agent_runtime.agent.use_case import ToolRef, UseCase, load_prompt

USE_CASE = UseCase(
    name="file_assistant",
    prompt=load_prompt(__file__),
    tools=(
        ToolRef("files", "search_document", needs_approval=False),
        ToolRef("files", "run_python", needs_approval=False, timeout_s=90),
        ToolRef("files", "show_rows", needs_approval=False, timeout_s=60),
        ToolRef("files", "web_search", needs_approval=False),
        ToolRef("files", "web_fetch", needs_approval=False),
        ToolRef("files", "save_report", needs_approval=True),
    ),
)
